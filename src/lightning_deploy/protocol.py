"""What client and receiver must agree on. Standard library plus Ed25519."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # cryptography is slow to load: only the commands that sign or verify pay for it
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


DEFAULT_PORT = 7420
MAX_ARCHIVE = 500 * 1024 * 1024
CLOCK_SKEW = 300  # seconds

# Request headers
H_KEY, H_TIME, H_NONCE, H_SIGNATURE = "X-Ltng-Key", "X-Ltng-Time", "X-Ltng-Nonce", "X-Ltng-Signature"
H_META, H_BODY_SHA = "X-Ltng-Meta", "X-Ltng-Body-Sha256"

PROJECT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
VERSION = re.compile(r"v?\d{1,9}(\.\d{1,9}){0,3}")


class LtngError(Exception):
    """An error whose message is shown to the user as is."""


def printable(value):
    """Text we did not write goes to a terminal: no escape sequences or other control characters."""
    if isinstance(value, str):
        return "".join(c if c.isprintable() or c in "\n\t" else "?" for c in value)
    if isinstance(value, list):
        return [printable(item) for item in value]
    if isinstance(value, dict):
        return {key: printable(item) for key, item in value.items()}
    return value


def write_atomic(path, data: bytes) -> None:
    """Replace a file in one step; mkstemp creates it 0600."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    os.replace(tmp, path)


def version_key(version: str) -> tuple[int, ...]:
    """Comparable form of a version: v1.2 == 1.2.0 < 1.10."""
    if not VERSION.fullmatch(version):
        raise LtngError(f"Invalid version {version!r}: expected numbers such as 1.4.0")
    parts = [int(p) for p in version.removeprefix("v").split(".")]
    return tuple(parts + [0] * (4 - len(parts)))


def public_text(key: Ed25519PrivateKey | Ed25519PublicKey) -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    public = key.public_key() if isinstance(key, Ed25519PrivateKey) else key
    return base64.b64encode(public.public_bytes_raw()).decode()


def key_id(public: str) -> str:
    return hashlib.sha256(public.encode()).hexdigest()[:16]


def fingerprint(cert_der: bytes) -> str:
    """Server identity: first 32 hex characters of the certificate SHA-256."""
    return hashlib.sha256(cert_der).hexdigest()[:32]


def encode_meta(meta: dict) -> str:
    return base64.b64encode(json.dumps(meta, sort_keys=True).encode()).decode()


def decode_meta(text: str) -> dict:
    try:
        value = json.loads(base64.b64decode(text, validate=True))
    except ValueError as exc:
        raise LtngError("Invalid metadata header") from exc
    if not isinstance(value, dict):
        raise LtngError("Invalid metadata header")
    return value


def _signed_bytes(server: str, method: str, path: str, time: str, nonce: str, meta: str, body_sha: str) -> bytes:
    return "\n".join(("ltng1", server, method, path, time, nonce, meta, body_sha)).encode()


def sign(key: Ed25519PrivateKey, server: str, method: str, path: str, time: str, nonce: str, meta: str, body_sha: str) -> str:
    return base64.b64encode(key.sign(_signed_bytes(server, method, path, time, nonce, meta, body_sha))).decode()


def verify(public: str, signature: str, server: str, method: str, path: str, time: str, nonce: str, meta: str, body_sha: str) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public, validate=True))
        key.verify(base64.b64decode(signature, validate=True), _signed_bytes(server, method, path, time, nonce, meta, body_sha))
    except (InvalidSignature, ValueError):
        return False
    return True
