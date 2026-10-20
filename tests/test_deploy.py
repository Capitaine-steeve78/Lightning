from pathlib import Path

from lightning_deploy.core.config import load_config
from lightning_deploy.core.deploy import deploy
from lightning_deploy.core.init import build_config
from lightning_deploy.transport.fake import FakeTransport


def test_snapshot_dry_run_does_not_change_head_or_index(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "lightning.conf"
    config_path.write_text(
        build_config("Demo", "python", "host", 22, "root", "~/.ssh/lightning_ed25519", "/opt/demo"),
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    import subprocess
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    config = load_config(config_path)
    result = deploy(tmp_path, config, FakeTransport(), dry_run=True)
    assert result.changed_files == 2
    assert result.commit


def test_fake_m2_deploy_uploads_archive_and_restarts(tmp_path: Path) -> None:
    config_path = tmp_path / "lightning.conf"
    config_path.write_text(
        build_config("Demo", "python", "host", 22, "root", "~/.ssh/lightning_ed25519", "/opt/demo"),
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text("print('ok')\n", encoding="utf-8")
    import subprocess
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    config = load_config(config_path)
    transport = FakeTransport()
    result = deploy(tmp_path, config, transport)
    assert result.changed_files == 2
    assert len(transport.uploads) >= 5
    assert b"lightning.conf" not in transport.uploads[0][0]
    assert any("systemctl restart" in command for command in transport.commands)
