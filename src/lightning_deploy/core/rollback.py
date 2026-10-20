"""Rollback target selection used by M3."""

from __future__ import annotations

import io
import shlex
from collections.abc import Callable

from .health import HealthResult
from .health import check_health
from .lock import create_lock_command, lock_payload, remove_lock_command
from .manifest import Manifest, journal_line, load_manifest_json, manifest_json
from .versions import version_id
from ..transport.base import Transport


class RollbackError(RuntimeError):
    """No usable healthy version is available."""


def select_rollback_version(manifest: Manifest, requested: str | None = None) -> str:
    if requested:
        if requested == manifest.deployed_version:
            raise RollbackError("Requested version is already online")
        return requested
    healthy = manifest.data.get("last_healthy")
    if not healthy or healthy.get("version") == manifest.deployed_version:
        raise RollbackError("No healthy version to roll back to")
    return str(healthy["version"])


def restore_archive(
    transport: Transport,
    *,
    root: str,
    service_name: str,
    version: str,
    healthcheck: Callable[[], HealthResult],
) -> None:
    """Restore one target archive and verify the service once.

    The archive is the immutable source of truth for a rollback. This function
    deliberately performs no second rollback if the restored version is bad.
    """
    archive = f"{root}/.lightning/archives/{version_id(version)}"
    staging = f"{root}/.lightning/staging/rollback-{version_id(version)}"
    result = transport.run(
        f"test -f {shlex.quote(archive + '/files.tar.gz')} && "
        f"mkdir -p {shlex.quote(staging)} && "
        f"tar -xzf {shlex.quote(archive + '/files.tar.gz')} -C {shlex.quote(staging)}"
    )
    if result.returncode != 0:
        raise RollbackError(f"Version '{version}' is not restorable")
    transport.run(f"systemctl stop {shlex.quote(service_name)}")
    result = transport.run(
        f"cp -a {shlex.quote(staging)}/. {shlex.quote(root)}/ && "
        f"rm -rf {shlex.quote(staging)}"
    )
    if result.returncode != 0:
        raise RollbackError(f"Rollback to '{version}' failed while restoring files")
    transport.run(f"systemctl restart {shlex.quote(service_name)}")
    result = healthcheck()
    if not result.healthy:
        raise RollbackError(f"Rollback to '{version}' failed healthcheck: {result.reason}")


def rollback(
    transport: Transport,
    *,
    root: str,
    service_name: str,
    manifest: Manifest,
    requested: str | None,
    checks: tuple[str, ...],
    wait: int,
    host: str = "unknown",
    user: str = "unknown",
) -> str:
    target = select_rollback_version(manifest, requested)
    lock = lock_payload("rollback", target, host, user)
    lock_result = transport.run(create_lock_command(root, lock))
    if lock_result.returncode != 0:
        raise RollbackError("Another operation is in progress; run 'light unlock' if it crashed.")
    try:
        transport.upload_stream(
            io.BytesIO(journal_line({
                "event": "start",
                "operation": "rollback",
                "version": target,
                "version_id": version_id(target),
            })),
            f"cat >> {shlex.quote(root + '/.lightning/history.jsonl')}",
        )
        restore_archive(
            transport,
            root=root,
            service_name=service_name,
            version=target,
            healthcheck=lambda: check_health(
                transport, service_name, checks, wait, sleep=lambda _: None
            ),
        )
        archive_manifest = transport.run(
            f"cat {shlex.quote(root + '/.lightning/archives/' + version_id(target) + '/manifest.json')}"
        )
        if archive_manifest.returncode == 0 and archive_manifest.stdout.strip():
            restored_manifest = load_manifest_json(archive_manifest.stdout.encode("utf-8"))
            transport.upload_stream(
                io.BytesIO(manifest_json(restored_manifest)),
                f"cat > {shlex.quote(root + '/.lightning/manifest.json.tmp')} "
                f"&& mv -f {shlex.quote(root + '/.lightning/manifest.json.tmp')} "
                f"{shlex.quote(root + '/.lightning/manifest.json')}",
            )
        transport.upload_stream(
            io.BytesIO(journal_line({
                "event": "finish",
                "operation": "rollback",
                "version": target,
                "version_id": version_id(target),
                "status": "healthy",
            })),
            f"cat >> {shlex.quote(root + '/.lightning/history.jsonl')}",
        )
        return target
    except Exception as exc:
        transport.upload_stream(
            io.BytesIO(journal_line({
                "event": "finish",
                "operation": "rollback",
                "version": target,
                "version_id": version_id(target),
                "status": "failed",
                "failure": {"stage": "rollback", "message": str(exc)},
            })),
            f"cat >> {shlex.quote(root + '/.lightning/history.jsonl')}",
        )
        raise
    finally:
        transport.run(remove_lock_command(root))
