from pathlib import Path

from lightning_deploy.core.config import load_config
from lightning_deploy.core.init import build_config, initialize_project, slugify


def test_slugify_is_safe_for_service_names() -> None:
    assert slugify("My API_v2") == "my-api-v2"
    assert slugify("!!!") == "project"


def test_build_config_matches_m1_defaults(tmp_path: Path) -> None:
    path = tmp_path / "lightning.conf"
    path.write_text(
        build_config("Demo API", "python", "host", 22, "root", "~/.ssh/lightning_ed25519", "/opt/demo-api"),
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.service.name == "demo-api"
    assert config.service.user == "demo-api"
    assert config.service.create_user is True


def test_initialize_without_connection_generates_key_and_git(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("lightning_deploy.core.init.generate_key_pair", lambda path: path.write_text("key"))
    config_path = initialize_project(
        tmp_path,
        name="Demo",
        runtime="python",
        host="127.0.0.1",
        port=22,
        user="root",
        key=str(tmp_path / "lightning_ed25519"),
        target_path="/opt/demo",
        no_connect=True,
    )
    assert config_path.exists()
    assert (tmp_path / ".git").exists()


def test_regenerate_id_preserves_copied_configuration(tmp_path: Path) -> None:
    path = tmp_path / "lightning.conf"
    path.write_text(
        build_config("Demo", "python", "host", 22, "root", "~/.ssh/lightning_ed25519", "/opt/demo"),
        encoding="utf-8",
    )
    old_id = load_config(path).project.id
    initialize_project(
        tmp_path,
        name="ignored",
        runtime="python",
        host="ignored",
        port=22,
        user="ignored",
        key="ignored",
        target_path="/opt/ignored",
        regenerate_id=True,
    )
    config = load_config(path)
    assert config.project.id != old_id
    assert config.project.name == "Demo"
