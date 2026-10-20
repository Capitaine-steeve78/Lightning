"""M2 deployment pipeline: snapshot, upload, swap, unit and restart."""

from __future__ import annotations

import io
import shlex
import tarfile
from dataclasses import dataclass
from pathlib import Path
from datetime import datetime, timezone

from .config import LightningConfig
from .health import check_health
from .adoption import adoption_required
from .lock import create_lock_command, lock_payload, remove_lock_command
from .manifest import (
    Manifest,
    empty_manifest,
    failure_record,
    failed_manifest,
    in_progress_manifest,
    journal_line,
    load_manifest_json,
    manifest_json,
    updated_manifest,
)
from .snapshot import Snapshot, create_snapshot
from .unit import build_unit
from .versions import version_id
from .rollback import RollbackError, restore_archive
from ..transport.base import Transport
from ..runtimes import get_runtime


@dataclass(frozen=True)
class DeployResult:
    version: str
    changed_files: int
    commit: str
    tree: str
    unit_sha256: str


def _tar_bytes(project_dir: Path, snapshot: Snapshot) -> io.BytesIO:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for item in snapshot.files:
            if item.path == "lightning.conf":
                continue
            path = project_dir / Path(item.path)
            info = tarfile.TarInfo(item.path)
            data = path.read_bytes()
            info.size = len(data)
            info.mode = int(item.mode, 8)
            info.mtime = int(datetime.now(timezone.utc).timestamp())
            archive.addfile(info, io.BytesIO(data))
    stream.seek(0)
    return stream


def _read_manifest(transport: Transport, root: str, project_id: str, project_name: str) -> Manifest:
    result = transport.run(f"cat {shlex.quote(root + '/.lightning/manifest.json')}")
    if result.returncode != 0 or not result.stdout.strip():
        return empty_manifest(project_id, project_name)
    try:
        return load_manifest_json(result.stdout.encode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return empty_manifest(project_id, project_name)


def _write_manifest(transport: Transport, root: str, manifest: Manifest) -> None:
    result = transport.upload_stream(
        io.BytesIO(manifest_json(manifest)),
        f"cat > {shlex.quote(root + '/.lightning/manifest.json.tmp')} "
        f"&& mv -f {shlex.quote(root + '/.lightning/manifest.json.tmp')} "
        f"{shlex.quote(root + '/.lightning/manifest.json')}",
    )
    if result.returncode != 0:
        raise RuntimeError(f"Could not write the remote manifest: {result.stderr.strip()}")


def _run_checked(transport: Transport, command: str) -> None:
    result = transport.run(command)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"Remote command failed ({result.returncode}): {detail or command}")


def _upload_checked(transport: Transport, stream: io.BytesIO, command: str) -> None:
    result = transport.upload_stream(stream, command)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"Remote upload failed ({result.returncode}): {detail or command}")


def deploy(
    project_dir: Path,
    config: LightningConfig,
    transport: Transport,
    *,
    dry_run: bool = False,
    adopt: bool = False,
) -> DeployResult:
    runtime = get_runtime(config.project.runtime)
    snapshot = create_snapshot(
        project_dir,
        project_name=config.project.name,
        version=config.project.version,
        send_patterns=config.ignore_send,
        protect_patterns=config.ignore_protect,
        executable_patterns=config.executable,
    )
    unit, unit_sha = build_unit(config)
    if dry_run:
        return DeployResult(config.project.version, len(snapshot.files), snapshot.commit, snapshot.tree, unit_sha)

    transport.connect()
    runtime.preflight(transport)
    root = config.target.path
    target = shlex.quote(root)
    staging = f"{root}/.lightning/staging/{snapshot.version_id}"
    lock = lock_payload("deploy", config.project.version, config.target.host, config.target.user)
    manifest_files = {
        item.path: {"sha256": item.sha256, "size": item.size, "mode": item.mode}
        for item in snapshot.files if item.path != "lightning.conf"
    }
    previous = _read_manifest(
        transport, config.target.path, config.project.id, config.project.name
    ) if not dry_run else empty_manifest(config.project.id, config.project.name)
    manifest = updated_manifest(
        previous,
        project_id=config.project.id,
        project_name=config.project.name,
        version=config.project.version,
        commit=snapshot.commit,
        tree=snapshot.tree,
        unit_sha256=unit_sha,
        files=manifest_files,
    )
    failure_phase = "preflight"
    consumed = False
    lock_acquired = False
    try:
        _run_checked(transport, f"mkdir -p {target}/.lightning {shlex.quote(staging)}")
        manifest_probe = transport.run(f"test -f {shlex.quote(root + '/.lightning/manifest.json')}")
        if manifest_probe.returncode not in {0, 1}:
            raise RuntimeError("Could not inspect the remote Lightning manifest")
        entries_probe = transport.run(
            f"find {target} -mindepth 1 -maxdepth 1 ! -name .lightning -print | wc -l"
        )
        if entries_probe.returncode != 0:
            raise RuntimeError("Could not inspect the remote target directory")
        try:
            entries = int(entries_probe.stdout.strip() or "0")
        except ValueError:
            entries = 0
        if adoption_required(manifest_probe.returncode == 0, entries):
            if not adopt:
                raise RuntimeError(
                    "Target directory is not empty and has no Lightning manifest. "
                    "Run 'light deploy --adopt' to continue (a backup will be created first)."
                )
            _run_checked(transport,
                f"mkdir -p {shlex.quote(root + '/.lightning/backups')} && "
                f"tar -czf {shlex.quote(root + '/.lightning/backups')}/"
                f"adopt-$(date -u +%Y%m%dT%H%M%SZ).tar.gz "
                f"-C {target} --exclude=.lightning ."
            )
        lock_result = transport.run(create_lock_command(root, lock))
        if lock_result.returncode != 0:
            raise RuntimeError("Another operation is in progress; run 'light unlock' if it crashed.")
        lock_acquired = True
        _upload_checked(
            transport,
            io.BytesIO(journal_line({
                "event": "start",
                "operation": "deploy",
                "version": config.project.version,
                "version_id": snapshot.version_id,
                "commit": snapshot.commit,
            })),
            f"cat >> {shlex.quote(root + '/.lightning/history.jsonl')}",
        )
        consumed = True
        archive = _tar_bytes(project_dir, snapshot)
        failure_phase = "upload"
        _upload_checked(transport, archive, f"tar -xf - -C {shlex.quote(staging)}")
        _write_manifest(
            transport,
            root,
            in_progress_manifest(
                previous, operation="deploy", version=config.project.version, phase="swap"
            ),
        )
        _run_checked(transport,
            f"mkdir -p {target} && cp -a {shlex.quote(staging)}/. {target}/ "
            f"&& rm -rf {shlex.quote(staging)}"
        )
        failure_phase = "build"
        for command in config.build_commands:
            _write_manifest(
                transport,
                root,
                in_progress_manifest(
                    previous, operation="deploy", version=config.project.version, phase="build"
                ),
            )
            environment = runtime.build_env(config.target.path)
            env_prefix = " ".join(
                f"{shlex.quote(key)}={shlex.quote(value)}"
                for key, value in environment.items()
            )
            wrapped = (
                f"cd {target} && runuser -u {shlex.quote(config.service.user)} "
                f"-- env {env_prefix} sh -c {shlex.quote(command)}"
            )
            _run_checked(transport, wrapped)
        _write_manifest(
            transport,
            root,
            in_progress_manifest(
                previous, operation="deploy", version=config.project.version, phase="unit"
            ),
        )
        failure_phase = "unit"
        unit_path = f"/etc/systemd/system/{config.service.name}.service"
        _upload_checked(
            transport, io.BytesIO(unit.encode("utf-8")), f"cat > {shlex.quote(unit_path)}"
        )
        _run_checked(transport, "systemctl daemon-reload")
        if config.service.enable:
            _run_checked(transport, f"systemctl enable {shlex.quote(config.service.name)}")
        _write_manifest(
            transport,
            root,
            in_progress_manifest(
                previous, operation="deploy", version=config.project.version, phase="restart"
            ),
        )
        failure_phase = "restart"
        _run_checked(transport, f"systemctl restart {shlex.quote(config.service.name)}")
        _write_manifest(
            transport,
            root,
            in_progress_manifest(
                previous, operation="deploy", version=config.project.version, phase="health"
            ),
        )
        failure_phase = "health"
        health = check_health(
            transport, config.service.name, config.health_checks, config.health_wait,
            sleep=lambda _: None,
        )
        if not health.healthy:
            raise RuntimeError(f"Health check failed: {health.reason}")
        _write_manifest(transport, root, manifest)
        archive_dir = f"{root}/.lightning/archives/{snapshot.version_id}"
        archive_files = " ".join(
            shlex.quote(item.path) for item in snapshot.files if item.path != "lightning.conf"
        )
        if archive_files:
            _run_checked(transport,
                f"mkdir -p {shlex.quote(archive_dir)} && "
                f"tar -czf {shlex.quote(archive_dir + '/files.tar.gz')} "
                f"-C {target} -- {archive_files}"
            )
        _upload_checked(
            transport,
            io.BytesIO(manifest_json(manifest)),
            f"cat > {shlex.quote(archive_dir + '/manifest.json')}",
        )
        _upload_checked(
            transport,
            io.BytesIO(journal_line({
                "event": "finish",
                "operation": "deploy",
                "version": config.project.version,
                "version_id": snapshot.version_id,
                "status": "healthy",
            })),
            f"cat >> {shlex.quote(root + '/.lightning/history.jsonl')}",
        )
        return DeployResult(config.project.version, len(snapshot.files), snapshot.commit, snapshot.tree, unit_sha)
    except Exception as exc:
        try:
            if not consumed:
                raise
            rolled_back_to = None
            rollback_error = None
            if (
                failure_phase in {"swap", "build", "unit", "restart", "health"}
                and config.rollback_on_failure
                and (previous.data.get("last_healthy") or {}).get("version")
            ):
                rolled_back_to = (previous.data["last_healthy"] or {}).get("version")
                try:
                    restore_archive(
                        transport,
                        root=root,
                        service_name=config.service.name,
                        version=str(rolled_back_to),
                        healthcheck=lambda: check_health(
                            transport,
                            config.service.name,
                            config.health_checks,
                            config.health_wait,
                            sleep=lambda _: None,
                        ),
                    )
                except RollbackError as rollback_exc:
                    rollback_error = str(rollback_exc)
            failure_message = str(exc) if rollback_error is None else (
                f"{exc}; automatic rollback failed: {rollback_error}"
            )
            failure_manifest = (
                failure_record(previous, phase=failure_phase, message=failure_message)
                if rolled_back_to is not None
                else failed_manifest(
                    previous,
                    version=config.project.version,
                    phase=failure_phase,
                    message=failure_message,
                )
            )
            _write_manifest(transport, root, failure_manifest)
            _upload_checked(
                transport,
                io.BytesIO(journal_line({
                    "event": "finish",
                    "operation": "deploy",
                    "version": config.project.version,
                    "version_id": snapshot.version_id,
                    "status": "failed",
                    "failure": {
                        "stage": failure_phase,
                        "message": failure_message,
                    },
                    "rolled_back_to": rolled_back_to,
                })),
                f"cat >> {shlex.quote(root + '/.lightning/history.jsonl')}",
            )
        finally:
            raise
    finally:
        if lock_acquired:
            transport.run(remove_lock_command(root))
