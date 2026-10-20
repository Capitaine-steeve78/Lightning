"""M5 regression checks for automatic watch deployments."""

from pathlib import Path

from watchfiles import Change

from lightning_deploy.core.config import load_config
from lightning_deploy.core.init import build_config
from lightning_deploy.core.watch import relevant_changes, watch_project


def _config(tmp_path: Path):
    path = tmp_path / "lightning.conf"
    path.write_text(
        build_config("M5 watch", "python", "host", 22, "root",
                     "~/.ssh/lightning_ed25519", "/opt/m5-watch"),
        encoding="utf-8",
    )
    return load_config(path)


def test_m5_watch_filters_internal_and_configuration_changes(tmp_path: Path) -> None:
    config = _config(tmp_path)
    changes = {
        (Change.modified, str(tmp_path / "main.py")),
        (Change.modified, str(tmp_path / "lightning.conf")),
        (Change.modified, str(tmp_path / ".git" / "index")),
        (Change.modified, str(tmp_path / ".venv" / "bin" / "python")),
        (Change.modified, str(tmp_path / "src" / "__pycache__" / "module.pyc")),
    }

    relevant = relevant_changes(changes, tmp_path, config.path)

    assert [path.name for _, path in relevant] == ["main.py"]


def test_m5_watch_deploys_debounced_batches_with_w_versions(tmp_path: Path) -> None:
    config = _config(tmp_path)
    seen: list[str] = []

    def fake_watch(*args, **kwargs):
        assert kwargs["debounce"] == 2000
        yield {(Change.modified, str(tmp_path / "main.py"))}
        yield {(Change.modified, str(tmp_path / "other.py"))}

    def deploy_fn(project_dir, watched_config):
        assert project_dir == tmp_path
        seen.append(watched_config.project.version)
        return object()

    watch_project(tmp_path, config, deploy_fn, watch_fn=fake_watch, max_cycles=2)

    assert seen == ["0.1.0.w1", "0.1.0.w2"]
    assert load_config(tmp_path / "lightning.conf").project.version == "0.1.0"
