"""Local SQLite registry for Lightning projects and cached target state."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from platformdirs import user_data_dir


def registry_path() -> Path:
    root = Path(os.environ.get("LIGHTNING_HOME", user_data_dir("Lightning", appauthor=False)))
    root.mkdir(parents=True, exist_ok=True)
    return root / "registry.db"


@dataclass(frozen=True)
class ProjectRecord:
    id: str
    name: str
    path: Path
    created_at: str
    last_seen_at: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def connect(path: Path | None = None) -> sqlite3.Connection:
    database = sqlite3.connect(path or registry_path())
    database.row_factory = sqlite3.Row
    database.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            path TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS used_versions (
            project_id TEXT NOT NULL,
            version_id TEXT NOT NULL,
            version TEXT NOT NULL,
            first_used_at TEXT NOT NULL,
            PRIMARY KEY (project_id, version_id)
        );
        CREATE TABLE IF NOT EXISTS state_cache (
            project_id TEXT PRIMARY KEY,
            checked_at TEXT NOT NULL,
            reachable INTEGER NOT NULL,
            error TEXT,
            online_version TEXT,
            deployed_tree TEXT,
            last_deploy_at TEXT,
            last_deploy_status TEXT,
            service_state TEXT,
            nrestarts INTEGER,
            in_progress INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    database.commit()
    return database


def register_project(project_id: str, name: str, path: Path, *, database: Path | None = None) -> None:
    now = _now()
    with connect(database) as db:
        existing = db.execute("SELECT id, path FROM projects WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        if existing is not None and existing["id"] != project_id:
            raise ValueError(f"project name '{name}' is already registered")
        db.execute(
            """
            INSERT INTO projects(id, name, path, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name, path=excluded.path, last_seen_at=excluded.last_seen_at
            """,
            (project_id, name, str(path.resolve()), now, now),
        )


def list_projects(*, database: Path | None = None) -> list[ProjectRecord]:
    with connect(database) as db:
        rows = db.execute(
            "SELECT id, name, path, created_at, last_seen_at FROM projects ORDER BY name COLLATE NOCASE"
        ).fetchall()
    return [ProjectRecord(row["id"], row["name"], Path(row["path"]), row["created_at"], row["last_seen_at"]) for row in rows]


def find_project(name: str, *, database: Path | None = None) -> ProjectRecord | None:
    with connect(database) as db:
        row = db.execute(
            "SELECT id, name, path, created_at, last_seen_at FROM projects WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()
    return None if row is None else ProjectRecord(row["id"], row["name"], Path(row["path"]), row["created_at"], row["last_seen_at"])


def forget_project(name: str, *, database: Path | None = None) -> bool:
    with connect(database) as db:
        result = db.execute("DELETE FROM projects WHERE name = ? COLLATE NOCASE", (name,))
        return result.rowcount == 1


def relink_project(name: str, path: Path, *, database: Path | None = None) -> ProjectRecord:
    config_path = path / "lightning.conf"
    if not config_path.exists():
        raise ValueError(f"configuration file not found: {config_path}")
    from .config import load_config

    config = load_config(config_path)
    current = find_project(name, database=database)
    if current is None:
        raise ValueError(f"project '{name}' is not registered")
    if config.project.id != current.id:
        raise ValueError("project.id does not match the registered project")
    register_project(config.project.id, config.project.name, path, database=database)
    return find_project(config.project.name, database=database)  # type: ignore[return-value]


def cache_state(project_id: str, values: dict[str, object], *, database: Path | None = None) -> None:
    columns = {
        "checked_at": _now(),
        "reachable": 1 if values.get("reachable") else 0,
        "error": values.get("error"),
        "online_version": values.get("online_version"),
        "deployed_tree": values.get("deployed_tree"),
        "last_deploy_at": values.get("last_deploy_at"),
        "last_deploy_status": values.get("last_deploy_status"),
        "service_state": values.get("service_state"),
        "nrestarts": values.get("nrestarts"),
        "in_progress": 1 if values.get("in_progress") else 0,
    }
    with connect(database) as db:
        db.execute(
            """
            INSERT INTO state_cache(project_id, checked_at, reachable, error, online_version,
                deployed_tree, last_deploy_at, last_deploy_status, service_state, nrestarts, in_progress)
            VALUES (:project_id, :checked_at, :reachable, :error, :online_version,
                :deployed_tree, :last_deploy_at, :last_deploy_status, :service_state, :nrestarts, :in_progress)
            ON CONFLICT(project_id) DO UPDATE SET
                checked_at=excluded.checked_at, reachable=excluded.reachable, error=excluded.error,
                online_version=excluded.online_version, deployed_tree=excluded.deployed_tree,
                last_deploy_at=excluded.last_deploy_at, last_deploy_status=excluded.last_deploy_status,
                service_state=excluded.service_state, nrestarts=excluded.nrestarts,
                in_progress=excluded.in_progress
            """,
            {"project_id": project_id, **columns},
        )
