"""Install one received version, check that it stays up, go back if it does not."""

import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from ..protocol import PROJECT_NAME, LtngError, version_key, write_atomic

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
    env = meta.get("env")
    if env == "dev":
        match = re.fullmatch(r"([^-]+)-dev\+[0-9a-f]{4,40}", meta["version"])
        version_key(match[1] if match else meta["version"] + "?")
    elif env == "prod":
        version_key(meta["version"])
    else:
        raise LtngError("Invalid metadata: env")
    if not re.fullmatch(r"[0-9a-f]{1,64}", meta["commit"]):
        raise LtngError("Invalid metadata: commit")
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


def keep_replaced(app: Path, live: Path, protect: dict[PurePosixPath, bool]) -> None:
    """A program that saves by renaming replaces our link with a real file: that file is now the data."""
    record = live / OWN_DIR / "protected"
    linked = record.read_text().splitlines() if record.is_file() else []
    for path in protect:
        mine, shared = live / path, app / "shared" / path
        # a dev release may hold its own files at paths it did not protect
        if live.name.startswith("dev-") and str(path) not in linked:
            continue
        # resolve() differs when a parent is itself a link into shared: nothing was replaced then
        if mine.is_symlink() or not mine.exists() or not os.path.lexists(shared) or mine.resolve() == shared.resolve():
            continue
        backup = shared.with_name(shared.name + ".ltng-old")
        if backup.is_dir() and not backup.is_symlink():
            shutil.rmtree(backup)
        shared.replace(backup)
        mine.rename(shared)
        mine.symlink_to(shared)


def link_shared(app: Path, new: Path, old: Path | None, protect: dict[PurePosixPath, bool], seed: bool) -> None:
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
                if not seed:  # dev files never become the data that prod will keep
                    continue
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


def roll_back(app: Path, unit: str, old: Path | None, run: Runner) -> str:
    """Go back to `old`, or stop the service if there is none; say what was done."""
    if old:
        switch(app, old.name)
        run(systemctl() + ["reset-failed", unit], None)  # a crash loop hits the start limit
        code, output = run(systemctl() + ["restart", unit], None)
        return f"rolled back to {old.name}" + (f", which failed to restart: {output.strip()}" if code else "")
    run(systemctl() + ["stop", unit], None)
    run(systemctl() + ["disable", unit], None)
    (app / "current").unlink(missing_ok=True)
    return "the service is stopped"


def recover(state: Path, run: Runner = subprocess_run) -> None:
    """At receiver start: clean up after a deployment that was cut by a crash, a reboot or an update."""
    for upload in state.glob("upload-*.tar.gz"):
        upload.unlink(missing_ok=True)
    for app in state.resolve().glob("apps/*"):
        try:
            current = (app / "current").resolve()
            # dev releases are never marked healthy and never rolled back
            if not (app / "current").is_symlink() or current.name.startswith("dev-") \
                    or (current / OWN_DIR / "healthy").is_file():
                continue
            outcome = roll_back(app, f"ltng-{app.name}.service", next(iter(healthy_releases(app)), None), run)
            shutil.rmtree(current, ignore_errors=True)
            print(f"{app.name}: version {current.name} was never checked, {outcome}")
        except (LtngError, OSError) as exc:
            print(f"{app.name}: recovery failed: {exc}")


def _app(state: Path, project: str) -> Path:
    return state.resolve() / "apps" / project


def latest(state: Path, project: object) -> str | None:
    """The newest prod version installed, or handed to the third party."""
    if not isinstance(project, str) or not PROJECT_NAME.fullmatch(project):
        raise LtngError(f"Invalid project name: {project!r}")
    app = _app(state, project)
    healthy = healthy_releases(app)
    # a release interrupted during its health check is current but not healthy
    current = (app / "current").resolve()
    found = [(current if current in healthy else healthy[0]).name] if healthy else []
    if (app / "handled").is_file():
        found.append((app / "handled").read_text())
    return max(found, key=version_key, default=None)


def reserve(state: Path, meta: dict) -> None:
    """Check a deployment before anything happens, and tie its prod number to its commit."""
    check_meta(meta)
    if meta["env"] == "dev":
        return
    app, version = _app(state, meta["project"]), meta["version"]
    newest = latest(state, meta["project"])
    if newest and version_key(version) <= version_key(newest):
        raise LtngError(f"Version {version} is not newer than {newest}")
    # a number that was refused or failed stays tied to its commit: two codes must never share a version
    record = app / "used.json"
    used = json.loads(record.read_text()) if record.is_file() else {}
    number = ".".join(map(str, version_key(version)))
    if used.setdefault(number, meta["commit"]) != meta["commit"]:
        raise LtngError(f"Version {version} was already used for another commit: use a new version number")
    app.mkdir(parents=True, exist_ok=True)
    write_atomic(record, json.dumps(used).encode())


def install(state: Path, meta: dict, archive: Path, run: Runner = subprocess_run) -> str:
    reserve(state, meta)
    protect = check_meta(meta)
    project, version, dev = meta["project"], meta["version"], meta["env"] == "dev"
    app = _app(state, project)
    unit = f"ltng-{project}.service"
    healthy = healthy_releases(app)
    current = (app / "current").resolve()
    # dev releases are throwaway: a new directory each time, never marked healthy, never rolled back to
    name = f"dev-{meta['commit'][:12]}-{time.time_ns()}" if dev else version
    new = app / "releases" / name
    old = current if current in healthy else next(iter(healthy), None)
    if new in healthy:
        raise LtngError(f"Version {version} is already installed")
    before = old or (current if current.is_dir() else None)  # prod data wins over dev's

    try:
        if new.exists():
            shutil.rmtree(new)
        new.mkdir(parents=True)
        extract(archive, new)
        if (new / "uv.lock").is_file():
            command(run, ["uv", "sync", "--frozen"], new)
        if current.is_dir():
            keep_replaced(app, current, protect)
        link_shared(app, new, before, protect, seed=not dev)
        (new / OWN_DIR).mkdir()
        (new / OWN_DIR / "protected").write_text("".join(f"{path}\n" for path in protect))
        # services get a minimal PATH, keep the receiver's so that uv is found
        (new / OWN_DIR / "start.sh").write_text(
            f"#!/bin/sh\nexport PATH={shlex.quote(os.environ.get('PATH', os.defpath))}\n{meta['exec']}\n")
    except (LtngError, OSError, tarfile.TarError) as exc:
        shutil.rmtree(new, ignore_errors=True)
        raise LtngError(f"Could not prepare version {version}: {exc}") from exc

    try:
        switch(app, name)
        start(app, unit, meta, run)
        if not dev:
            (new / OWN_DIR / "healthy").touch()
    except (LtngError, OSError) as exc:
        if dev:
            raise LtngError(f"Dev version {version} is installed but failed ({exc}): "
                            "dev has no rollback, fix it and deploy again") from exc
        outcome = roll_back(app, unit, old, run)
        shutil.rmtree(new, ignore_errors=True)
        raise RolledBack(f"Version {version} failed ({exc}): {outcome}") from exc

    keep = [new, *healthy_releases(app)[:KEEP]] if dev else healthy_releases(app)[:KEEP]
    for path in (app / "releases").iterdir():
        if path not in keep:
            shutil.rmtree(path, ignore_errors=True)
    return f"{project} {version} is running"
