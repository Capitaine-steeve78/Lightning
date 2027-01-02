"""The receiver's HTTPS API. Every byte from the network is hostile, and this may run as root."""

import hashlib
import hmac
import http.client
import http.server
import json
import re
import socket
import ssl
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path

from .. import protocol
from . import auth, hook, release
from .auth import new_pairing_code
from .release import RolledBack

__all__ = ["make_server", "new_pairing_code", "serve"]

MAX_ARCHIVE = protocol.MAX_ARCHIVE
MAX_HEADERS = 32 * 1024
MAX_PAIR_BODY = 4096
MAX_CONNECTIONS, MAX_PER_ADDRESS = 64, 8
IO_TIMEOUT = 30  # one read or write
HEADER_DEADLINE = 15  # handshake, headers and pairing body together
BODY_DEADLINE = 15 * 60
CHUNK = 64 * 1024

Install = Callable[[dict, Path], str]


class _Refused(Exception):
    def __init__(self, status: int, message: str):
        self.status, self.message = status, message


def _shut(sock: socket.socket) -> None:
    try:
        # The plain socket method: SSLSocket.shutdown would drop TLS under the reading thread.
        socket.socket.shutdown(sock, socket.SHUT_RDWR)
    except OSError:
        pass


class _Deadline:
    """Cuts the connection after a total time: a socket timeout alone lets a client trickle bytes forever."""

    def __init__(self, sock: socket.socket):
        self.sock, self.timer = sock, None

    def start(self, seconds: float) -> None:
        self.cancel()
        self.timer = threading.Timer(seconds, self._cut)
        self.timer.daemon = True
        self.timer.start()

    def _cut(self) -> None:
        _shut(self.sock)

    def cancel(self) -> None:
        if self.timer:
            self.timer.cancel()


class _Slot:
    """One open connection, and whether a paired key signed its request."""

    def __init__(self, sock: socket.socket, address: str):
        self.sock, self.address = sock, address
        self.authenticated = self.evicted = False


class _CappedLines:
    def __init__(self, file, left: int):
        self.file, self.left = file, left

    def readline(self, limit: int = -1) -> bytes:
        line = self.file.readline(limit)
        self.left -= len(line)
        if self.left < 0:
            raise http.client.LineTooLong("header block")
        return line

    def read1(self, size: int) -> bytes:
        return self.file.read1(size)


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version, sys_version = "ltng", ""

    def __init__(self, sock, address, server, deadline: _Deadline, slot: _Slot):
        self.deadline, self.slot = deadline, slot
        self.unread = 0  # body bytes announced and not read yet
        super().__init__(sock, address, server)

    def parse_request(self) -> bool:
        file = self.rfile
        self.rfile = _CappedLines(file, MAX_HEADERS)
        try:
            return super().parse_request()
        finally:
            self.rfile = file

    def send_error(self, code, message=None, explain=None):
        """The standard library's own refusals, without echoing the request."""
        self._reply(code, {"ok": False, "error": self.responses.get(code, ("Error",))[0]})
        self.unread = 1024 * 1024  # unknown: up to where the client stops
        self._drain()

    def _reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            if self.path == "/pair":
                status, payload = self._pair()
            elif self.path == "/deploy":
                status, payload = self._deploy()
            elif self.path == "/admin":
                status, payload = self._admin()
            else:
                raise _Refused(400, "Unknown request")
        except _Refused as exc:
            status, payload = exc.status, {"ok": False, "error": exc.message}
        except Exception:
            traceback.print_exc()
            status, payload = 500, {"ok": False, "error": "Internal server error"}
        self._reply(status, payload)
        self._drain()

    def _drain(self) -> None:
        """Read what the client is still sending, or closing would reset the connection and lose the answer."""
        left = min(self.unread, protocol.MAX_ARCHIVE)
        if left <= 0:
            return
        self.deadline.start(BODY_DEADLINE if self.slot.authenticated else HEADER_DEADLINE)
        try:
            while left > 0 and (chunk := self.rfile.read1(min(CHUNK, left))):
                left -= len(chunk)
        except OSError:
            pass  # the answer is sent, nothing more to do

    def _length(self) -> int:
        values = self.headers.get_all("Content-Length", [])
        if len(values) != 1 or not re.fullmatch(r"[0-9]{1,12}", values[0]) or "Transfer-Encoding" in self.headers:
            raise _Refused(400, "A single Content-Length is required")
        self.unread = int(values[0])
        return self.unread

    def _header(self, name: str, pattern: str) -> str:
        values = self.headers.get_all(name, [])
        if len(values) != 1 or not re.fullmatch(pattern, values[0]):
            raise _Refused(401, f"Missing or invalid header {name}")
        return values[0]

    def _pair(self) -> tuple[int, dict]:
        length = self._length()
        if length > MAX_PAIR_BODY:
            raise _Refused(413, "Request too large")
        raw = self.rfile.read(length)
        self.unread = 0
        try:
            body = json.loads(raw)
            secret, public, user = body["secret"], body["public"], body["user"]
        except (ValueError, TypeError, KeyError, RecursionError):
            raise _Refused(400, "Invalid pairing request") from None
        if not all(isinstance(v, str) for v in (secret, public, user)) or len(user) > 100 or not user.isprintable():
            raise _Refused(400, "Invalid pairing request")
        if not auth.valid_public_key(public):
            raise _Refused(400, "Invalid public key")
        if not auth.pair(self.server.state, secret, public, user):
            raise _Refused(403, "Pairing refused: wrong, used or expired code. Create a new one on the server.")
        return 200, {"ok": True}

    def _authenticate(self) -> tuple[dict, str, str]:
        """Check the signed headers; return the key, the metadata and the expected body hash."""
        key_id = self._header(protocol.H_KEY, r"[0-9a-f]{16}")
        sent = self._header(protocol.H_TIME, r"[0-9]{1,12}")
        nonce = self._header(protocol.H_NONCE, r"[A-Za-z0-9_-]{16,128}")
        body_sha = self._header(protocol.H_BODY_SHA, r"[0-9a-f]{64}")
        signature = self._header(protocol.H_SIGNATURE, r"[A-Za-z0-9+/=]{1,128}")
        meta_text = self._header(protocol.H_META, r"[A-Za-z0-9+/=]+")
        key = auth.find_key(self.server.state, key_id)
        if key is None:
            raise _Refused(401, "Unknown key: pair this computer with the server first")
        if abs(time.time() - int(sent)) > protocol.CLOCK_SKEW:
            raise _Refused(401, "Request expired: check the clock of this computer and of the server")
        if not protocol.verify(key["public"], signature, self.server.fingerprint, "POST", self.path, sent, nonce, meta_text, body_sha):
            raise _Refused(401, "Invalid signature")
        self.server.keep(self.slot)
        if not auth.use_nonce(self.server.state, key_id, nonce, int(sent)):
            raise _Refused(401, "Request already received")
        try:
            meta = protocol.decode_meta(meta_text)
        except (protocol.LtngError, RecursionError):
            raise _Refused(400, "Invalid metadata header") from None
        return key, meta, body_sha

    def _require(self, key: dict, right: str) -> None:
        if not auth.may(key, right):
            raise _Refused(403, f"Your key has the {key['role']!r} role, which does not allow this")

    def _admin(self) -> tuple[int, dict]:
        length = self._length()
        key, meta, body_sha = self._authenticate()
        if length or body_sha != hashlib.sha256().hexdigest():
            raise _Refused(400, "This request takes no body")
        action = meta.get("action")
        self._require(key, "status" if action == "status" else "manage")
        state, key_id = self.server.state, self.headers[protocol.H_KEY]
        try:
            if action == "status":
                return 200, {"ok": True, "current": release.latest(state, meta.get("project"))}
            if action == "keys-list":
                keys = [{"id": i, "user": k["user"], "role": k["role"]} for i, k in auth.list_keys(state).items()]
                return 200, {"ok": True, "keys": keys}
            if action == "keys-invite":
                return 200, {"ok": True, "code": auth.new_pairing_code(state, str(meta.get("role")), by=key_id)}
            if action == "keys-remove":
                removed = str(meta.get("id"))
                auth.remove_key(state, removed, by=key_id)
                if hook.set_by(state) != removed:
                    return 200, {"ok": True}
                return 200, {"ok": True, "warning": "This key had set the third-party program, which is still active: "
                                                    "check it with `ltng hook show`"}
            if action == "hook-set":
                return 200, {"ok": True, "secret": hook.set_url(state, meta.get("url"), by=key_id)}
            if action == "hook-show":
                return 200, {"ok": True, "url": hook.url(state)}
            if action == "hook-remove":
                hook.remove(state, by=key_id)
                return 200, {"ok": True}
        except protocol.LtngError as exc:
            raise _Refused(400, str(exc)) from None
        raise _Refused(400, "Unknown action")

    def _deploy(self) -> tuple[int, dict]:
        length = self._length()
        # Everything is checked from the headers, before the body is read.
        key, meta, body_sha = self._authenticate()
        env = meta.get("env")
        if env not in ("dev", "prod"):
            raise _Refused(400, "Invalid metadata: env")
        self._require(key, f"deploy-{env}")
        # who launched it, as paired, not as claimed
        meta["user"], meta["key"] = key["user"], self.headers[protocol.H_KEY]
        if length > MAX_ARCHIVE:
            raise _Refused(413, "Archive too large")
        if not self.server.deploying.acquire(blocking=False):
            raise _Refused(409, "Another deployment is running, try again later")
        try:
            return self._install(meta, length, body_sha)
        finally:
            self.server.deploying.release()

    def _install(self, meta: dict, length: int, body_sha: str) -> tuple[int, dict]:
        with tempfile.NamedTemporaryFile(dir=self.server.state, prefix="upload-", suffix=".tar.gz") as file:
            digest = hashlib.sha256()
            self.deadline.start(BODY_DEADLINE)
            while self.unread:
                chunk = self.rfile.read1(min(CHUNK, self.unread))
                if not chunk:
                    raise _Refused(400, "Incomplete upload")
                self.unread -= len(chunk)
                digest.update(chunk)
                file.write(chunk)
            self.deadline.cancel()  # installing takes as long as it takes
            file.flush()
            if not hmac.compare_digest(digest.hexdigest(), body_sha):
                raise _Refused(400, "The archive does not match its signed hash")
            # an upload can last minutes: the key may have been removed meanwhile
            key = auth.find_key(self.server.state, meta["key"])
            if key is None:
                raise _Refused(401, "Your key was removed during the upload: nothing was installed")
            self._require(key, f"deploy-{meta['env']}")
            try:
                message = self.server.install(meta, Path(file.name))
            except RolledBack as exc:
                return 422, {"ok": False, "error": str(exc)}
            except protocol.LtngError as exc:
                return 400, {"ok": False, "error": str(exc)}
        return 200, {"ok": True, "message": message}


class _Server(http.server.ThreadingHTTPServer):
    request_queue_size = 32

    def __init__(self, state: Path, port: int, install: Install, allow_public: bool):
        cert, key, der = auth.ensure_certificate(state)
        self.fingerprint = protocol.fingerprint(der)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(cert, key)
        self.state, self.install, self.allow_public = state, install, allow_public
        self.deploying = threading.Lock()
        self.connections: dict[socket.socket, _Slot] = {}  # oldest first
        self.connections_lock = threading.Lock()
        super().__init__(("0.0.0.0", port), _Handler)

    def verify_request(self, request, client_address) -> bool:
        if self.allow_public or auth.is_private(client_address[0]):
            return True
        print(f"Refused public address {client_address[0]} (see --allow-public)", file=sys.stderr)
        return False

    def process_request(self, request, client_address):
        # a local user owns the whole loopback network: it counts as one address
        address = "127.0.0.1" if client_address[0].startswith("127.") else client_address[0]
        with self.connections_lock:
            same = [(key, slot) for key, slot in self.connections.items() if slot.address == address]
            crowd = same if len(same) >= MAX_PER_ADDRESS else list(self.connections.items())
            full = crowd is same or len(crowd) >= MAX_CONNECTIONS
            # a stranger that holds a connection open gives way: silence must not lock out the paired keys
            oldest = next(((key, slot) for key, slot in crowd if not slot.authenticated), None) if full else None
            if oldest:
                oldest[1].evicted = True
                _shut(oldest[1].sock)
                del self.connections[oldest[0]]
            if not full or oldest:
                self.connections[request] = _Slot(request, address)
        if full and not oldest:
            self.shutdown_request(request)
        else:
            super().process_request(request, client_address)

    def keep(self, slot: _Slot) -> None:
        """A paired key signed this request: it is no longer evicted."""
        with self.connections_lock:
            if slot.evicted:
                raise _Refused(503, "Too many connections, try again")
            slot.authenticated = True

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self.connections_lock:
                self.connections.pop(request, None)

    def finish_request(self, request, client_address):
        # Handshake here, in the connection's thread, so that it cannot block accept().
        request.settimeout(IO_TIMEOUT)
        with self.connections_lock:
            slot = self.connections.get(request)
            if slot is None:  # evicted already
                return
            slot.sock = tls = self.context.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
        with tls:
            deadline = _Deadline(tls)
            deadline.start(HEADER_DEADLINE)
            try:
                tls.do_handshake()
                _Handler(tls, client_address, self, deadline, slot)
            finally:
                deadline.cancel()

    def handle_error(self, request, client_address):
        print(f"Connection from {client_address[0]} failed: {sys.exception()!r}", file=sys.stderr)


def make_server(state: Path, port: int, install: Install, allow_public: bool = False) -> _Server:
    return _Server(Path(state), port, install, allow_public)


def serve(state: Path, port: int, install: Install, allow_public: bool = False) -> None:
    with make_server(state, port, install, allow_public) as server:
        server.serve_forever()
