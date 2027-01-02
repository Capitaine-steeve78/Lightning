import os
import subprocess
import threading
from pathlib import Path

import pytest

from lightning_deploy import cli, protocol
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
    assert protocol.printable({"a": ["x\x1b[2J\r\n\té"]}) == {"a": ["x?[2J?\n\té"]}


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


def test_errors_cannot_drive_the_terminal(capsys, monkeypatch):
    def fail(args):
        raise LtngError("x\x1b]0;y")

    monkeypatch.setattr(cli.update, "update", fail)
    assert cli.main(["update"]) == 1
    assert "\x1b" not in capsys.readouterr().err


def test_programs_planted_in_the_project_are_not_run(tmp_path, monkeypatch):
    project, tools = tmp_path / "project", tmp_path / "tools"
    name = "git.exe" if os.name == "nt" else "git"
    for folder in (project, project / "bin", tools):
        folder.mkdir()
        (folder / name).write_bytes(b"")
        (folder / name).chmod(0o755)
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", str(project), str(project / "bin"), str(tools)]))
    assert Path(gitsend._program("git", project)) == tools / name
    with pytest.raises(LtngError, match="go was not found"):
        gitsend._program("go", project)


@posix
def test_client_folder_others_can_change_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("LTNG_HOME", str(tmp_path / "keys"))
    connection._key()
    (tmp_path / "keys").chmod(0o777)
    with pytest.raises(LtngError, match="chmod 700"):
        connection._key()


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_client_folder_outside_the_profile_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("LTNG_HOME", str(tmp_path / "keys"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "me"))
    with pytest.raises(LtngError, match="inside"):
        connection._key()


@posix
def test_state_folder_must_be_private(tmp_path, monkeypatch):
    from lightning_deploy.server import setup

    state = tmp_path / "state"
    monkeypatch.setenv("LTNG_STATE", str(state))
    monkeypatch.setattr(setup.os, "geteuid", lambda: tmp_path.stat().st_uid or 0)
    monkeypatch.setattr(setup, "_root_only", lambda path: True)
    assert setup.state_dir() == state
    state.mkdir(mode=0o755)
    with pytest.raises(LtngError, match="chmod 700"):
        setup.state_dir()
    state.chmod(0o700)
    assert setup.state_dir() == state
    monkeypatch.setattr(setup.os, "geteuid", lambda: tmp_path.stat().st_uid + 1)
    with pytest.raises(LtngError, match="must belong"):
        setup.state_dir()
    monkeypatch.setattr(setup.os, "geteuid", lambda: 0)
    monkeypatch.setattr(setup, "_root_only", lambda path: False)
    with pytest.raises(LtngError, match="only root can write"):
        setup.state_dir()


@posix
def test_names_that_look_the_same_and_late_changes_by_a_removed_admin(tmp_path):
    from lightning_deploy.server import auth, hook

    for public, user in (("A", "ann"), ("B", "ann "), ("C", "\uff41nn"), ("D", "Élodie Dü")):
        assert auth.pair(tmp_path, auth.new_pairing_code(tmp_path).split("-")[0], public, user)
    keys = auth.list_keys(tmp_path)
    assert [k["user"] for k in keys.values()] == ["ann", "ann-2", "ann-3", "Elodie-Du"]
    gone, other = list(keys)[:2]
    auth.remove_key(tmp_path, gone)
    for late in (lambda: hook.set_url(tmp_path, "https://x/", by=gone), lambda: hook.remove(tmp_path, by=gone),
                 lambda: auth.remove_key(tmp_path, other, by=gone)):
        with pytest.raises(LtngError, match="no longer"):
            late()
    assert hook.url(tmp_path) is None and other in auth.list_keys(tmp_path)


@posix
def test_third_party_answer_has_a_total_time(tmp_path, monkeypatch):
    from lightning_deploy.server import hook

    hook.set_url(tmp_path, "http://127.0.0.1:9/")
    monkeypatch.setattr(hook, "TIMEOUT", 0.2)
    stop = threading.Event()
    monkeypatch.setattr(hook, "_exchange", lambda *args: stop.wait(10))
    assert hook.ask(tmp_path, {}) == (None, "")
    stop.set()
