"""lightning.conf."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..protocol import DEFAULT_PORT, PROJECT_NAME, LtngError, version_key


HOST = re.compile(r"[\w:][\w.:%-]*")


@dataclass(frozen=True)
class Config:
    name: str
    version: str
    version_name: str
    host: str
    port: int
    exec: str
    protect: tuple[str, ...]
    wait: int
    check: str
    checks: tuple[str, ...] = ()
    arch: str = "amd64"


def set_version(path: Path, version: str) -> None:
    """Rewrite [project] version, keeping the rest of the file as the user wrote it."""
    text = path.read_bytes().decode("utf-8")
    pattern = r"""(?ms)(^\ufeff?[ \t]*\[project\][^\n]*\n(?:(?![ \t]*\[)[^\n]*\n)*?[ \t]*version[ \t]*=[ \t]*)(["'])[^"'\n]*\2"""
    text, found = re.subn(pattern, lambda m: f"{m[1]}{m[2]}{version}{m[2]}", text, count=1)
    if not found:
        raise LtngError(f"Cannot find the version line: set version = \"{version}\" in {path.name} yourself")
    path.write_bytes(text.encode("utf-8"))


def load_config(path: Path) -> Config:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise LtngError(f"{path} not found: run `ltng init`") from None
    except (OSError, ValueError) as exc:
        raise LtngError(f"Cannot read {path}: {exc}") from None

    def get(section: str, key: str, kind: type, default=None):
        table = data.get(section, {})
        value = table.get(key, default) if isinstance(table, dict) else default
        if type(value) is not kind or (default is None and value == ""):
            raise LtngError(f"{path.name}: [{section}] {key} is missing or invalid")
        return value

    name = get("project", "name", str)
    if not PROJECT_NAME.fullmatch(name):
        raise LtngError(f"{path.name}: invalid project name {name!r} (lowercase letters, digits and '-')")
    version = get("project", "version", str)
    version_key(version)
    host = get("server", "host", str)
    if not HOST.fullmatch(host):
        raise LtngError(f"{path.name}: [server] host {host!r} must be a host name or an IP address")
    port = get("server", "port", int, DEFAULT_PORT)
    wait = get("health", "wait", int, 10)
    if not 0 < port < 65536 or not 0 <= wait <= 600:
        raise LtngError(f"{path.name}: port or wait is out of range")

    protect = []
    for entry in get("service", "protect", list, []):
        posix = PurePosixPath(entry.replace("\\", "/")) if isinstance(entry, str) else None
        # ":" rejects Windows drive letters
        if posix is None or not posix.parts or posix.is_absolute() or ".." in posix.parts or ":" in entry:
            raise LtngError(f"{path.name}: protect entry {entry!r} must be a relative path inside the project")
        # a trailing "/" tells the server to create the directory
        protect.append(posix.as_posix() + ("/" if entry.endswith(("/", "\\")) else ""))

    checks = get("checks", "run", list, [])
    if not all(isinstance(c, str) and c.strip() for c in checks):
        raise LtngError(f"{path.name}: [checks] run must be a list of commands")
    arch = get("build", "arch", str, "amd64")
    if arch not in ("amd64", "arm64"):
        raise LtngError(f"{path.name}: [build] arch must be amd64 or arm64")

    return Config(name, version, get("project", "version_name", str, ""), host, port,
                  get("service", "exec", str), tuple(protect), wait, get("health", "check", str, ""),
                  tuple(checks), arch)
