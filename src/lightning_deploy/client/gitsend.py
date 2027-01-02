"""Check the project, commit it locally and build the archive from that commit."""

import functools
import io
import os
import shutil
import subprocess
import tarfile
from fnmatch import fnmatchcase
from pathlib import Path

from ..protocol import MAX_ARCHIVE, LtngError, printable
from .config import Config

SECRETS = (".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.ppk", "*.jks", "*.keystore",
           "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".git")
NEVER_SENT = (*SECRETS, ".venv", "__pycache__")  # the server builds its own environment


@functools.cache
def _program(name: str, project: Path) -> str:
    """Full path of a program: Windows looks for a bare name in the current directory, often the project, first."""
    for folder in map(Path, os.get_exec_path()):
        if folder.is_absolute() and not folder.resolve().is_relative_to(project.resolve()):
            # only .exe on Windows: a .bat would read the arguments again as commands
            if found := shutil.which(str(folder / (name + ".exe" if os.name == "nt" else name))):
                return found
    raise LtngError(f"{name} was not found: install {name.capitalize()} and make sure it is on your PATH")


def _git(project: Path, *args: str, ok: tuple[int, ...] = (0,), paths: list[str] | None = None) -> subprocess.CompletedProcess:
    stdin = None
    if paths is not None:  # exact names on stdin: no glob escaping, no command line length limit
        args = ("--literal-pathspecs", *args, "--pathspec-from-file=-", "--pathspec-file-nul")
        stdin = "\0".join(paths).encode("utf-8", "surrogateescape")
    result = subprocess.run([_program("git", project), *args], cwd=project, capture_output=True, input=stdin)
    if result.returncode not in ok:
        error = (result.stderr or result.stdout).decode("utf-8", "replace").strip()
        if "user.email" in error or "empty ident" in error:
            raise LtngError("git does not know who you are. Run:\n"
                            '  git config --global user.name "Your Name"\n'
                            '  git config --global user.email "you@example.com"')
        command = next(a for a in args if not a.startswith("-"))
        raise LtngError(f"git {command} failed: {error}")
    return result


def _excluded(path: str, protect: tuple[str, ...]) -> bool:
    # case-insensitive: on Windows ".ENV" is ".env"
    folded = path.casefold()
    return (any(fnmatchcase(part, pattern) for part in folded.split("/") for pattern in NEVER_SENT)
            or any(folded == p or folded.startswith(p + "/") for p in (e.rstrip("/").casefold() for e in protect)))


def _sendable(project: Path, protect: tuple[str, ...], *args: str) -> list[str]:
    """The names git lists below the project directory, minus what is never sent."""
    names = _git(project, *args, "-z").stdout.decode("utf-8", "surrogateescape").split("\0")
    return sorted({name for name in names if name and not _excluded(name, protect)})


def _compile_check(project: Path, protect: tuple[str, ...]) -> None:
    listed = _git(project, "ls-files", "-z").stdout.decode("utf-8", "surrogateescape")
    for name in filter(None, listed.split("\0")):
        path = project / name
        if name.endswith(".py") and not _excluded(name, protect) and not path.is_symlink() and path.is_file():
            try:
                compile(path.read_bytes(), name, "exec", dont_inherit=True)
            except (SyntaxError, ValueError) as exc:
                raise LtngError(f"{name} does not compile (line {getattr(exc, 'lineno', '?')}): "
                                f"{getattr(exc, 'msg', exc)}") from None


def _check_repository(project: Path) -> None:
    if _git(project, "rev-parse", "--is-inside-work-tree", ok=(0, 128)).stdout.strip() != b"true":
        raise LtngError(f"{project} is not in a git repository: run `git init` there first")


def new_files(project: Path, protect: tuple[str, ...]) -> list[str]:
    """What the deployment will add to git by itself."""
    _check_repository(project)
    return _sendable(project, protect, "ls-files", "-o", "--exclude-standard")


def commit(project: Path, config: Config, message: str, before_commit=None) -> str:
    """Commit the project directory only and return the commit id."""
    _check_repository(project)
    # "git add" below would mark conflicts as solved and send their markers
    if _git(project, "ls-files", "-u").stdout:
        raise LtngError("Unresolved merge conflicts: solve them and `git add` the files first")
    changed = _sendable(project, config.protect, "ls-files", "-o", "-m", "-d", "--exclude-standard")
    if changed:
        _git(project, "add", "-A", paths=changed)
    _compile_check(project, config.protect)
    if before_commit:
        before_commit()  # a failed build or test commits nothing
    staged = _sendable(project, config.protect, "diff", "--cached", "--name-only", "--no-renames", "--relative")
    if staged:
        _git(project, "commit", "-q", "-m", message, paths=staged)
    head = _git(project, "rev-parse", "-q", "--verify", "HEAD", ok=(0, 1)).stdout.decode().strip()
    if not head:
        raise LtngError("Nothing to deploy: git sees no file in this directory")
    return head


def run_checks(project: Path, commands: tuple[str, ...]) -> None:
    for command in commands:  # the user's own lines from lightning.conf, hence the shell
        print(f"Check: {printable(command)}")
        if subprocess.run(command, cwd=project, shell=True).returncode:
            raise LtngError(f"Check failed: {command}")


def build_go(project: Path, name: str, arch: str, folder: Path) -> tuple[str, Path] | None:
    """Cross-compile for the Linux server if this is a Go module."""
    if not (project / "go.mod").is_file():
        return None
    if (project / name).exists():
        raise LtngError(f"{name!r} already exists in the project: the Go program is sent under that name")
    output = folder / name
    env = os.environ | {"GOOS": "linux", "GOARCH": arch, "CGO_ENABLED": "0"}
    code = subprocess.run([_program("go", project), "build", "-o", str(output), "."], cwd=project, env=env).returncode
    if code or not output.is_file():
        raise LtngError("go build failed (the main package must be next to go.mod)")
    return name, output


def push(project: Path) -> None:
    _git(project, "push")


def save_ref(project: Path, version: str, commit_id: str) -> None:
    _git(project, "update-ref", f"refs/lightning/deploys/{version}", commit_id)


def build_archive(project: Path, commit_id: str, protect: tuple[str, ...], destination: Path,
                  program: tuple[str, Path] | None = None) -> None:
    # run from the project directory, ls-tree lists that directory only, with paths relative to it
    tree = _git(project, "ls-tree", "-r", "-z", commit_id).stdout.decode("utf-8", "surrogateescape")
    count = 0
    with tarfile.open(destination, "w:gz") as tar:
        for entry in filter(None, tree.split("\0")):
            info, _, name = entry.partition("\t")
            mode, kind, blob = info.split()
            if kind != "blob" or mode == "120000" or _excluded(name, protect):
                continue
            data = _git(project, "cat-file", "blob", blob).stdout
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(data), 0o755 if mode == "100755" else 0o644
            tar.addfile(member, io.BytesIO(data))
            count += 1
        if program:
            data = program[1].read_bytes()
            member = tarfile.TarInfo(program[0])
            member.size, member.mode = len(data), 0o755
            tar.addfile(member, io.BytesIO(data))
    if not count:
        raise LtngError("Nothing to deploy: git sees no file in this directory")
    if destination.stat().st_size > MAX_ARCHIVE:
        raise LtngError(f"The archive is larger than {MAX_ARCHIVE // 1024 // 1024} MB")
