import hashlib
import http.client
import json
import secrets
import socket
import ssl
import stat
import threading
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lightning_deploy import protocol as p
from lightning_deploy.server import auth
from lightning_deploy.server import http as server_http
from lightning_deploy.server.release import RolledBack

TLS = ssl._create_unverified_context()  # the real client pins the fingerprint instead
BODY = b"archive bytes" * 100


SERVER = [""]  # fingerprint of the receiver under test


class Install:
    def __init__(self):
        self.calls, self.error = [], None
        self.entered, self.release = threading.Event(), threading.Event()
        self.release.set()

    def __call__(self, meta, archive):
        self.calls.append((meta, archive.read_bytes()))
        self.entered.set()
        assert self.release.wait(10)
        if self.error:
            raise self.error
        return "deployed"


@pytest.fixture
def install():
    return Install()


@pytest.fixture
def server(tmp_path, install):
    srv = server_http.make_server(tmp_path, 0, install)
    SERVER[0] = srv.fingerprint
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    yield srv
    install.release.set()
    srv.shutdown()
    srv.server_close()


def post(server, path, body, headers):
    conn = http.client.HTTPSConnection("127.0.0.1", server.server_port, context=TLS, timeout=10)
    try:
        conn.request("POST", path, body, headers)
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def pair(server, secret, key, **extra):
    body = {"secret": secret, "public": p.public_text(key), "user": "lu"} | extra
    return post(server, "/pair", json.dumps(body).encode(), {})


@pytest.fixture
def key(server, tmp_path):
    key = Ed25519PrivateKey.generate()
    secret = server_http.new_pairing_code(tmp_path).split("-")[0]
    assert pair(server, secret, key) == (200, {"ok": True})
    return key


def signed(key, body=BODY, *, at=None, nonce=None, sha=None, meta=None):
    at = str(int(at or time.time()))
    nonce = nonce or secrets.token_hex(16)
    sha = sha or hashlib.sha256(body).hexdigest()
    meta = meta or p.encode_meta({"project": "demo", "env": "prod"})
    return {
        p.H_KEY: p.key_id(p.public_text(key)),
        p.H_TIME: at,
        p.H_NONCE: nonce,
        p.H_META: meta,
        p.H_BODY_SHA: sha,
        p.H_SIGNATURE: p.sign(key, SERVER[0], "POST", "/deploy", at, nonce, meta, sha),
    }


def test_code_fingerprint_and_files(server, tmp_path, key):
    code = server_http.new_pairing_code(tmp_path)
    secret, fp = code.split("-")
    with socket.create_connection(("127.0.0.1", server.server_port)) as raw:
        with TLS.wrap_socket(raw) as tls:
            assert p.fingerprint(tls.getpeercert(binary_form=True)) == fp
            assert tls.version() in ("TLSv1.2", "TLSv1.3")
    assert secret not in (tmp_path / "pairing.json").read_text()
    for name in ("tls.key", "tls.crt", "keys.json", "pairing.json"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600
    assert server_http.new_pairing_code(tmp_path).split("-")[1] == fp


def test_pairing_once(server, tmp_path):
    secret = server_http.new_pairing_code(tmp_path).split("-")[0]
    assert pair(server, secret, Ed25519PrivateKey.generate())[0] == 200
    assert pair(server, secret, Ed25519PrivateKey.generate())[0] == 403


def test_wrong_codes_do_not_cancel_pairing(server, tmp_path):
    secret = server_http.new_pairing_code(tmp_path).split("-")[0]
    for _ in range(5):
        assert pair(server, "wrong", Ed25519PrivateKey.generate())[0] == 403
    assert pair(server, secret, Ed25519PrivateKey.generate())[0] == 200


def test_expired_code(server, tmp_path, monkeypatch):
    secret = server_http.new_pairing_code(tmp_path).split("-")[0]
    later = time.time() + auth.PAIRING_TTL + 1
    monkeypatch.setattr(auth.time, "time", lambda: later)
    assert pair(server, secret, Ed25519PrivateKey.generate())[0] == 403


@pytest.mark.parametrize("body", [b"nope", b"[]", b"{}", b"[" * 4000, b'{"secret":1,"public":2,"user":3}'])
def test_bad_pair_body(server, body):
    assert post(server, "/pair", body, {})[0] == 400


def test_bad_public_key(server, tmp_path):
    secret = server_http.new_pairing_code(tmp_path).split("-")[0]
    body = json.dumps({"secret": secret, "public": "AAAA", "user": "lu"}).encode()
    assert post(server, "/pair", body, {})[0] == 400


def test_deploy(server, key, install, tmp_path):
    assert post(server, "/deploy", BODY, signed(key)) == (200, {"ok": True, "message": "deployed"})
    assert install.calls == [({"project": "demo", "env": "prod", "user": "lu", "key": p.key_id(p.public_text(key))}, BODY)]
    assert not list(tmp_path.glob("*.tar.gz"))


@pytest.mark.parametrize(
    "error, status, message",
    [
        (RolledBack("back"), 422, "back"),
        (p.LtngError("bad version"), 400, "bad version"),
        (RuntimeError("/secret/path"), 500, "Internal server error"),
    ],
)
def test_install_errors(server, key, install, error, status, message):
    install.error = error
    assert post(server, "/deploy", BODY, signed(key)) == (status, {"ok": False, "error": message})
    install.error = None
    assert post(server, "/deploy", BODY, signed(key))[0] == 200


def test_unknown_key(server, key, install):
    assert post(server, "/deploy", BODY, signed(Ed25519PrivateKey.generate()))[0] == 401
    assert not install.calls


def test_request_signed_for_another_server_refused(server, key, install):
    SERVER[0] = "0" * 32
    assert post(server, "/deploy", BODY, signed(key))[0] == 401
    assert not install.calls


def test_bad_signature(server, key, install):
    headers = signed(key) | {p.H_META: p.encode_meta({"project": "other"})}
    assert post(server, "/deploy", BODY, headers)[0] == 401
    assert not install.calls


def test_replayed_nonce_even_after_restart(server, key, install, tmp_path):
    headers = signed(key)
    assert post(server, "/deploy", BODY, headers)[0] == 200
    assert post(server, "/deploy", BODY, headers)[0] == 401
    other = server_http.make_server(tmp_path, 0, install)
    threading.Thread(target=other.serve_forever, args=(0.02,), daemon=True).start()
    try:
        assert post(other, "/deploy", BODY, headers)[0] == 401
    finally:
        other.shutdown()
        other.server_close()
    assert len(install.calls) == 1


@pytest.mark.parametrize("offset", [-p.CLOCK_SKEW - 5, p.CLOCK_SKEW + 5])
def test_stale_clock(server, key, offset):
    status, reply = post(server, "/deploy", BODY, signed(key, at=time.time() + offset))
    assert status == 401 and "clock" in reply["error"]


def test_body_hash_mismatch(server, key, install):
    assert post(server, "/deploy", BODY, signed(key, sha="0" * 64))[0] == 400
    assert not install.calls


def test_too_large(server, key, install, monkeypatch):
    monkeypatch.setattr(server_http, "MAX_ARCHIVE", 10)
    assert post(server, "/deploy", BODY, signed(key))[0] == 413
    assert not install.calls


def test_big_refused_body_still_gets_the_answer(server, key):
    body = b"x" * (8 * 1024 * 1024)
    assert post(server, "/deploy", body, signed(key, body, at=1))[0] == 401


def test_huge_headers(server):
    headers = {f"X-{i}": "a" * 8000 for i in range(10)}
    assert post(server, "/pair", b"{}", headers)[0] == 431


def test_unknown_path_and_method(server):
    assert post(server, "/nope", b"", {})[0] == 400
    conn = http.client.HTTPSConnection("127.0.0.1", server.server_port, context=TLS, timeout=10)
    conn.request("GET", "/deploy")
    response = conn.getresponse()
    assert response.status == 501 and json.loads(response.read())["ok"] is False


def test_concurrent_deploy(server, key, install):
    install.release.clear()
    first = []
    thread = threading.Thread(target=lambda: first.append(post(server, "/deploy", BODY, signed(key))))
    thread.start()
    assert install.entered.wait(10)
    assert post(server, "/deploy", BODY, signed(key))[0] == 409
    install.release.set()
    thread.join(10)
    assert first[0][0] == 200


def test_silent_clients_do_not_block(server, key):
    silent = [socket.create_connection(("127.0.0.1", server.server_port)) for _ in range(3)]
    start = time.time()
    assert post(server, "/deploy", BODY, signed(key))[0] == 200
    assert time.time() - start < 5
    for sock in silent:
        sock.close()


def test_slow_client_is_cut(server, monkeypatch):
    monkeypatch.setattr(server_http, "HEADER_DEADLINE", 0.3)
    with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as raw:
        with TLS.wrap_socket(raw) as tls:
            tls.sendall(b"POST /pair HTTP/1.1\r\n")
            assert tls.recv(100) == b""


@pytest.mark.parametrize("limit, sources", [
    ("MAX_PER_ADDRESS", ["127.0.0.1", "127.0.0.2", "127.0.0.3"]),  # loopback counts as one address
    ("MAX_CONNECTIONS", ["127.0.0.1"] * 3),
])
def test_silent_connections_give_way(server, key, monkeypatch, limit, sources):
    monkeypatch.setattr(server_http, limit, 3)
    held = [socket.create_connection(("127.0.0.1", server.server_port), timeout=5, source_address=(source, 0))
            for source in sources]
    assert post(server, "/deploy", BODY, signed(key))[0] == 200
    assert held[0].recv(1) == b""  # only the oldest was closed
    held[2].settimeout(0.2)
    with pytest.raises(TimeoutError):
        held[2].recv(1)
    for sock in held:
        sock.close()


def test_signed_connections_are_not_evicted(server, key, install, monkeypatch):
    monkeypatch.setattr(server_http, "MAX_CONNECTIONS", 1)
    install.release.clear()
    first = []
    thread = threading.Thread(target=lambda: first.append(post(server, "/deploy", BODY, signed(key))))
    thread.start()
    assert install.entered.wait(10)
    with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as extra:
        assert extra.recv(1) == b""
    install.release.set()
    thread.join(10)
    assert first[0][0] == 200


@pytest.mark.parametrize(
    "address, private",
    [
        ("127.0.0.1", True), ("10.1.2.3", True), ("172.31.0.1", True), ("192.168.1.9", True),
        ("169.254.3.4", True), ("100.64.0.1", True), ("100.127.255.254", True), ("::1", True),
        ("fd00::1", True), ("fe80::1%eth0", True), ("::ffff:192.168.0.1", True),
        ("8.8.8.8", False), ("100.128.0.1", False), ("172.32.0.1", False), ("192.0.2.1", False),
        ("0.0.0.0", False), ("::ffff:8.8.8.8", False), ("2001:4860::1", False), ("garbage", False),
    ],
)  # fmt: skip
def test_address_check(address, private):
    assert auth.is_private(address) is private


def test_public_address_refused(server, monkeypatch):
    monkeypatch.setattr(auth, "is_private", lambda address: False)
    with pytest.raises((OSError, http.client.HTTPException)):
        post(server, "/pair", b"{}", {})
    server.allow_public = True
    assert post(server, "/pair", b"{}", {})[0] == 400
