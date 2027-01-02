"""Receiver identity, pairing, paired keys and replay protection.

All state is in files, changed under one file lock: `server pair` runs in another process than the receiver.
"""

import base64
import contextlib
import datetime
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import time
import unicodedata
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .. import protocol

PAIRING_TTL = 15 * 60

# A new level of rights is one more line here.
ROLES = {
    "dev": {"status", "deploy-dev"},
    "prod": {"status", "deploy-dev", "deploy-prod"},
    "admin": {"status", "deploy-dev", "deploy-prod", "manage"},
}

_PRIVATE = [
    ipaddress.ip_network(net)
    for net in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16",
        "100.64.0.0/10", "::1/128", "fc00::/7", "fe80::/10",
    )
]  # fmt: skip


def is_private(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return any(ip in net for net in _PRIVATE)


@contextlib.contextmanager
def _locked(state: Path):
    import fcntl  # Linux only, and the CLI imports this module on Windows too

    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(state / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def admin_lock(state: Path, by: str | None):
    """The lock, for a change asked by key `by` (None: the server console)."""
    with _locked(state):
        # checked again under the lock: the key may have been removed since its request was signed
        if by and not may(_load(state / "keys.json").get(by), "manage"):
            raise protocol.LtngError("Your key no longer has the admin role")
        yield


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}


def _save(path: Path, value: dict) -> None:
    protocol.write_atomic(path, json.dumps(value).encode())


def ensure_certificate(state: Path) -> tuple[Path, Path, bytes]:
    """Return (certificate path, key path, certificate DER), creating them on first use."""
    cert_path, key_path = state / "tls.crt", state / "tls.key"
    with _locked(state):
        if not (cert_path.exists() and key_path.exists()):
            key = ec.generate_private_key(ec.SECP256R1())
            name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "lightning")])
            now = datetime.datetime.now(datetime.UTC)
            cert = (
                x509.CertificateBuilder()
                .subject_name(name)
                .issuer_name(name)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=3650))  # clients pin it
                .sign(key, hashes.SHA256())
            )
            pem = serialization.Encoding.PEM
            protocol.write_atomic(key_path, key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            protocol.write_atomic(cert_path, cert.public_bytes(pem))
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    return cert_path, key_path, cert.public_bytes(serialization.Encoding.DER)


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8", "surrogatepass")).hexdigest()


def new_pairing_code(state: Path, role: str = "admin", by: str | None = None) -> str:
    """Replace any pending code. The printed code carries the certificate fingerprint."""
    if role not in ROLES:
        raise protocol.LtngError(f"Unknown role {role!r}: choose {', '.join(ROLES)}")
    der = ensure_certificate(state)[2]
    secret = secrets.token_hex(16)
    with admin_lock(state, by):
        _save(state / "pairing.json", {"hash": _digest(secret), "expires": time.time() + PAIRING_TTL, "role": role})
    return f"{secret}-{protocol.fingerprint(der)}"


def valid_public_key(public: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public, validate=True))
    except ValueError:
        return False
    return True


def _plain_name(user: str) -> str:
    """ASCII only, so that two names that look the same are the same."""
    letters = "".join(c for c in unicodedata.normalize("NFKD", user) if not unicodedata.combining(c))
    return re.sub(r"[^A-Za-z0-9._-]+", "-", letters).strip("-") or "user"


def pair(state: Path, secret: str, public: str, user: str) -> bool:
    """Register `public` if `secret` is the pending code. The code works once."""
    with _locked(state):
        path = state / "pairing.json"
        pending = _load(path)
        if not pending or time.time() > pending["expires"]:
            path.unlink(missing_ok=True)
            return False
        # no try limit: the secret has 128 bits, and a limit would let anyone on the network cancel the code
        if not hmac.compare_digest(_digest(secret), pending["hash"]):
            return False
        path.unlink()
        keys = _load(state / "keys.json")
        had_admin = _has_admin(keys)
        # a name says who deployed: nobody may take another key's name
        taken = {_plain_name(key["user"]).casefold() for i, key in keys.items() if i != protocol.key_id(public)}
        base, number = _plain_name(user), 2
        user = base
        while user.casefold() in taken:
            user, number = f"{base}-{number}", number + 1
        keys[protocol.key_id(public)] = {"public": public, "user": user, "role": pending.get("role", "admin")}
        if had_admin and not _has_admin(keys):  # the only admin pairing again with a lesser code
            return False
        _save(state / "keys.json", keys)
    return True


def list_keys(state: Path) -> dict[str, dict]:
    with _locked(state):
        keys = _load(state / "keys.json")
    # keys paired before roles existed came from the server console: they are admins
    return {key_id: {"role": "admin"} | key for key_id, key in keys.items()}


def find_key(state: Path, key_id: str) -> dict | None:
    return list_keys(state).get(key_id)


def may(key: dict | None, right: str) -> bool:
    return key is not None and right in ROLES.get(key.get("role", "admin"), ())


def _has_admin(keys: dict) -> bool:
    return any(key.get("role", "admin") == "admin" for key in keys.values())


def remove_key(state: Path, key_id: str, by: str | None = None) -> None:
    with admin_lock(state, by):
        keys = _load(state / "keys.json")
        if key_id not in keys:
            raise protocol.LtngError(f"No key {key_id!r}")
        removed = keys.pop(key_id)
        if removed.get("role", "admin") == "admin" and not _has_admin(keys):
            raise protocol.LtngError("This is the last admin key: pair another admin first")
        _save(state / "keys.json", keys)
        (state / "pairing.json").unlink(missing_ok=True)  # the removed person may have created a code


def use_nonce(state: Path, key_id: str, nonce: str, sent: int) -> bool:
    """False if already used. Kept on disk so that a restart does not allow a replay."""
    with _locked(state):
        path = state / "nonces.json"
        now = time.time()
        seen = {name: until for name, until in _load(path).items() if until >= now}
        name = f"{key_id}:{nonce}"
        if name in seen:
            return False
        seen[name] = sent + protocol.CLOCK_SKEW + 1  # the clock check refuses it afterwards
        _save(path, seen)
    return True
