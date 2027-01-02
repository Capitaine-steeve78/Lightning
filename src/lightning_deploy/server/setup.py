"""`ltng server install|run|pair`."""

import argparse
import functools
import os
import shutil
import sys
from pathlib import Path

from ..protocol import DEFAULT_PORT, LtngError
from . import release

UNIT = "ltng-receiver.service"


def state_dir() -> Path:
    if sys.platform == "win32":
        raise LtngError("The receiver only runs on Linux")
    if os.environ.get("LTNG_STATE"):
        state = Path(os.environ["LTNG_STATE"]).resolve()
    else:
        state = Path("/var/lib/ltng") if os.geteuid() == 0 else Path.home() / ".local/share/ltng"
    _check_state(state)
    return state


def _check_state(state: Path) -> None:
    """The state decides what the receiver runs, and holds the projects' data: nobody else may enter it."""
    nearest = next(path for path in (state, *state.parents) if path.exists())
    if os.geteuid() == 0 and not _root_only(str(nearest)):
        raise LtngError(f"Other users can change {nearest} or a folder above it: a root receiver needs a state folder "
                        "(LTNG_STATE) where only root can write")
    if nearest == state:
        info = state.stat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise LtngError(f"Other users can read or change {state}: it must belong to the receiver's user, closed to "
                            f"the others. If nothing else uses that folder: chmod 700 {state}")


def pairing_code(state: Path, role: str = "admin") -> str:
    from .http import new_pairing_code

    return new_pairing_code(state, role)


def run_server(args: argparse.Namespace) -> int:
    from .http import serve
    from .receive import receive

    state = state_dir()
    release.recover(state)
    serve(state, args.port, functools.partial(receive, state), args.allow_public)
    return 0


def pair(args: argparse.Namespace) -> int:
    print(f"Pairing code (valid 15 minutes, one use): {pairing_code(state_dir(), args.role)}")
    return 0


def _root_only(path: str) -> bool:
    """True if only root (or the "staff" group, which Debian lets write /usr/local) can change `path`."""
    given = Path(path)
    if not given.is_absolute():
        return False
    try:
        for part in {given, *given.parents, given.resolve(), *given.resolve().parents}:
            info = part.stat()
            if info.st_uid != 0 or info.st_mode & 0o002 or info.st_mode & 0o020 and info.st_gid not in (0, 50):
                return False
    except OSError:
        return False
    return True


def install(args: argparse.Namespace) -> int:
    search = os.environ.get("PATH", os.defpath)
    if os.geteuid() == 0:
        # a root receiver running code another user can edit would give that user root
        if os.stat(__file__).st_uid != 0 or not _root_only(sys.executable):
            raise LtngError("This installation belongs to another user: install ltng as root itself, then retry")
        kept = [entry for entry in search.split(os.pathsep) if _root_only(entry)]
        for entry in sorted(set(search.split(os.pathsep)) - set(kept)):
            print(f"Left out of the receiver's PATH, other users could change it: {entry!r}")
        search = os.pathsep.join(kept)
    if not shutil.which("uv", path=search):
        raise LtngError("uv is not in PATH: the services could not be built")
    state = state_dir()
    command = [sys.executable, "-m", "lightning_deploy.cli", "server", "run", "--port", str(args.port)]
    if args.allow_public:
        command.append("--allow-public")
    environment = [f"LTNG_STATE={state}", f"PATH={search}"]
    service = "".join(f"Environment={release.quoted(value)}\n" for value in environment)
    service += "ExecStart=" + " ".join(release.quoted(part, command=True) for part in command) + "\n"
    # before the service starts, so that only one process creates the certificate
    code = pairing_code(state)
    release.write_unit(UNIT, service, release.subprocess_run)
    release.command(release.subprocess_run, release.systemctl() + ["restart", UNIT])
    print(f"Receiver started on port {args.port}.")
    if os.geteuid() != 0:
        print("To keep it running after logout, an administrator must run once: loginctl enable-linger <user>")
    print(f"Pairing code (valid 15 minutes, one use): {code}")
    print("On the PC, run `ltng pair <this server's address>` and paste it when asked.")
    return 0


def add_parsers(subparsers) -> None:
    server = subparsers.add_parser("server", help="manage the receiver on this machine")
    actions = server.add_subparsers(required=True, metavar="action")
    for name, func, text in (("install", install, "install and start the receiver service"),
                             ("run", run_server, "run the receiver in the foreground"),
                             ("pair", pair, "print a new pairing code")):
        parser = actions.add_parser(name, help=text)
        parser.add_argument("--port", type=int, default=DEFAULT_PORT)
        parser.add_argument("--allow-public", action="store_true", help="accept clients from public addresses")
        if name == "pair":
            parser.add_argument("--role", default="admin", help="dev, prod or admin (default)")
        parser.set_defaults(func=func)
