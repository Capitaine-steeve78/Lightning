"""Pairing and signed requests over TLS with a pinned server certificate."""

import getpass
import hashlib
import http.client
import json
import os
import secrets
import ssl
import sys
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .. import protocol
from ..protocol import LtngError
from .config import Config

CONNECT_TIMEOUT = 15
REPLY_TIMEOUT = 900  # the server installs dependencies and watches the service before answering


def _home() -> Path:
    home = Path(os.environ.get("LTNG_HOME") or Path.home() / ".ltng")
    if sys.platform == "win32":
        # Windows ignores the 0600 of key.pem: only the user's own folder is closed to the other accounts
        if not home.resolve().is_relative_to(Path.home().resolve()):
            raise LtngError(f"LTNG_HOME must be inside {Path.home()}: other users of this PC could read your key in {home}")
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        return home
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = home.stat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise LtngError(f"Other users can change {home}: it must belong to you, with `chmod 700`")
    return home


def _key() -> Ed25519PrivateKey:
    path = _home() / "key.pem"
    if not path.exists():
        pem = Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            file.write(pem)
    try:
        return serialization.load_pem_private_key(path.read_bytes(), password=None)
    except ValueError:
        raise LtngError(f"{path} is damaged: delete it and pair again") from None


def _servers() -> dict:
    path = _home() / "servers.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise LtngError(f"{path} is damaged: delete it and pair again") from None


def _connect(host: str, port: int, fingerprint: str) -> http.client.HTTPSConnection:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # self-signed: trust comes from the fingerprint
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    conn = http.client.HTTPSConnection(host, port, timeout=CONNECT_TIMEOUT, context=context)
    try:
        conn.connect()
    except OSError as exc:
        raise LtngError(f"Cannot reach {host}:{port}: {exc}") from None
    conn.auto_open = 0  # never reconnect without checking the certificate again
    if protocol.fingerprint(conn.sock.getpeercert(binary_form=True)) != fingerprint:
        conn.close()
        raise LtngError(f"Server fingerprint of {host}:{port} does not match: nothing was sent. "
                        "If the receiver was reinstalled, pair again.")
    return conn


def _post(conn: http.client.HTTPSConnection, path: str, body, headers: dict) -> dict:
    try:
        conn.sock.settimeout(REPLY_TIMEOUT)
        try:
            conn.request("POST", path, body, headers)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLEOFError):
            pass  # the server may have refused before reading the body: its answer says why
        response = conn.getresponse()
        status, raw = response.status, response.read(64 * 1024)
    except (OSError, http.client.HTTPException) as exc:
        raise LtngError(f"Connection to the server was lost: {exc!r}") from None
    finally:
        conn.close()
    try:
        reply = protocol.printable(json.loads(raw))
        if status == 200 and reply["ok"]:
            return reply
        error = str(reply["error"])
    except (ValueError, KeyError, TypeError):
        error = f"Unexpected answer from the server (HTTP {status})"
    raise LtngError(error)


def pair(host: str, port: int, code: str) -> None:
    secret, _, fingerprint = code.strip().partition("-")
    fingerprint = fingerprint.lower()
    if not secret or len(fingerprint) != 32 or set(fingerprint) - set("0123456789abcdef"):
        raise LtngError("Invalid pairing code: copy it exactly as the server printed it")
    public = protocol.public_text(_key())
    body = json.dumps({"secret": secret, "public": public, "user": getpass.getuser()}).encode()
    _post(_connect(host, port, fingerprint), "/pair", body, {"Content-Type": "application/json"})
    servers = _servers() | {f"{host}:{port}": fingerprint}
    protocol.write_atomic(_home() / "servers.json", json.dumps(servers, indent=2).encode())


def _signed(config: Config, path: str, meta: dict, body, body_sha: str, size: int) -> dict:
    fingerprint = _servers().get(f"{config.host}:{config.port}")
    if not fingerprint:
        raise LtngError(f"Not paired with {config.host}:{config.port}: "
                        f"run `ltng pair {config.host} --port {config.port}`")
    key = _key()
    conn = _connect(config.host, config.port, fingerprint)
    stamp, nonce, encoded = str(int(time.time())), secrets.token_hex(16), protocol.encode_meta(meta)
    return _post(conn, path, body, {
        "Content-Type": "application/gzip",
        "Content-Length": str(size),
        protocol.H_KEY: protocol.key_id(protocol.public_text(key)),
        protocol.H_TIME: stamp,
        protocol.H_NONCE: nonce,
        protocol.H_META: encoded,
        protocol.H_BODY_SHA: body_sha,
        protocol.H_SIGNATURE: protocol.sign(key, fingerprint, "POST", path, stamp, nonce, encoded, body_sha),
    })


def deploy(config: Config, meta: dict, archive: Path) -> dict:
    with archive.open("rb") as body:
        body_sha = hashlib.file_digest(body, "sha256").hexdigest()
        size = body.tell()
        body.seek(0)
        return _signed(config, "/deploy", meta, body, body_sha, size)


def admin(config: Config, action: str, **params) -> dict:
    """A signed request without body: status, keys and third party."""
    return _signed(config, "/admin", {"action": action} | params, b"", hashlib.sha256().hexdigest(), 0)
