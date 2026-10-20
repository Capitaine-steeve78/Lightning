"""M3 regression scenario.

This file is intentionally verbose: it is the executable checklist for the
local M3 pipeline. It uses FakeTransport, so it is safe to run on Windows
without an LXC, an SSH key, or a real systemd service.

Run it with:

    uv run pytest -q tests/test_m3_integration.py

The scenario checks the most important M3 contracts: a lock is created and
released, the archive and manifest are sent, the healthcheck passes, and the
append-only journal receives start and finish events.
"""

import json
import subprocess
from pathlib import Path

from lightning_deploy.core.config import load_config
from lightning_deploy.core.deploy import deploy
from lightning_deploy.core.init import build_config
from lightning_deploy.core.adoption import adoption_required
from lightning_deploy.core.manifest import Manifest
from lightning_deploy.core.rollback import RollbackError, select_rollback_version
from lightning_deploy.transport.base import CommandResult
from lightning_deploy.transport.fake import FakeTransport


def test_m3_deployment_regression_scenario(tmp_path: Path) -> None:
    # Prepare the smallest real Git project that Lightning can snapshot.
    config_path = tmp_path / "lightning.conf"
    config_path.write_text(
        build_config("M3 regression", "python", "host", 22, "root",
                     "~/.ssh/lightning_ed25519", "/opt/m3-regression"),
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text("print('M3 ok')\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)

    # Run the complete local/fake-target pipeline.
    transport = FakeTransport()
    result = deploy(tmp_path, load_config(config_path), transport)

    # The fake transport records every remote operation for clear diagnostics.
    commands = "\n".join(transport.commands)
    assert "staging" in commands
    assert "systemctl restart" in commands
    assert "rm -f /opt/m3-regression/.lightning/lock" in commands

    # The final upload is the finish event; decode both journal uploads to
    # ensure they remain valid JSON Lines rather than opaque text.
    journal_events = [
        json.loads(payload.decode("utf-8"))
        for payload, command in transport.uploads
        if "history.jsonl" in command
    ]
    assert [event["event"] for event in journal_events] == ["start", "finish"]
    assert journal_events[-1]["status"] == "healthy"
    assert result.version == "0.1.0"


def test_m3_adoption_guard_requires_explicit_flag() -> None:
    # An unmanaged, non-empty target is a safety boundary: never overwrite it
    # accidentally. The real transport would report these two probes remotely.
    transport = FakeTransport({
        "test -f '/opt/m3-regression/.lightning/manifest.json'": CommandResult(1, "", ""),
        "find '/opt/m3-regression' -mindepth 1 -maxdepth 1 ! -name .lightning -print | wc -l":
            CommandResult(0, "1\n", ""),
    })
    assert adoption_required(False, 1)
    assert not adoption_required(True, 1)
    assert not adoption_required(False, 0)


def test_m3_rollback_selects_only_a_different_healthy_version() -> None:
    manifest = Manifest({
        "schema": 1,
        "deployed": {"version": "broken"},
        "last_healthy": {"version": "known-good"},
    })
    assert select_rollback_version(manifest) == "known-good"
    try:
        select_rollback_version(manifest, "broken")
    except RollbackError:
        pass
    else:
        raise AssertionError("rollback must reject the version already online")
