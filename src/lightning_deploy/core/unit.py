"""Systemd unit generation for the Python runtime."""

from __future__ import annotations

import hashlib
import shlex

from .config import LightningConfig
from ..runtimes import get_runtime


def _systemd(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


def build_unit(config: LightningConfig, resolved_exec: str | None = None) -> tuple[str, str]:
    service = config.service
    exec_value = resolved_exec or service.exec
    working_dir = service.working_dir or config.target.path
    runtime_environment = get_runtime(config.project.runtime).build_env(config.target.path)
    lines = [
        "# Managed by Lightning. Do not edit: changes are overwritten on deploy.",
        "[Unit]",
        f"Description={_systemd(config.project.name)} (managed by Lightning)",
        "After=network.target",
        "",
        "[Service]",
        "Type=simple",
        f"User={_systemd(service.user)}",
        f"Group={_systemd(service.group)}",
        f"WorkingDirectory={_systemd(working_dir)}",
    ]
    if service.env_file:
        lines.append(f"EnvironmentFile={_systemd(service.env_file)}")
    for key, value in {**runtime_environment, **service.environment}.items():
        lines.append(f'Environment="{_systemd(key)}={_systemd(value)}"')
    lines.extend([
        f"ExecStart={exec_value}",
        f"Restart={service.restart}",
        f"RestartSec={service.restart_sec}",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])
    content = "\n".join(lines)
    return content, hashlib.sha256(content.encode("utf-8")).hexdigest()
