from pathlib import Path

import pytest

from lightning_deploy.core.config import ConfigError, load_config


VALID = """\
schema = 1
[project]
id = "7f3c2a1e-4b5d-4e6f-8a9b-0c1d2e3f4a5b"
name = "Demo"
version = "0.1.0"
runtime = "python"
[target]
host = "127.0.0.1"
user = "root"
path = "/opt/demo"
[service]
name = "demo"
exec = "uv run --no-sync main.py"
"""


def test_load_valid_config(tmp_path: Path) -> None:
    path = tmp_path / "lightning.conf"
    path.write_text(VALID, encoding="utf-8")
    config = load_config(path)
    assert config.project.name == "Demo"
    assert config.target.port == 22
    assert config.service.user == "root"


def test_unknown_key_suggests_correction(tmp_path: Path) -> None:
    path = tmp_path / "lightning.conf"
    path.write_text(VALID.replace("[project]", "helthcheck = {}\n[project]"), encoding="utf-8")
    with pytest.raises(ConfigError, match="did you mean 'healthcheck'"):
        load_config(path)


def test_unsafe_target_path_rejected(tmp_path: Path) -> None:
    path = tmp_path / "lightning.conf"
    path.write_text(VALID.replace('"/opt/demo"', '"/opt"'), encoding="utf-8")
    with pytest.raises(ConfigError, match="unsafe target.path"):
        load_config(path)


def test_utf8_bom_is_accepted(tmp_path: Path) -> None:
    path = tmp_path / "lightning.conf"
    path.write_bytes(b"\xef\xbb\xbf" + VALID.encode("utf-8"))
    config = load_config(path)
    assert config.project.name == "Demo"


def test_unknown_runtime_is_rejected_while_loading(tmp_path: Path) -> None:
    path = tmp_path / "lightning.conf"
    path.write_text(VALID.replace('runtime = "python"', 'runtime = "missing"'), encoding="utf-8")
    with pytest.raises(ConfigError, match="unknown runtime 'missing'"):
        load_config(path)


def test_list_configuration_values_must_be_lists(tmp_path: Path) -> None:
    path = tmp_path / "lightning.conf"
    path.write_text(VALID.replace("[target]", '[ignore]\nsend = "not-a-list"\n[target]'), encoding="utf-8")
    with pytest.raises(ConfigError, match="lists must contain strings"):
        load_config(path)
