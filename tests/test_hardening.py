import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lightning_deploy.client import connection, gitsend
from lightning_deploy.protocol import LtngError

ROOT = Path(__file__).parent.parent
posix = pytest.mark.skipif(os.name == "nt", reason="Linux only")


@posix
@pytest.mark.parametrize("arg0,local", [("sh", False), ("install.sh", True)])
def test_install_script_ignores_the_current_directory_when_piped(tmp_path, arg0, local):
    text = (ROOT / "install.sh").read_text()
    block = text[text.index("source=git+"):text.index("uv tool install")]
    (tmp_path / "pyproject.toml").write_text('name = "lightning-deploy"\n')
    (tmp_path / "install.sh").write_text(block + 'echo "$source"\n')
    args = ["sh"] if arg0 == "sh" else ["sh", arg0]
    stdin = (block + 'echo "$source"\n') if arg0 == "sh" else None
    out = subprocess.run(args, cwd=tmp_path, input=stdin, capture_output=True, text=True, check=True).stdout.strip()
    assert (out == os.path.realpath(tmp_path) or out == str(tmp_path)) if local else out.startswith("git+")


def test_server_text_cannot_drive_the_terminal():
    assert connection._printable({"a": ["x\x1b[2J\r\n\té"]}) == {"a": ["x?[2J?\n\té"]}


def test_conflicts_are_not_sent(tmp_path, monkeypatch):
    monkeypatch.setattr(gitsend, "_git", lambda project, *args, **kw: subprocess.CompletedProcess(
        args, 0, b"true" if args[0] == "rev-parse" else b"100644 abc 1\tf\n", b""))
    with pytest.raises(LtngError, match="conflicts"):
        gitsend.commit(tmp_path, type("C", (), {"protect": ()})(), "m")


@posix
def test_recover_rolls_back_an_unchecked_version(tmp_path):
    from lightning_deploy.server import release

    app = tmp_path / "apps/demo"
    for name in ("1.0", "2.0"):
        (app / "releases" / name / ".ltng").mkdir(parents=True)
    (app / "releases/1.0/.ltng/healthy").touch()
    release.switch(app, "2.0")
    (tmp_path / "upload-x.tar.gz").touch()
    release.recover(tmp_path, lambda cmd, cwd=None: (0, ""))
    assert os.readlink(app / "current") == "releases/1.0"
    assert not (app / "releases/2.0").exists() and not (tmp_path / "upload-x.tar.gz").exists()


@posix
def test_root_path_drops_writable_directories(tmp_path):
    from lightning_deploy.server import setup

    assert setup._root_only("/usr/bin")
    assert not setup._root_only(str(tmp_path))
    assert not setup._root_only("relative")


@posix
def test_pairing_names_and_removed_admin(tmp_path):
    from lightning_deploy.server import auth

    for public in ("A", "B"):
        secret = auth.new_pairing_code(tmp_path).split("-")[0]
        assert auth.pair(tmp_path, secret, public, "lu")
    assert sorted(k["user"] for k in auth.list_keys(tmp_path).values()) == ["lu", "lu-2"]
    gone = next(iter(auth.list_keys(tmp_path)))
    auth.remove_key(tmp_path, gone)
    with pytest.raises(LtngError, match="no longer"):
        auth.new_pairing_code(tmp_path, by=gone)
