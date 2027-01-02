"""Real client, real receiver over TLS, real release code; only systemd is faked."""

import functools
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from lightning_deploy import cli
from lightning_deploy.server import http, receive, release


def pair(monkeypatch, code, port):
    with monkeypatch.context() as patch:
        patch.setattr("builtins.input", lambda prompt="": code)
        assert cli.main(["pair", "127.0.0.1", "--port", str(port)]) == 0


@pytest.fixture
def receiver(tmp_path, monkeypatch):
    user = os.geteuid() or 1000  # run as root, the tests pretend to be a normal user
    for name in ("pc", "colleague"):
        (tmp_path / name).mkdir(mode=0o700)
        os.chown(tmp_path / name, user, -1)
    monkeypatch.setenv("LTNG_HOME", str(tmp_path / "pc"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # user units are written under HOME
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{name}_NAME", "t")
        monkeypatch.setenv(f"GIT_{name}_EMAIL", "t@example.com")
    monkeypatch.setattr(release.os, "geteuid", lambda: user)

    def run(command, cwd=None):
        broken = command[:1] == ["/bin/sh"]  # the project's `check` command
        return (1, "boom") if broken else (0, "0\n" if "show" in command else "")

    state, project = tmp_path / "state", tmp_path / "project"
    server = http.make_server(state, 0, functools.partial(receive.receive, state, run=run))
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

    pair(monkeypatch, http.new_pairing_code(state), port)
    yield state, project, config, deploy, port
    server.shutdown()
    server.server_close()


def test_pair_deploy_rollback(receiver):
    state, project, config, deploy, _ = receiver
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


def test_dev_versions_roles_and_third_party(receiver, tmp_path, monkeypatch, capsys):
    state, project, config, deploy, port = receiver
    current = state / "apps/demo/current"
    config("1.0.0")
    assert deploy() == 0

    # dev: no confirmation nor message, the prod release is kept
    (project / "main.py").write_text("print('dev')\n")
    assert cli.main(["deploy", "-C", str(project), "--dev"]) == 0
    assert current.resolve().name.startswith("dev-")
    assert "1.0.0-dev+" in capsys.readouterr().out
    assert (state / "apps/demo/releases/1.0.0").is_dir()

    # same number: cancelled with --confirm, asked for without
    assert deploy() == 1
    answers = iter(["1.1.0", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli.main(["deploy", "-C", str(project), "-m", "next"]) == 0
    assert 'version="1.1.0"' in (project / "lightning.conf").read_text()
    assert current.resolve().name == "1.1.0"

    # third party
    seen, answer, secret, forged, meanwhile = [], [None], "", False, []

    class Third(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((body, self.headers["X-Ltng-Signature"]))
            self.send_response(200 if answer[0] else 500)
            reply = json.dumps({"decision": answer[0], "reason": "because"}).encode()
            signed = self.headers["X-Ltng-Signature"].encode() + reply
            self.send_header("X-Ltng-Signature", "0" * 64 if forged else
                             hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest())
            self.end_headers()
            if meanwhile:
                meanwhile.pop()()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    third = HTTPServer(("127.0.0.1", 0), Third)
    threading.Thread(target=third.serve_forever, daemon=True).start()
    try:
        capsys.readouterr()
        assert cli.main(["hook", "set", f"http://127.0.0.1:{third.server_port}/", "-C", str(project)]) == 0
        secret = capsys.readouterr().out.split()[-1]
        for number, decision, code in (("1.2.0", "refuse", 1), ("1.3.0", None, 1),
                                       ("1.4.0", "handled", 0), ("1.5.0", "allow", 0)):
            answer[0] = decision
            config(number)
            (project / "main.py").write_text(f"print('{number}')\n")
            assert deploy() == code, decision
        body, signature = seen[-1]
        assert signature == hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        info = json.loads(seen[2][0])
        assert (info["version"], info["env"], info["notes"]) == ("1.4.0", "prod", "msg")
        assert (state / "handled/demo/1.4.0.tar.gz").is_file()
        assert current.resolve().name == "1.5.0"

        # an answer without the secret, and a key or a program removed before the answer: nothing is installed
        config("1.6.0")
        forged = True
        assert deploy() == 1
        forged = False
        keys = (state / "keys.json").read_bytes()
        meanwhile.append(lambda: (state / "keys.json").write_text("{}"))
        assert deploy() == 1
        (state / "keys.json").write_bytes(keys)
        meanwhile.append(lambda: (state / "hook.json").write_text("{}"))
        assert deploy() == 1
        assert current.resolve().name == "1.5.0"
        assert cli.main(["hook", "remove", "-C", str(project)]) == 0
    finally:
        third.shutdown()
        third.server_close()

    # roles: a dev key can send to dev only, and manages nothing
    capsys.readouterr()
    assert cli.main(["keys", "invite", "dev", "-C", str(project)]) == 0
    code = capsys.readouterr().out.split("when asked:")[1].split()[0]
    monkeypatch.setenv("LTNG_HOME", str(tmp_path / "colleague"))
    pair(monkeypatch, code, port)
    config("2.0.0")
    assert deploy() == 1
    assert cli.main(["deploy", "-C", str(project), "--dev"]) == 0
    assert cli.main(["keys", "list", "-C", str(project)]) == 1
    monkeypatch.setenv("LTNG_HOME", str(tmp_path / "pc"))
    capsys.readouterr()
    assert cli.main(["keys", "list", "-C", str(project)]) == 0
    keys = {line.split()[1]: line.split()[0] for line in capsys.readouterr().out.splitlines()}
    assert cli.main(["keys", "remove", keys["admin"], "-C", str(project)]) == 1  # last admin
    assert cli.main(["keys", "remove", keys["dev"], "-C", str(project)]) == 0


@pytest.mark.skipif(not shutil.which("go"), reason="Go is not installed")
def test_go_project_is_cross_compiled(receiver):
    state, project, config, deploy, _ = receiver
    (project / "main.py").unlink()
    (project / "go.mod").write_text("module demo\n\ngo 1.21\n")
    (project / "main.go").write_text("package main\n\nfunc main() {}\n")
    config("1.0.0")
    assert deploy() == 0
    program = state / "apps/demo/current/demo"
    assert program.read_bytes()[:4] == b"\x7fELF" and os.access(program, os.X_OK)
