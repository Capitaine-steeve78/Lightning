"""`ltng init`, `ltng pair`, `ltng deploy`."""

import argparse
import getpass
import json
import re
import tempfile
from pathlib import Path

from ..protocol import DEFAULT_PORT, PROJECT_NAME, LtngError
from . import connection, gitsend
from .config import load_config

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
"""


def add_parsers(subparsers) -> None:
    init = subparsers.add_parser("init", help="create lightning.conf")
    init.set_defaults(func=_init)
    pair = subparsers.add_parser("pair", help="register your key on a receiver")
    pair.add_argument("host")
    pair.add_argument("code", help="pairing code printed by the server")
    pair.add_argument("--port", type=int, default=DEFAULT_PORT)
    pair.set_defaults(func=_pair)
    deploy = subparsers.add_parser("deploy", help="commit and send the project")
    deploy.add_argument("-m", "--message", help="commit message, used as release notes")
    deploy.add_argument("--confirm", action="store_true", help="do not ask for confirmation")
    deploy.set_defaults(func=_deploy)
    for parser in (init, deploy):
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
    command = _ask("Start command [uv run --no-sync main.py]: ") or "uv run --no-sync main.py"
    # a JSON string is a valid TOML basic string
    values = {key: json.dumps(value) for key, value in (("name", name), ("host", host), ("exec", command))}
    path.write_text(TEMPLATE.format(port=DEFAULT_PORT, **values), encoding="utf-8")
    print(f"Created {path}")
    return 0


def _pair(args: argparse.Namespace) -> int:
    connection.pair(args.host, args.port, args.code)
    print(f"Paired with {args.host}:{args.port}")
    return 0


def _deploy(args: argparse.Namespace) -> int:
    project = args.directory.resolve()
    config = load_config(project / "lightning.conf")
    if not args.confirm:
        question = f"Deploy {config.name} {config.version} to {config.host}. Tested by hand? [y/N] "
        if _ask(question).lower() not in ("y", "yes"):
            raise LtngError("Deployment cancelled")
    message = (args.message or "").strip() or _ask("Commit message: ")
    if not message:
        raise LtngError("A commit message is required")
    commit_id = gitsend.commit(project, config, message)
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / "project.tar.gz"
        gitsend.build_archive(project, commit_id, config.protect, archive)
        print("Sending...")
        reply = connection.deploy(config, {
            "project": config.name, "version": config.version, "version_name": config.version_name,
            "message": message, "commit": commit_id, "user": getpass.getuser(),
            "protect": list(config.protect), "exec": config.exec, "wait": config.wait, "check": config.check,
        }, archive)
    # saved only once accepted, so a refused deploy cannot overwrite the ref of a released version
    gitsend.save_ref(project, config.version, commit_id)
    print(reply.get("message", "Deployed"))
    return 0
