"""M4 regression checks for the local registry and live project status."""

import json
from pathlib import Path

from lightning_deploy.core.config import load_config
from lightning_deploy.core.init import build_config
from lightning_deploy.core.registry import (
    find_project,
    forget_project,
    list_projects,
    register_project,
    relink_project,
)
from lightning_deploy.core.status import inspect_project
from lightning_deploy.transport.base import CommandResult
from lightning_deploy.transport.fake import FakeTransport


def test_m4_registry_register_relink_and_forget(tmp_path: Path) -> None:
    database = tmp_path / "registry.db"
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    config_path = project_dir / "lightning.conf"
    config_path.write_text(
        build_config("M4 project", "python", "host", 22, "root",
                     "~/.ssh/lightning_ed25519", "/opt/m4-project"),
        encoding="utf-8",
    )
    config = load_config(config_path)

    register_project(config.project.id, config.project.name, project_dir, database=database)
    assert [item.name for item in list_projects(database=database)] == ["M4 project"]
    assert find_project("m4 PROJECT", database=database) is not None

    new_dir = tmp_path / "moved"
    new_dir.mkdir()
    (new_dir / "lightning.conf").write_text(config_path.read_text(encoding="utf-8"), encoding="utf-8")
    relinked = relink_project("M4 project", new_dir, database=database)
    assert relinked.path == new_dir.resolve()
    assert forget_project("M4 project", database=database)
    assert list_projects(database=database) == []


def test_m4_status_reads_manifest_and_service_state(tmp_path: Path) -> None:
    database = tmp_path / "registry.db"
    config_path = tmp_path / "lightning.conf"
    config_path.write_text(
        build_config("M4 status", "python", "host", 22, "root",
                     "~/.ssh/lightning_ed25519", "/opt/m4-status"),
        encoding="utf-8",
    )
    config = load_config(config_path)
    register_project(config.project.id, config.project.name, tmp_path, database=database)
    manifest = {
        "schema": 1,
        "deployed": {
            "version": config.project.version,
            "status": "healthy",
            "tree": "tree",
            "deployed_at": "2026-10-20T08:00:00Z",
        },
        "in_progress": None,
    }
    transport = FakeTransport({
        f"cat {config.target.path}/.lightning/manifest.json":
            CommandResult(0, json.dumps(manifest), ""),
    })

    result = inspect_project(
        next(iter(list_projects(database=database))),
        lambda _: transport,
        database=database,
    )

    assert result.reachable
    assert result.online_version == config.project.version
    assert result.service_state == "active"
    assert result.state == "● healthy"
