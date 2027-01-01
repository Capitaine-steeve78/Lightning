"""lightning.conf."""

import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..protocol import DEFAULT_PORT, PROJECT_NAME, LtngError, version_key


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
    port = get("server", "port", int, DEFAULT_PORT)
    wait = get("health", "wait", int, 10)
    if not 0 < port < 65536 or wait < 0:
        raise LtngError(f"{path.name}: port or wait is out of range")

    protect = []
    for entry in get("service", "protect", list, []):
        posix = PurePosixPath(entry.replace("\\", "/")) if isinstance(entry, str) else None
        # ":" rejects Windows drive letters
        if posix is None or not posix.parts or posix.is_absolute() or ".." in posix.parts or ":" in entry:
            raise LtngError(f"{path.name}: protect entry {entry!r} must be a relative path inside the project")
        # a trailing "/" tells the server to create the directory
        protect.append(posix.as_posix() + ("/" if entry.endswith(("/", "\\")) else ""))

    return Config(name, version, get("project", "version_name", str, ""), get("server", "host", str), port,
                  get("service", "exec", str), tuple(protect), wait, get("health", "check", str, ""))
