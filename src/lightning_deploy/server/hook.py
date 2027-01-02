"""The optional third-party program: it may allow a deployment, refuse it, or take it over."""

import hashlib
import hmac
import json
import secrets
import urllib.parse
import urllib.request
from pathlib import Path

from ..protocol import LtngError, write_atomic

TIMEOUT = 30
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
    write_atomic(state / "hook.json", json.dumps({"url": address, "secret": secret, "by": by}).encode())
    return secret


def remove(state: Path) -> None:
    (state / "hook.json").unlink(missing_ok=True)


def ask(state: Path, info: dict) -> tuple[str | None, str]:
    """(decision, reason). "allow" without a third party, None if it gave no usable answer."""
    hook = _load(state)
    if not hook:
        return "allow", ""
    body = json.dumps(info).encode()
    signature = hmac.new(hook["secret"].encode(), body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(hook["url"], body, {
        "Content-Type": "application/json", "X-Ltng-Signature": signature})
    try:
        # shortcut: the timeout is per read, a trickling program can exceed it; an admin chose the program
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            answer = json.loads(response.read(64 * 1024))
        decision, reason = answer["decision"], str(answer.get("reason", ""))[:500]
    except Exception:  # whatever goes wrong means "no answer", which installs nothing
        return None, ""
    return (decision, reason) if decision in DECISIONS else (None, "")
