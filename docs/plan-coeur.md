# Lightning core (step 2): plan and shared contract

Spec: "Lightning (ltng) : conception", https://claude.ai/artifact/X8QP3piTMKwn81jXg9fWoB

## Scope
Pair a PC with a receiver, send a Python project, install it, health check, roll back on failure.
Not in this step: `--dev`, rights management beyond the first admin key, third-party program, Go,
the version-change prompt, manual rollback command.

## Rules
- Python >= 3.12, UV only (never pip). Only runtime dependency: cryptography. Standard library otherwise (argparse, tomllib, http.server, http.client, tarfile).
- Messages shown to users are English. Errors the user can act on are `protocol.LtngError`.
- Never endstone, never ServerBeacon. No SSH.
- `.env`, `.env.*`, `*.pem`, `id_rsa*`, `id_ed25519*`, `.git/` and `protect` entries are never sent.
- Tests: pytest, real behaviour, no network beyond 127.0.0.1, no real systemd (inject a runner). `uv run pytest -q`.

## lightning.conf
```toml
[project]
name = "my-app"            # protocol.PROJECT_NAME
version = "1.0.0"          # protocol.VERSION
version_name = ""          # optional release title
[server]
host = "192.168.1.10"
port = 7420
[service]
exec = "uv run --no-sync main.py"
protect = ["data/"]        # relative paths kept on the server across versions
[health]
wait = 10                  # seconds the service must stay up
check = ""                 # optional shell command run in the release directory
```

## Client (`client/`, owner: client agent)
- State in `Path.home()/".ltng"` (override with env `LTNG_HOME`): `key.pem`, `servers.json` {"host:port": fingerprint}.
- `client/config.py`: `load_config(path: Path) -> Config`.
- `client/connection.py`: pairing and signed requests over TLS with the pinned fingerprint, checked BEFORE any request byte is sent.
  `pair(host, port, code) -> None`, `deploy(config, meta: dict, archive: Path) -> dict`.
- Pairing code printed by the server is `<secret>-<fingerprint>` (secret: no "-").
- `client/gitsend.py`: checks (config valid, every sent .py compiles), `git add -A` (excluding secrets) + commit,
  hidden ref `refs/lightning/deploys/<version>`, build the tar.gz from that commit (paths relative to project dir; symlinks skipped).
- `client/commands.py`: `add_parsers(subparsers)` registering `init`, `pair`, `deploy [-m MSG] [--confirm] [-C DIR]`;
  each sets `func(args) -> int`. `deploy` asks for confirmation unless `--confirm`, asks the commit message unless `-m`.

## HTTP API (TLS)
- `POST /pair` body JSON `{"secret","public","user"}` -> 200 `{"ok":true}`; one use, 15 min expiry, at most 5 wrong tries.
- `POST /deploy` body = tar.gz. Headers H_KEY (=protocol.key_id), H_TIME (unix seconds), H_NONCE, H_META, H_BODY_SHA, H_SIGNATURE (protocol.sign).
  META = {"project","version","version_name","message","commit","user","protect":[...],"exec","wait","check"}.
- Response JSON: 200 `{"ok":true,"message":str}`; failure `{"ok":false,"error":str}` with 400/401/403/409/413/422
  (422 = installed then rolled back). The client prints the string.

## Receiver HTTP (`server/http.py`, `server/auth.py`, owner: server agent)
- State dir: env `LTNG_STATE`, else `/var/lib/ltng` if root, else `~/.local/share/ltng`. Files 0600: `tls.key`, `tls.crt`, `keys.json`, `pairing.json` (secret stored hashed).
- Refuse non-private client addresses (private, loopback, link-local, 100.64.0.0/10) unless `allow_public`.
- Verify key, clock, nonce (no replay) and signature BEFORE reading the body; then stream to a temp file with a size cap and check the hash.
- One deploy at a time (409). A slow or silent client must not block others.
- `serve(state: Path, port: int, install: Callable[[dict, Path], str], allow_public: bool = False)`;
  `make_server(...)` same args, returns the server object (port 0 allowed, for tests); `new_pairing_code(state: Path) -> str`.
- `install(meta, archive)` returns the success message or raises `server.release.RolledBack` (422) / `LtngError` (400).

## Releases (`server/release.py`, `server/setup.py`, owner: release agent)
- `install(state: Path, meta: dict, archive: Path, run: Runner = subprocess_run) -> str`; `RolledBack(LtngError)`.
  `meta` is untrusted in shape: validate every field.
- Layout: `state/apps/<project>/{releases/<version>/, shared/, current -> releases/<version>}`.
- Refuse a version not newer than the current one, and any version directory that already exists and was healthy.
- `tarfile` extraction with `filter="data"`. `protect` entries: relative, no "..", symlinked from `shared/`.
- `uv sync --frozen` if `uv.lock` is present. Service script `start.sh` holds `exec`; unit `ltng-<project>.service`.
- Root: system units in /etc/systemd/system. Otherwise `systemctl --user` units in ~/.config/systemd/user (an admin runs `loginctl enable-linger` once).
- Healthy = still active after `wait` seconds with NRestarts 0, then `check` exits 0. Otherwise point `current` back, restart, raise RolledBack. First version failing: stop service, remove `current`.
- Keep the 3 latest healthy releases.
- `server/setup.py`: `add_parsers(subparsers)` registering `server install|run|pair [--port] [--allow-public]`.
  `install` writes and enables the receiver's own unit (`ltng-receiver.service`) and prints the pairing code.
