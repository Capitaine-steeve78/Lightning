"""Install one received version, check that it stays up, go back if it does not."""

import json
import os
import shlex
import shutil
import subprocess
import tarfile
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from ..protocol import PROJECT_NAME, LtngError, version_key

KEEP = 3
OWN_DIR = ".ltng"  # ours inside a release: start.sh and the "healthy" marker
# (command, working directory) -> (exit code, output)
Runner = Callable[..., tuple[int, str]]


class RolledBack(LtngError):
    """The version was installed, failed its health check and was removed."""


def subprocess_run(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    # shortcut: one fixed timeout for every command, make it configurable if a check or sync needs more
    try:
        done = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, errors="replace", timeout=900)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)
    return done.returncode, done.stdout


def systemctl() -> list[str]:
    return ["systemctl"] if os.geteuid() == 0 else ["systemctl", "--user"]


def unit_quote(text: str, command: bool = False) -> str:
    """Escape a value for a unit file; `command` for ExecStart, where "$" is special too."""
    if any(c < " " for c in text):
        raise LtngError(f"Control character in {text!r}")
    text = text.replace("%", "%%")
    return text.replace("$", "$$") if command else text


def quoted(text: str, command: bool = False) -> str:
    return '"' + unit_quote(text, command).replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_unit(name: str, service: str, run: Runner) -> None:
    """Write a service unit, reload systemd and enable it."""
    root = os.geteuid() == 0
    folder = Path("/etc/systemd/system") if root else Path.home() / ".config/systemd/user"
    folder.mkdir(parents=True, exist_ok=True)
    target = "multi-user.target" if root else "default.target"
    (folder / name).write_text(
        f"[Unit]\nDescription={name.removesuffix('.service')}\nAfter=network.target\n\n"
        f"[Service]\n{service}Restart=on-failure\nRestartSec=1\n\n[Install]\nWantedBy={target}\n")
    for args in (["daemon-reload"], ["enable", name]):
        command(run, systemctl() + args)


def command(run: Runner, cmd: list[str], cwd: Path | None = None) -> None:
    code, output = run(cmd, cwd)
    if code:
        raise LtngError(f"{' '.join(cmd)} failed: {output.strip()[-2000:]}")


def relative_path(text: object) -> PurePosixPath:
    """A path that stays inside the release and does not touch our own directory."""
    if isinstance(text, str) and "\\" not in text and "\0" not in text:
        path = PurePosixPath(text)
        if path.parts and not path.is_absolute() and ".." not in path.parts and path.parts[0] != OWN_DIR:
            return path
    raise LtngError(f"Unsafe path: {text!r}")


def check_meta(meta: dict) -> dict[PurePosixPath, bool]:
    """Validate every field; return the protected paths and whether each was written as a directory."""
    project = meta.get("project")
    # "receiver" would overwrite the receiver's own unit
    if not isinstance(project, str) or not PROJECT_NAME.fullmatch(project) or project == "receiver":
        raise LtngError(f"Invalid project name: {project!r}")
    for field in ("version", "version_name", "message", "commit", "user", "exec", "check"):
        if not isinstance(meta.get(field), str) or "\0" in meta[field]:
            raise LtngError(f"Invalid metadata: {field}")
    version_key(meta["version"])
    if not meta["exec"].strip() or "\n" in meta["exec"] or "\r" in meta["exec"]:
        raise LtngError("Invalid metadata: exec must be a single command line")
    wait = meta.get("wait")
    if type(wait) not in (int, float) or not 0 <= wait <= 600:
        raise LtngError("Invalid metadata: wait must be between 0 and 600 seconds")
    if not isinstance(meta.get("protect"), list):
        raise LtngError("Invalid metadata: protect")
    protect = {relative_path(entry): entry.endswith("/") for entry in meta["protect"]}
    # a path inside another protected directory is already covered
    return {p: is_dir for p, is_dir in protect.items() if not any(parent in protect for parent in p.parents)}


def extract(archive: Path, target: Path) -> None:
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            relative_path(member.name)
            if not (member.isfile() or member.isdir()):
                raise LtngError(f"Links and special files are not accepted: {member.name!r}")
        tar.extractall(target, filter="data")


def link_shared(app: Path, new: Path, old: Path | None, protect: dict[PurePosixPath, bool]) -> None:
    for path, is_dir in protect.items():
        shared, mine = app / "shared" / path, new / path
        shared.parent.mkdir(parents=True, exist_ok=True)
        if not os.path.lexists(shared):
            before = old / path if old else None
            # newly protected: what the server already has wins over the archive
            if before and before.exists() and not before.is_symlink():
                before.rename(shared)
                before.symlink_to(shared)
            elif mine.exists():
                mine.rename(shared)
            elif is_dir:
                shared.mkdir()
        if mine.is_dir() and not mine.is_symlink():
            shutil.rmtree(mine)
        else:
            mine.unlink(missing_ok=True)
        mine.parent.mkdir(parents=True, exist_ok=True)
        mine.symlink_to(shared)


def switch(app: Path, version: str) -> None:
    """Point `current` at a release, atomically."""
    temporary = app / "current.tmp"
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(Path("releases") / version)
    os.replace(temporary, app / "current")


def healthy_releases(app: Path) -> list[Path]:
    """Releases that passed their health check, newest first."""
    found = [p for p in (app / "releases").glob("*") if (p / OWN_DIR / "healthy").is_file()]
    return sorted(found, key=lambda p: version_key(p.name), reverse=True)


def start(app: Path, unit: str, meta: dict, run: Runner) -> None:
    """Start the current release and raise LtngError unless it stays healthy."""
    current = app / "current"
    write_unit(unit, f"WorkingDirectory={unit_quote(str(current))}\n"
                     f"ExecStart=/bin/sh {quoted(str(current / OWN_DIR / 'start.sh'), command=True)}\n", run)
    run(systemctl() + ["reset-failed", unit], None)  # also resets NRestarts; fails harmlessly on a new unit
    command(run, systemctl() + ["restart", unit])
    time.sleep(meta["wait"])
    if run(systemctl() + ["is-active", unit], None)[0]:
        raise LtngError("the service did not stay up")
    restarts = run(systemctl() + ["show", "--property=NRestarts", "--value", unit], None)[1].strip()
    if restarts != "0":
        raise LtngError(f"the service restarted (NRestarts={restarts})")
    if meta["check"]:
        command(run, ["/bin/sh", "-c", meta["check"]], current.resolve())


def install(state: Path, meta: dict, archive: Path, run: Runner = subprocess_run) -> str:
    protect = check_meta(meta)
    project, version = meta["project"], meta["version"]
    app = state.resolve() / "apps" / project
    unit = f"ltng-{project}.service"
    new = app / "releases" / version
    healthy = healthy_releases(app)
    # a release interrupted during its health check is current but not healthy
    current = (app / "current").resolve()
    old = current if current in healthy else next(iter(healthy), None)
    if old and version_key(version) <= version_key(old.name):
        raise LtngError(f"Version {version} is not newer than {old.name}")
    if new in healthy:
        raise LtngError(f"Version {version} is already installed")
    # a number that failed stays tied to its commit: two codes must never share a version
    record = app / "failed.json"
    failed = json.loads(record.read_text()) if record.is_file() else {}
    number = ".".join(map(str, version_key(version)))
    if failed.get(number, meta["commit"]) != meta["commit"]:
        raise LtngError(f"Version {version} already failed with another commit: use a new version number")

    try:
        if new.exists():
            shutil.rmtree(new)
        new.mkdir(parents=True)
        extract(archive, new)
        if (new / "uv.lock").is_file():
            command(run, ["uv", "sync", "--frozen"], new)
        link_shared(app, new, old, protect)
        (new / OWN_DIR).mkdir()
        # services get a minimal PATH, keep the receiver's so that uv is found
        (new / OWN_DIR / "start.sh").write_text(
            f"#!/bin/sh\nexport PATH={shlex.quote(os.environ.get('PATH', os.defpath))}\n{meta['exec']}\n")
    except (LtngError, OSError, tarfile.TarError) as exc:
        shutil.rmtree(new, ignore_errors=True)
        raise LtngError(f"Could not prepare version {version}: {exc}") from exc

    try:
        switch(app, version)
        start(app, unit, meta, run)
        (new / OWN_DIR / "healthy").touch()
    except (LtngError, OSError) as exc:
        if old:
            switch(app, old.name)
            run(systemctl() + ["reset-failed", unit], None)  # a crash loop hits the start limit
            code, output = run(systemctl() + ["restart", unit], None)
            outcome = f"rolled back to {old.name}" + (f", which failed to restart: {output.strip()}" if code else "")
        else:
            run(systemctl() + ["stop", unit], None)
            run(systemctl() + ["disable", unit], None)
            (app / "current").unlink(missing_ok=True)
            outcome = "the service is stopped"
        shutil.rmtree(new, ignore_errors=True)
        record.write_text(json.dumps(failed | {number: meta["commit"]}))
        raise RolledBack(f"Version {version} failed ({exc}): {outcome}") from exc

    keep = healthy_releases(app)[:KEEP]
    for path in (app / "releases").iterdir():
        if path not in keep:
            shutil.rmtree(path, ignore_errors=True)
    return f"{project} {version} is running"
