import argparse
import io
import os
import sys
import tarfile

import pytest

from lightning_deploy.protocol import LtngError
from lightning_deploy.server import release, setup


@pytest.fixture(autouse=True)
def user_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


class Fake:
    """Stands for systemctl, uv and the check command."""

    def __init__(self, app):
        self.app, self.calls, self.bad, self.sync_fails = app, [], set(), False

    def __call__(self, cmd, cwd=None):
        self.calls.append(cmd)
        if cmd[0] == "uv":
            return (1, "lock is broken") if self.sync_fails else (0, "")
        if "is-active" in cmd:
            return (3 if os.readlink(self.app / "current").split("/")[-1] in self.bad else 0), ""
        if "show" in cmd:
            return 0, "0\n"
        return 0, ""


@pytest.fixture
def env(tmp_path):
    state = tmp_path / "state"
    app = state / "apps" / "demo"
    fake = Fake(app)

    def deploy(version, files=None, links=(), **extra):
        archive = tmp_path / "a.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for name, text in (files or {"main.py": version}).items():
                info = tarfile.TarInfo(name)
                info.size = len(text.encode())
                tar.addfile(info, io.BytesIO(text.encode()))
            for name, target in links:
                info = tarfile.TarInfo(name)
                info.type, info.linkname = tarfile.SYMTYPE, target
                tar.addfile(info)
        meta = {"env": "prod", "project": "demo", "version": version, "version_name": "", "message": "m", "commit": "c",
                "user": "u", "protect": [], "exec": "uv run --no-sync main.py", "wait": 0, "check": ""}
        return release.install(state, meta | extra, archive, fake)

    return deploy, app, fake, state


def current(app):
    return os.readlink(app / "current")


def test_successful_install(env, tmp_path):
    deploy, app, fake, _ = env
    assert "1.0.0" in deploy("1.0.0", {"main.py": "x", "uv.lock": ""}, check="true")
    assert current(app) == "releases/1.0.0"
    assert "uv run --no-sync main.py" in (app / "current/.ltng/start.sh").read_text()
    unit = (tmp_path / "home/.config/systemd/user/ltng-demo.service").read_text()
    assert "current/.ltng/start.sh" in unit and "WantedBy=default.target" in unit
    assert ["uv", "sync", "--frozen"] in fake.calls
    assert ["systemctl", "--user", "restart", "ltng-demo.service"] in fake.calls
    assert ["/bin/sh", "-c", "true"] in fake.calls


def test_failed_health_rolls_back_and_retry_works(env):
    deploy, app, fake, _ = env
    deploy("1.0.0")
    fake.bad.add("1.1.0")
    with pytest.raises(release.RolledBack):
        deploy("1.1.0")
    assert current(app) == "releases/1.0.0"
    assert fake.calls[-1] == ["systemctl", "--user", "restart", "ltng-demo.service"]
    fake.bad.clear()
    deploy("1.1.0")
    assert current(app) == "releases/1.1.0"


def test_first_version_failure(env):
    deploy, app, fake, _ = env
    fake.bad.add("1.0.0")
    with pytest.raises(release.RolledBack):
        deploy("1.0.0")
    assert not os.path.lexists(app / "current")
    assert ["systemctl", "--user", "stop", "ltng-demo.service"] in fake.calls


@pytest.mark.parametrize("version", ["1.2.0", "v1.2", "1.1"])
def test_not_newer_refused(env, version):
    deploy, app, _, _ = env
    deploy("1.2.0")
    with pytest.raises(LtngError):
        deploy(version)
    assert (app / "current/main.py").read_text() == "1.2.0"


def test_interrupted_release_can_be_retried(env):
    deploy, app, _, _ = env
    deploy("1.0.0")
    deploy("1.1.0")
    (app / "releases/1.1.0/.ltng/healthy").unlink()
    deploy("1.1.0")
    assert current(app) == "releases/1.1.0"


def test_protected_data_survives(env):
    deploy, app, fake, _ = env
    keep = ["data/", "db.txt"]
    deploy("1", {"data/seed": "first", "db.txt": "first"}, protect=keep)
    (app / "current/data/made").write_text("by app")
    (app / "current/db.txt").write_text("changed")
    deploy("2", {"data/seed": "second", "db.txt": "second"}, protect=keep)
    fake.bad.add("3")
    with pytest.raises(release.RolledBack):
        deploy("3", {"data/seed": "third"}, protect=keep)
    for name, text in {"data/seed": "first", "data/made": "by app", "db.txt": "changed"}.items():
        assert (app / "current" / name).read_text() == text
        assert (app / "shared" / name).read_text() == text


@pytest.mark.parametrize("path,protect", [("db.txt", ["db.txt"]), ("data/db", ["data/"])])
def test_file_replaced_by_the_service_stays_the_data(env, path, protect):
    deploy, app, _, _ = env
    deploy("1", {path: "first", "main.py": "x"}, protect=protect)
    (app / "current/tmp").write_text("saved")
    os.replace(app / "current/tmp", app / "current" / path)  # how many programs save
    deploy("2", protect=protect)
    assert (app / "current" / path).read_text() == "saved"
    assert (app / "shared" / path).read_text() == "saved"


def test_newly_protected_path_moves_to_shared(env):
    deploy, app, fake, _ = env
    deploy("1")
    (app / "current/data").mkdir()
    (app / "current/data/made").write_text("by app")
    fake.bad.add("2")
    with pytest.raises(release.RolledBack):
        deploy("2", protect=["data/"])
    assert (app / "current/data/made").read_text() == "by app"
    assert (app / "shared/data/made").read_text() == "by app"


def test_failing_uv_sync_keeps_current(env):
    deploy, app, fake, _ = env
    deploy("1.0.0")
    fake.sync_fails, before = True, len(fake.calls)
    with pytest.raises(LtngError, match="lock is broken"):
        deploy("1.1.0", {"uv.lock": ""})
    assert current(app) == "releases/1.0.0"
    assert fake.calls[before:] == [["uv", "sync", "--frozen"]]
    assert not (app / "releases/1.1.0").exists()


@pytest.mark.parametrize("files,links", [
    ({"../evil": "x"}, ()),
    ({"/tmp/evil": "x"}, ()),
    ({"a/../../evil": "x"}, ()),
    ({".ltng/healthy": "x"}, ()),
    (None, [("link", "/etc")]),
])
def test_malicious_archive_refused(env, files, links):
    deploy, app, fake, _ = env
    with pytest.raises(LtngError):
        deploy("1", files, links)
    assert not (app / "releases/1").exists() and not fake.calls


@pytest.mark.parametrize("bad", [
    {"protect": ["../x"]}, {"protect": ["/etc"]}, {"protect": ["a/../../x"]}, {"protect": ["."]},
    {"protect": [".ltng"]}, {"protect": [1]}, {"protect": "data"},
    {"project": "../x"}, {"project": "receiver"}, {"project": "a\nb"}, {"version": "../1"},
    {"version": 1}, {"exec": ""}, {"exec": "a\nb"}, {"wait": True}, {"wait": -1}, {"wait": float("nan")},
    {"check": None},
])
def test_bad_meta_refused(env, bad):
    deploy, _, fake, state = env
    with pytest.raises(LtngError):
        deploy(bad.pop("version", "1"), {"f": "x"}, **bad)
    assert not state.exists() and not fake.calls


def test_retention(env):
    deploy, app, _, _ = env
    for version in ["1.0", "1.2", "1.3", "1.9", "1.10"]:
        deploy(version)
    assert sorted(p.name for p in (app / "releases").iterdir()) == ["1.10", "1.3", "1.9"]


def test_receiver_unit(env, tmp_path, monkeypatch):
    _, _, fake, _ = env
    events = []
    monkeypatch.setenv("LTNG_STATE", str(tmp_path / "s %t"))
    monkeypatch.setattr(release, "subprocess_run", lambda cmd, cwd=None: events.append(cmd) or (0, ""))
    monkeypatch.setattr(setup, "pairing_code", lambda state: events.append("code") or "abc-def")
    parser = argparse.ArgumentParser()
    setup.add_parsers(parser.add_subparsers())
    args = parser.parse_args(["server", "install", "--port", "9000", "--allow-public"])
    assert args.func(args) == 0
    unit = (tmp_path / "home/.config/systemd/user/ltng-receiver.service").read_text()
    assert f'ExecStart="{sys.executable}" "-m" "lightning_deploy.cli" "server" "run" "--port" "9000" "--allow-public"' in unit
    assert "s %%t" in unit
    assert events[0] == "code" and ["systemctl", "--user", "restart", "ltng-receiver.service"] in events


def test_dev_never_replaces_prod_data(env):
    deploy, app, _, _ = env
    deploy("1.0.0", {"main.py": "x"})
    (app / "current/data.db").write_text("prod")  # written by the running service
    dev = {"env": "dev", "commit": "abc1234"}
    deploy("1.0.0-dev+abc1234", {"data.db": "dev", "seed.db": "dev"}, protect=["seed.db"], **dev)
    assert not (app / "shared/seed.db").exists()
    deploy("2.0.0", {"main.py": "y"}, protect=["data.db"])
    assert (app / "current/data.db").read_text() == "prod"
