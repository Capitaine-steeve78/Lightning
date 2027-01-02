"""The optional third-party program: it may allow a deployment, refuse it, or take it over."""

import hashlib
import hmac
import json
import secrets
import threading
import urllib.parse
import urllib.request
from pathlib import Path

from ..protocol import LtngError, write_atomic
from . import auth

TIMEOUT = 30  # the whole exchange
DECISIONS = ("allow", "refuse", "handled")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # only the address the admin authorized is trusted


# no proxy either: the server's environment must not reroute the question
_OPENER = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))


def _load(state: Path) -> dict | None:
    try:
        return json.loads((state / "hook.json").read_text())
    except FileNotFoundError:
        return None


def url(state: Path) -> str | None:
    return (_load(state) or {}).get("url")


def set_by(state: Path) -> str | None:
    """The id of the key that authorized the program."""
    return (_load(state) or {}).get("by")


def set_url(state: Path, address: object, by: str | None = None) -> str:
    """Authorize `address`; return the secret that signs what is sent to it."""
    parts = urllib.parse.urlsplit(address) if isinstance(address, str) else None
    if not parts or parts.scheme not in ("http", "https") or not parts.hostname:
        raise LtngError("The address must be an http:// or https:// URL")
    secret = secrets.token_hex(32)
    with auth.admin_lock(state, by):
        write_atomic(state / "hook.json", json.dumps({"url": address, "secret": secret, "by": by}).encode())
    return secret


def remove(state: Path, by: str | None = None) -> None:
    with auth.admin_lock(state, by):
        (state / "hook.json").unlink(missing_ok=True)


def _sign(secret: str, data: bytes) -> str:
    return hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()


def _exchange(hook: dict, body: bytes, answers: list) -> None:
    signature = _sign(hook["secret"], body)
    request = urllib.request.Request(hook["url"], body, {
        "Content-Type": "application/json", "X-Ltng-Signature": signature})
    try:
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            raw, signed = response.read(64 * 1024), response.headers.get("X-Ltng-Signature", "")
        # the request's signature is part of it: an answer is good for one question only
        if hmac.compare_digest(_sign(hook["secret"], signature.encode() + raw).encode(), signed.encode()):
            answer = json.loads(raw)
            answers.append((answer["decision"], str(answer.get("reason", ""))[:500]))
    except Exception:  # whatever goes wrong means "no answer", which installs nothing
        pass


def ask(state: Path, info: dict) -> tuple[str | None, str]:
    """(decision, reason). "allow" without a third party, None if it gave no usable answer."""
    hook = _load(state)
    if not hook:
        return "allow", ""
    body = json.dumps(info | {"nonce": secrets.token_hex(16)}).encode()
    # urllib's timeout is per read, so a thread bounds the total
    # shortcut: a program that trickles its answer keeps its thread a while, close the socket if that ever adds up
    answers: list[tuple] = []
    thread = threading.Thread(target=_exchange, args=(hook, body, answers), daemon=True)
    thread.start()
    thread.join(TIMEOUT)
    decision, reason = answers[0] if answers else (None, "")
    if _load(state) != hook:
        raise LtngError("The third-party program was changed or removed meanwhile: nothing was installed")
    return (decision, reason) if decision in DECISIONS else (None, "")
