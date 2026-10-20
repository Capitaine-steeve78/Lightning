"""Live target status computation for registered projects."""

from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .config import LightningConfig, load_config
from .registry import ProjectRecord, cache_state
from ..transport.base import Transport


@dataclass(frozen=True)
class StatusResult:
    project: ProjectRecord
    config: LightningConfig | None
    reachable: bool
    error: str | None = None
    online_version: str | None = None
    deployed_at: str | None = None
    service_state: str | None = None
    nrestarts: int | None = None
    in_progress: str | None = None
    last_status: str | None = None

    @property
    def state(self) -> str:
        if not self.reachable:
            return f"? {self.error or 'Host unreachable'}"
        if self.in_progress:
            return f"✗ interrupted (phase: {self.in_progress})"
        if self.last_status == "failed" or self.service_state == "failed":
            return "✗ error"
        if self.nrestarts and self.nrestarts > 0:
            return f"▲ restarted {self.nrestarts} times"
        if self.config and self.online_version != self.config.project.version:
            return f"▲ version '{self.config.project.version}' not deployed"
        return "● healthy"


def inspect_project(
    project: ProjectRecord,
    transport_factory: Callable[[LightningConfig], Transport],
    *,
    database: Path | None = None,
) -> StatusResult:
    config_path = project.path / "lightning.conf"
    if not config_path.exists():
        result = StatusResult(project, None, False, "folder not found")
        cache_state(project.id, {"reachable": False, "error": result.error}, database=database)
        return result
    try:
        config = load_config(config_path)
        transport: Transport = transport_factory(config)
        transport.connect()
        manifest = transport.run(f"cat {config.target.path}/.lightning/manifest.json")
        if manifest.returncode != 0:
            raise RuntimeError("No manifest found, project never deployed")
        data = json.loads(manifest.stdout)
        deployed = data.get("deployed") or {}
        show = transport.run(f"systemctl show -p ActiveState,NRestarts {config.service.name}")
        values: dict[str, str] = {}
        for line in show.stdout.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value
        in_progress = (data.get("in_progress") or {}).get("phase")
        result = StatusResult(
            project, config, True,
            online_version=deployed.get("version"),
            deployed_at=deployed.get("deployed_at"),
            service_state=values.get("ActiveState"),
            nrestarts=int(values["NRestarts"]) if values.get("NRestarts", "").isdigit() else None,
            in_progress=in_progress,
            last_status=deployed.get("status"),
        )
        cache_state(project.id, {
            "reachable": True,
            "online_version": result.online_version,
            "deployed_tree": deployed.get("tree"),
            "last_deploy_at": result.deployed_at,
            "last_deploy_status": result.last_status,
            "service_state": result.service_state,
            "nrestarts": result.nrestarts,
            "in_progress": result.in_progress,
        }, database=database)
        return result
    except Exception as exc:
        result = StatusResult(project, locals().get("config"), False, str(exc))
        cache_state(project.id, {"reachable": False, "error": result.error}, database=database)
        return result
    finally:
        if "transport" in locals():
            transport.close()


def inspect_projects(
    projects: list[ProjectRecord],
    transport_factory: Callable[[LightningConfig], Transport],
    *,
    database: Path | None = None,
) -> list[StatusResult]:
    """Inspect up to eight targets concurrently, as required by M4."""
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(projects)))) as executor:
        futures = [
            executor.submit(inspect_project, project, transport_factory, database=database)
            for project in projects
        ]
        return [future.result() for future in futures]
