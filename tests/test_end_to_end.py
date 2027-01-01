"""Real client, real receiver over TLS, real release code; only systemd is faked."""

import functools
import subprocess
import threading

import pytest

from lightning_deploy import cli
from lightning_deploy.server import http, release


def test_pair_deploy_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("LTNG_HOME", str(tmp_path / "pc"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # user units are written under HOME
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{name}_NAME", "t")
        monkeypatch.setenv(f"GIT_{name}_EMAIL", "t@example.com")
    monkeypatch.setattr(release.os, "geteuid", lambda: 1000)

    def run(command, cwd=None):
        broken = command[:1] == ["/bin/sh"]  # the project's `check` command
        return (1, "boom") if broken else (0, "0\n" if "show" in command else "")

    state, project = tmp_path / "state", tmp_path / "project"
    server = http.make_server(state, 0, functools.partial(release.install, state, run=run))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    project.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    (project / "main.py").write_text("print('v1')\n")
    (project / ".env").write_text("SECRET=1\n")

    def config(version, check=""):
        (project / "lightning.conf").write_text(
            f'[project]\nname="demo"\nversion="{version}"\n[server]\nhost="127.0.0.1"\nport={port}\n'
            f'[service]\nexec="python3 main.py"\nprotect=["data/"]\n[health]\nwait=0\ncheck="{check}"\n')

    def deploy():
        return cli.main(["deploy", "-C", str(project), "--confirm", "-m", "msg"])

    try:
        code = http.new_pairing_code(state)
        assert cli.main(["pair", "127.0.0.1", code, "--port", str(port)]) == 0
        current = state / "apps/demo/current"

        config("1.0.0")
        assert deploy() == 0
        assert (current / "main.py").read_text() == "print('v1')\n"
        assert not (current / ".env").exists()
        assert (current / "data").is_dir()  # a protected folder exists from the first install

        config("1.1.0", check="false")
        (project / "main.py").write_text("print('v2')\n")
        assert deploy() == 1
        assert current.resolve().name == "1.0.0"

        (project / "main.py").write_text("print('v3')\n")
        assert deploy() == 1  # 1.1.0 failed with another commit
        config("1.2.0")
        assert deploy() == 0
        assert current.resolve().name == "1.2.0"
    finally:
        server.shutdown()
        server.server_close()
