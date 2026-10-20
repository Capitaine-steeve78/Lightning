"""Atomic target manifest and append-only deployment journal helpers."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from .versions import version_id


@dataclass(frozen=True)
class Manifest:
    data: dict[str, Any]

    @property
    def deployed_version(self) -> str | None:
        deployed = self.data.get("deployed") or {}
        return deployed.get("version")

    @property
    def deployed_tree(self) -> str | None:
        deployed = self.data.get("deployed") or {}
        return deployed.get("tree")

    @property
    def files(self) -> dict[str, Any]:
        return dict(self.data.get("files") or {})


def empty_manifest(project_id: str, project_name: str) -> Manifest:
    return Manifest({
        "schema": 1,
        "project_id": project_id,
        "project_name": project_name,
        "deployed": None,
        "last_healthy": None,
        "in_progress": None,
        "unit": None,
        "files": {},
    })


def manifest_json(manifest: Manifest) -> bytes:
    return (json.dumps(manifest.data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def load_manifest_json(raw: bytes) -> Manifest:
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise ValueError("invalid Lightning manifest")
    return Manifest(data)


def updated_manifest(
    previous: Manifest,
    *,
    project_id: str,
    project_name: str,
    version: str,
    commit: str,
    tree: str,
    unit_sha256: str,
    files: dict[str, Any],
    status: str = "healthy",
) -> Manifest:
    healthy = {
        "version": version,
        "version_id": version_id(version),
        "commit": commit,
    }
    return Manifest({
        "schema": 1,
        "project_id": project_id,
        "project_name": project_name,
        "deployed": {
            **healthy,
            "tree": tree,
            "deployed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "status": status,
            "lightning_version": "0.1.0",
        },
        "last_healthy": healthy if status == "healthy" else previous.data.get("last_healthy"),
        "in_progress": None,
        "unit": {"name": f"{project_name}.service", "sha256": unit_sha256},
        "files": dict(sorted(files.items())),
    })


def in_progress_manifest(
    previous: Manifest,
    *,
    operation: str,
    version: str,
    phase: str,
) -> Manifest:
    data = dict(previous.data)
    data["in_progress"] = {
        "operation": operation,
        "version": version,
        "started_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "phase": phase,
    }
    return Manifest(data)


def failed_manifest(previous: Manifest, *, version: str, phase: str, message: str) -> Manifest:
    data = dict(previous.data)
    deployed = dict(data.get("deployed") or {})
    deployed.update({
        "version": version,
        "version_id": version_id(version),
        "status": "failed",
    })
    data["deployed"] = deployed
    data["in_progress"] = None
    data["failure"] = {"stage": phase, "message": message}
    return Manifest(data)


def failure_record(manifest: Manifest, *, phase: str, message: str) -> Manifest:
    data = dict(manifest.data)
    data["in_progress"] = None
    data["failure"] = {"stage": phase, "message": message}
    return Manifest(data)


def journal_line(event: dict[str, Any]) -> bytes:
    return (json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def remote_path(root: str, child: str) -> str:
    return str(PurePosixPath(root) / ".lightning" / child)
