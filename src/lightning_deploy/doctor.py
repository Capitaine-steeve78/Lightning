"""Read-only M0 diagnostics."""

from dataclasses import dataclass
from pathlib import Path
import shutil
import sqlite3
import sys

from .core.config import ConfigError, load_config
from .core.registry import connect, registry_path
from .messages import FAIL, PASS
from .platform.factory import current_platform


@dataclass(frozen=True)
class Check:
    status: str
    name: str
    detail: str


def run_local_checks(config_path: Path) -> list[Check]:
    checks: list[Check] = []
    try:
        platform = current_platform()
        checks.append(Check(PASS, "platform", platform.name))
    except RuntimeError as exc:
        checks.append(Check(FAIL, "platform", str(exc)))
        return checks

    checks.append(
        Check(PASS if sys.version_info >= (3, 11) else FAIL, "python", sys.version.split()[0])
    )
    git_path = shutil.which("git")
    checks.append(Check(PASS if git_path else FAIL, "git", git_path or "not found"))
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        checks.append(Check(FAIL, "configuration", str(exc)))
    else:
        checks.append(Check(PASS, "configuration", str(config.path)))
    try:
        with connect() as database:
            database.execute("SELECT 1").fetchone()
        checks.append(Check(PASS, "registry", str(registry_path())))
    except (OSError, sqlite3.Error) as exc:
        checks.append(Check(FAIL, "registry", str(exc)))
    return checks


def render_checks(checks: list[Check]) -> int:
    for check in checks:
        print(f"{check.status:<4} {check.name}: {check.detail}")
    return 0 if all(check.status != FAIL for check in checks) else 1
