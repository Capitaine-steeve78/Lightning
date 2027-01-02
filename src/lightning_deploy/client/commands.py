"""`ltng init`, `pair`, `deploy`, `keys`, `hook`."""

import argparse
import datetime
import getpass
import json
import re
import tempfile
from pathlib import Path

from ..protocol import DEFAULT_PORT, PROJECT_NAME, LtngError, printable, version_key
from . import gitsend
from .config import Config, load_config, set_version

TEMPLATE = """\
[project]
name = {name}
version = "0.1.0"
version_name = ""

[server]
host = {host}
port = {port}

[service]
exec = {exec}
protect = []

[health]
wait = 10
check = ""

[checks]
run = []

[build]
arch = "amd64"
"""


def _connection():
    # it loads TLS, HTTP and cryptography, which most commands do not need
    from . import connection

    return connection


def add_parsers(subparsers) -> None:
    init = subparsers.add_parser("init", help="create lightning.conf")
    init.set_defaults(func=_init)
    pair = subparsers.add_parser("pair", help="register your key on a receiver (asks for the pairing code)")
    pair.add_argument("host")
    pair.add_argument("--port", type=int, default=DEFAULT_PORT)
    pair.set_defaults(func=_pair)
    deploy = subparsers.add_parser("deploy", help="commit and send the project")
    deploy.add_argument("-m", "--message", help="commit message, used as release notes")
    deploy.add_argument("--confirm", action="store_true", help="do not ask for confirmation")
    deploy.add_argument("--dev", action="store_true", help="send to the dev environment")
    deploy.add_argument("--push", action="store_true", help="also git push once the server has accepted")
    deploy.set_defaults(func=_deploy)

    keys = subparsers.add_parser("keys", help="manage who may deploy (admin)").add_subparsers(
        required=True, metavar="action")
    listing = keys.add_parser("list", help="list paired keys")
    listing.set_defaults(func=_keys_list)
    invite = keys.add_parser("invite", help="print a pairing code for someone")
    invite.add_argument("role", help="dev, prod or admin")
    invite.set_defaults(func=_keys_invite)
    remove = keys.add_parser("remove", help="remove a key")
    remove.add_argument("id")
    remove.set_defaults(func=_keys_remove)

    hook = subparsers.add_parser("hook", help="manage the third-party program (admin)").add_subparsers(
        required=True, metavar="action")
    hook_set = hook.add_parser("set", help="authorize a program to be alerted at this URL")
    hook_set.add_argument("url")
    hook_set.set_defaults(func=_hook_set)
    hook_show = hook.add_parser("show", help="show the authorized URL")
    hook_show.set_defaults(func=_hook_show)
    hook_remove = hook.add_parser("remove", help="stop alerting it")
    hook_remove.set_defaults(func=_hook_remove)

    for parser in (init, deploy, listing, invite, remove, hook_set, hook_show, hook_remove):
        parser.add_argument("-C", dest="directory", metavar="DIR", type=Path, default=Path("."),
                            help="project directory")


def _ask(question: str) -> str:
    try:
        return input(question).strip()
    except EOFError:
        raise LtngError("No answer (not an interactive terminal): cancelled") from None


def _init(args: argparse.Namespace) -> int:
    path = args.directory / "lightning.conf"
    if path.exists():
        raise LtngError(f"{path} already exists")
    default = re.sub(r"[^a-z0-9]+", "-", args.directory.resolve().name.lower()).strip("-")[:41] or "app"
    name = _ask(f"Project name [{default}]: ") or default
    if not PROJECT_NAME.fullmatch(name):
        raise LtngError("Project name: lowercase letters, digits and '-' only")
    host = _ask("Server address: ")
    if not host:
        raise LtngError("The server address is required")
    usual = f"./{name}" if (args.directory / "go.mod").is_file() else "uv run --no-sync main.py"
    command = _ask(f"Start command [{usual}]: ") or usual
    # a JSON string is a valid TOML basic string
    values = {key: json.dumps(value) for key, value in (("name", name), ("host", host), ("exec", command))}
    path.write_text(TEMPLATE.format(port=DEFAULT_PORT, **values), encoding="utf-8")
    print(f"Created {path}")
    return 0


def _pair(args: argparse.Namespace) -> int:
    _connection().pair(args.host, args.port, _ask("Pairing code: "))
    print(f"Paired with {args.host}:{args.port}")
    return 0


def _config(args: argparse.Namespace) -> Config:
    return load_config(args.directory.resolve() / "lightning.conf")


def _keys_list(args: argparse.Namespace) -> int:
    for key in _connection().admin(_config(args), "keys-list")["keys"]:
        print(f"{key['id']}  {key['role']:5}  {key['user']}")
    return 0


def _keys_invite(args: argparse.Namespace) -> int:
    config = _config(args)
    code = _connection().admin(config, "keys-invite", role=args.role)["code"]
    print(f"Valid 15 minutes, one use. They run:\n  ltng pair {config.host} --port {config.port}\n"
          f"and paste this code when asked:\n  {code}")
    return 0


def _keys_remove(args: argparse.Namespace) -> int:
    reply = _connection().admin(_config(args), "keys-remove", id=args.id)
    print(f"Removed {args.id}")
    if reply.get("warning"):
        print(f"Warning: {reply['warning']}")
    return 0


def _hook_set(args: argparse.Namespace) -> int:
    secret = _connection().admin(_config(args), "hook-set", url=args.url)["secret"]
    if args.url.lower().startswith("http://") and not re.match(r"(?i)http://(127\.|localhost[:/]|\[::1\])", args.url + "/"):
        print("Warning: over http://, others on the network can read what is sent to it. Prefer https://")
    print(f"Authorized {args.url}\nSecret it uses to check X-Ltng-Signature (shown once): {secret}")
    return 0


def _hook_show(args: argparse.Namespace) -> int:
    print(_connection().admin(_config(args), "hook-show")["url"] or "No third-party program")
    return 0


def _hook_remove(args: argparse.Namespace) -> int:
    _connection().admin(_config(args), "hook-remove")
    print("Third-party program removed")
    return 0


def _choose_version(config: Config, current: str | None, path: Path, confirm: bool) -> Config:
    """Prod: keep the number of lightning.conf if newer, else ask for another one."""
    version = config.version
    while current and version_key(version) <= version_key(current):
        if confirm:
            raise LtngError(f"Version {version} is not newer than {current}: change it in lightning.conf")
        version = _ask(f"Version {version} is not newer than {current}. New version (empty cancels): ")
        if not version:
            raise LtngError("Deployment cancelled")
        version_key(version)
    if version != config.version:
        set_version(path, version)
        config = load_config(path)
    return config


def _deploy(args: argparse.Namespace) -> int:
    project = args.directory.resolve()
    path = project / "lightning.conf"
    config = load_config(path)
    current = _connection().admin(config, "status", project=config.name).get("current")
    env = "dev" if args.dev else "prod"
    added = gitsend.new_files(project, config.protect)
    if added:
        more = f"\n  ... and {len(added) - 20} more" if len(added) > 20 else ""
        print("New files that will be committed and sent:\n  " + "\n  ".join(map(printable, added[:20])) + more)
    message = (args.message or "").strip()
    if env == "prod":
        config = _choose_version(config, current, path, args.confirm)
        if not args.confirm:
            question = f"Deploy {config.name} {config.version} to PROD on {config.host}. Tested by hand? [y/N] "
            if _ask(question).lower() not in ("y", "yes"):
                raise LtngError("Deployment cancelled")
        message = message or _ask("Commit message: ")
        if not message:
            raise LtngError("A commit message is required")
    else:
        message = message or f"ltng dev {datetime.datetime.now():%Y-%m-%d %H:%M:%S}"

    if len(message) > 2000:  # it travels in a request header
        raise LtngError("The commit message is limited to 2000 characters")

    with tempfile.TemporaryDirectory() as temp:
        program = None

        def check() -> None:
            nonlocal program
            program = gitsend.build_go(project, config.name, config.arch, Path(temp))
            gitsend.run_checks(project, config.checks)

        commit_id = gitsend.commit(project, config, message, check)
        version = config.version if env == "prod" else f"{current or '0.0.0'}-dev+{commit_id[:7]}"
        archive = Path(temp) / "project.tar.gz"
        gitsend.build_archive(project, commit_id, config.protect, archive, program)
        print(f"Sending {config.name} {version}...")
        reply = _connection().deploy(config, {
            "env": env, "project": config.name, "version": version, "version_name": config.version_name,
            "message": message, "commit": commit_id, "user": getpass.getuser(),
            "protect": list(config.protect), "exec": config.exec, "wait": config.wait, "check": config.check,
        }, archive)
    print(reply.get("message", "Deployed"))
    # saved only once accepted, so a refused deploy cannot overwrite the ref of a released version
    if env == "prod":
        gitsend.save_ref(project, config.version, commit_id)
    if args.push:
        try:
            gitsend.push(project)
        except LtngError as exc:
            print(f"Deployed, but not pushed: {printable(str(exc))}")
    return 0
