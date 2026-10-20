"""Development-directory watcher for automatic Lightning deployments."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from pathlib import Path

from watchfiles import Change, watch

from .config import LightningConfig
from .deploy import DeployResult


def _ignored(path: Path, project_dir: Path, config_path: Path) -> bool:
    try:
        relative = path.resolve().relative_to(project_dir.resolve())
    except ValueError:
        return True
    if path.resolve() == config_path.resolve():
        return True
    parts = set(relative.parts)
    if ".git" in parts or ".lightning" in parts:
        return True
    if any(part == ".venv" or part == "__pycache__" for part in relative.parts):
        return True
    return False


def relevant_changes(
    changes: Iterable[tuple[Change, str]],
    project_dir: Path,
    config_path: Path,
) -> list[tuple[Change, Path]]:
    result: list[tuple[Change, Path]] = []
    for change, raw_path in changes:
        path = Path(raw_path)
        if not _ignored(path, project_dir, config_path):
            result.append((change, path))
    return result


def _watch_version(config: LightningConfig, sequence: int) -> str:
    return f"{config.project.version}.w{sequence}"


def watch_project(
    project_dir: Path,
    config: LightningConfig,
    deploy_fn: Callable[[Path, LightningConfig], DeployResult],
    *,
    watch_fn: Callable[..., Iterator[set[tuple[Change, str]]]] = watch,
    max_cycles: int | None = None,
) -> int:
    """Watch a project and deploy each debounced batch of relevant changes.

    ``watchfiles`` performs the two-second debounce. Ctrl+C is treated as a
    normal stop and returns zero. A deployment exception is deliberately not
    swallowed: watch mode stops at the first failed deployment.
    """
    config_path = project_dir / "lightning.conf"
    sequence = 1
    cycles = 0
    try:
        batches = watch_fn(
            str(project_dir),
            debounce=2000,
            step=100,
            watch_filter=lambda change, path: not _ignored(
                Path(path), project_dir, config_path
            ),
        )
        for changes in batches:
            relevant = relevant_changes(changes, project_dir, config_path)
            if not relevant:
                continue
            watched_config = replace(
                config,
                project=replace(config.project, version=_watch_version(config, sequence)),
            )
            deploy_fn(project_dir, watched_config)
            sequence += 1
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                return cycles
    except KeyboardInterrupt:
        return cycles
    return cycles
