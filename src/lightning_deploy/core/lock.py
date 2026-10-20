"""Atomic remote deployment lock."""

from __future__ import annotations

import json
from datetime import datetime, timezone
import shlex


def lock_payload(operation: str, version: str, host: str, user: str) -> str:
    return json.dumps({
        "operation": operation,
        "version": version,
        "host": host,
        "user": user,
        "started_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }, separators=(",", ":"))


def create_lock_command(root: str, payload: str) -> str:
    path = f"{root}/.lightning/lock"
    return f"set -C; printf '%s' {shlex.quote(payload)} > {shlex.quote(path)}"


def remove_lock_command(root: str) -> str:
    return f"rm -f {shlex.quote(root + '/.lightning/lock')}"
