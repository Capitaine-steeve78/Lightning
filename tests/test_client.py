import datetime
import hashlib
import io
import json
import socket
import ssl
import subprocess
import tarfile
import threading
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from lightning_deploy import cli, protocol
from lightning_deploy.client import config, connection, gitsend
from lightning_deploy.protocol import LtngError

CONF = """
[project]
name = "my-app"
version = "1.0.0"
[server]
host = "127.0.0.1"
port = {port}
[service]
exec = "uv run --no-sync main.py"
protect = ["data/"]
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("LTNG_HOME", str(tmp_path / "home"))
    empty = tmp_path / "gitconfig"
    empty.write_text("[user]\nname = Tést\nemail = t@example.invalid\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def git(where, *args):
    return subprocess.run(["git", *args], cwd=where, check=True, capture_output=True).stdout.decode()


def write(root: Path, files: dict):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def project(root: Path, port=7420, files=None) -> Path:
    write(root, {"lightning.conf": CONF.format(port=port), "main.py": "print('é')\n", **(files or {})})
    return root


def names(archive: Path):
    with tarfile.open(archive) as tar:
        return sorted(tar.getnames())


def send(root: Path, tmp_path: Path, message="msg"):
    conf = config.load_config(root / "lightning.conf")
    commit = gitsend.commit(root, conf, message)
    archive = tmp_path / "out.tar.gz"
    gitsend.build_archive(root, commit, conf.protect, archive)
    return commit, archive


def test_config(tmp_path):
    conf = config.load_config(project(tmp_path) / "lightning.conf")
    assert (conf.name, conf.port, conf.protect, conf.wait, conf.check) == ("my-app", 7420, ("data/",), 10, "")


@pytest.mark.parametrize("old,new", [
    ('name = "my-app"', 'name = "My App"'),
    ('version = "1.0.0"', 'version = "one"'),
    ('protect = ["data/"]', 'protect = ["../x"]'),
    ('protect = ["data/"]', 'protect = ["/etc"]'),
    ('protect = ["data/"]', 'protect = ["."]'),
    ("port = 7420", "port = true"),
    ("[server]", "[srv]"),
    ('host = "127.0.0.1"', 'host = "a\\u001b[2J"'),
    ("[project]", "[project"),
])
def test_config_invalid(tmp_path, old, new):
    path = tmp_path / "lightning.conf"
    path.write_text(CONF.format(port=7420).replace(old, new), encoding="utf-8")
    with pytest.raises(LtngError):
        config.load_config(path)


SECRETS = ["deploy.key", "id_ecdsa", "sub/id_dsa.bak", "a.P12", "a.pfx", ".env", ".env.prod", "sub/.ENV", "server.pem", "sub/id_rsa", "id_ed25519.pub", "cfg/.env/x", "data/db.txt"]


@pytest.mark.parametrize("tracked", [False, True])
def test_secrets_never_sent(tmp_path, tracked):
    root = project(tmp_path / "p", files={n: "secret\n" for n in SECRETS})
    git(root, "init", "-q")
    if tracked:
        git(root, "add", "-A")
        git(root, "commit", "-qm", "oops")
        for n in SECRETS:
            (root / n).write_text("changed\n", encoding="utf-8")
        (root / "main.py").write_text("print(2)\n", encoding="utf-8")
    commit, archive = send(root, tmp_path)
    assert names(archive) == ["lightning.conf", "main.py"]
    changed = git(root, "show", "--name-only", "--format=", commit).split()
    assert not set(changed) & set(SECRETS)


def test_ignored_secrets_and_ignored_protect(tmp_path):
    root = project(tmp_path / "p", files={".gitignore": ".env\ndata/\n", ".env": "x", "data/a": "x",
                                          ".venv/pyvenv.cfg": "x", "é.txt": "é"})
    git(root, "init", "-q")
    _, archive = send(root, tmp_path)
    assert names(archive) == [".gitignore", "lightning.conf", "main.py", "é.txt"]


@pytest.mark.parametrize("entry", ["db.sqlite", "[x]", "!a", "^b", "é d", "Data"])
@pytest.mark.parametrize("ignored", [False, True])
def test_protect_names(tmp_path, entry, ignored):
    root = project(tmp_path / "p", files={entry: "x", ".gitignore": "*\n!*.py\n!*.conf\n" if ignored else ""})
    path = root / "lightning.conf"
    path.write_text(path.read_text(encoding="utf-8").replace('"data/"', json.dumps(entry)), encoding="utf-8")
    git(root, "init", "-q")
    _, archive = send(root, tmp_path)
    assert entry not in names(archive)
    assert entry not in git(root, "-c", "core.quotepath=false", "ls-files").splitlines()


def test_subfolder_only(tmp_path):
    repo = tmp_path / "repo"
    write(repo, {"outside.txt": "1", "app/x/y.py": "y = 1\n"})
    project(repo / "app")
    git(repo, "init", "-q")
    git(repo, "add", "outside.txt")
    git(repo, "commit", "-qm", "base")
    (repo / "outside.txt").write_text("2", encoding="utf-8")
    git(repo, "add", "outside.txt")
    write(repo, {"other.txt": "new"})
    commit, archive = send(repo / "app", tmp_path)
    assert names(archive) == ["lightning.conf", "main.py", "x/y.py"]
    assert sorted(git(repo, "show", "--name-only", "--format=", commit).split()) == \
        ["app/lightning.conf", "app/main.py", "app/x/y.py"]
    assert git(repo, "status", "--porcelain").split() == ["M", "outside.txt", "??", "other.txt"]


def test_unchanged_reuses_head_and_symlinks_skipped(tmp_path):
    root = project(tmp_path / "p")
    git(root, "init", "-q")
    try:
        (root / "link").symlink_to("main.py")
    except OSError:
        pytest.skip("no symlinks")
    first, archive = send(root, tmp_path)
    assert names(archive) == ["lightning.conf", "main.py"]
    assert send(root, tmp_path)[0] == first


def test_compile_error_makes_no_commit(tmp_path):
    root = project(tmp_path / "p", files={"bad.py": "def (:\n"})
    git(root, "init", "-q")
    with pytest.raises(LtngError, match="bad.py"):
        send(root, tmp_path)
    assert git(root, "rev-list", "--all") == ""


def test_identity_problem(tmp_path, monkeypatch):
    (tmp_path / "gitconfig").write_text("[user]\nuseConfigOnly = true\n", encoding="utf-8")
    for var in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(var, raising=False)
    root = project(tmp_path / "p")
    git(root, "init", "-q")
    with pytest.raises(LtngError, match="git config --global user.email"):
        send(root, tmp_path)


def test_failed_commit(tmp_path):
    root = project(tmp_path / "p")
    git(root, "init", "-q")
    hook = root / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\necho hook says no >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    with pytest.raises(LtngError, match="hook says no"):
        send(root, tmp_path)


def test_not_a_repository(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    with pytest.raises(LtngError, match="git init"):
        send(project(tmp_path / "p"), tmp_path)


class Server:
    """TLS server on 127.0.0.1 that records every byte received."""

    def __init__(self, tmp_path):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test")])
        now = datetime.datetime.now(datetime.UTC)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
                .sign(key, hashes.SHA256()))
        self.fingerprint = protocol.fingerprint(cert.public_bytes(serialization.Encoding.DER))
        pem = tmp_path / "server.pem"
        pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(pem)
        self.reply = (200, {"ok": True, "message": "done"})
        self.requests = []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.done = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            try:
                raw, _ = self.sock.accept()
            except OSError:
                return
            head, headers, body = b"", {}, b""
            try:
                with self.context.wrap_socket(raw, server_side=True) as conn:
                    conn.settimeout(5)
                    stream = conn.makefile("rb")
                    while (line := stream.readline()) not in (b"", b"\r\n"):
                        head += line
                        name, _, value = line.decode().partition(":")
                        headers[name.lower()] = value.strip()
                    body = stream.read(int(headers.get("content-length", 0)))
                    if head:
                        self.requests.append((head, headers, body))
                        status, data = self.reply
                        payload = json.dumps(data).encode()
                        conn.sendall(b"HTTP/1.1 %d X\r\nContent-Length: %d\r\n\r\n%s" % (status, len(payload), payload))
            except OSError:
                pass  # the client hung up
            if not head:
                self.requests.append((head, headers, body))
            self.done.set()


@pytest.fixture
def server(tmp_path):
    server = Server(tmp_path)
    yield server
    server.sock.close()


def test_pair_then_signed_deploy(tmp_path, server):
    connection.pair("127.0.0.1", server.port, f"s3cret-{server.fingerprint}")
    sent = json.loads(server.requests[0][2])
    assert sent["secret"] == "s3cret" and sent["user"]
    conf = config.load_config(project(tmp_path / "p", server.port) / "lightning.conf")
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(b"x" * 100_000)
    assert connection.deploy(conf, {"project": "my-app"}, archive)["message"] == "done"
    head, h, body = server.requests[1]
    assert head.startswith(b"POST /deploy ") and body == archive.read_bytes()
    get = lambda name: h[name.lower()]
    assert get(protocol.H_KEY) == protocol.key_id(sent["public"])
    assert get(protocol.H_BODY_SHA) == hashlib.sha256(body).hexdigest()
    assert protocol.verify(sent["public"], get(protocol.H_SIGNATURE), server.fingerprint, "POST", "/deploy", get(protocol.H_TIME),
                           get(protocol.H_NONCE), get(protocol.H_META), get(protocol.H_BODY_SHA))
    server.reply = (422, {"ok": False, "error": "rolled back"})
    with pytest.raises(LtngError, match="rolled back"):
        connection.deploy(conf, {}, archive)


def test_fingerprint_mismatch_sends_nothing(tmp_path, server):
    with pytest.raises(LtngError, match="fingerprint"):
        connection.pair("127.0.0.1", server.port, "s3cret-" + "0" * 32)
    assert server.done.wait(5) and server.requests[-1] == (b"", {}, b"")
    server.done.clear()
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "home/servers.json").write_text(json.dumps({f"127.0.0.1:{server.port}": "0" * 32}), encoding="utf-8")
    conf = config.load_config(project(tmp_path / "p", server.port) / "lightning.conf")
    with pytest.raises(LtngError, match="fingerprint"):
        connection.deploy(conf, {}, tmp_path / "p/main.py")
    assert server.done.wait(5) and server.requests[-1] == (b"", {}, b"")


def test_not_paired_and_bad_code(tmp_path):
    conf = config.load_config(project(tmp_path / "p") / "lightning.conf")
    with pytest.raises(LtngError, match="ltng pair"):
        connection.deploy(conf, {}, tmp_path / "p/main.py")
    with pytest.raises(LtngError, match="pairing code"):
        connection.pair("127.0.0.1", 1, "nofingerprint")
    with pytest.raises(LtngError, match="Cannot reach"):
        connection.pair("127.0.0.1", 1, "s-" + "0" * 32)


def test_cli_init_pair_deploy(tmp_path, server, monkeypatch, capsys):
    root = tmp_path / "My_App"
    write(root, {"main.py": "print(1)\n"})
    git(root, "init", "-q")
    answers = iter(["", "127.0.0.1", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli.main(["init", "-C", str(root)]) == 0
    assert config.load_config(root / "lightning.conf").name == "my-app"
    assert cli.main(["init", "-C", str(root)]) == 1
    text = (root / "lightning.conf").read_text(encoding="utf-8").replace("7420", str(server.port))
    (root / "lightning.conf").write_text(text, encoding="utf-8")
    answers = iter([f"s-{server.fingerprint}"])
    assert cli.main(["pair", "127.0.0.1", "--port", str(server.port)]) == 0

    answers = iter(["n"])
    capsys.readouterr()
    assert cli.main(["deploy", "-C", str(root)]) == 1
    assert "sent:\n  lightning.conf\n  main.py\n" in capsys.readouterr().out
    assert [r[0].split()[1] for r in server.requests] == [b"/pair", b"/admin"]  # asked its status, sent nothing

    server.reply = (409, {"ok": False, "error": "busy"})
    assert cli.main(["deploy", "-C", str(root), "--confirm", "-m", "first"]) == 1
    assert git(root, "for-each-ref", "refs/lightning") == ""

    server.reply = (200, {"ok": True, "message": "done"})
    answers = iter(["y", "notes é"])
    assert cli.main(["deploy", "-C", str(root)]) == 0
    head = git(root, "rev-parse", "HEAD").strip()
    assert git(root, "rev-parse", "refs/lightning/deploys/0.1.0").strip() == head
    _, h, body = server.requests[-1]
    meta = protocol.decode_meta(h[protocol.H_META.lower()])
    assert meta["message"] == "notes é" and meta["commit"] == head and meta["protect"] == []
    assert set(meta) == {"project", "version", "version_name", "message", "commit", "user", "protect",
                         "exec", "wait", "check", "env"}
    with tarfile.open(fileobj=io.BytesIO(body)) as tar:
        assert sorted(tar.getnames()) == ["lightning.conf", "main.py"]
    assert "done" in capsys.readouterr().out
