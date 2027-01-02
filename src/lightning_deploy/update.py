"""`ltng update` and `ltng uninstall`: manage what the install scripts put on the machine."""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .protocol import LtngError
from .server import release
from .server.setup import UNIT

SCRIPT = "https://raw.githubusercontent.com/Capitaine-steeve78/Lightning/main/install."


def _after_exit(command: str) -> None:
    """Windows cannot touch a running program: a second window does the work once this one has ended."""
    command = f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; Start-Sleep 2; {command}"
    # full path: Windows would look for a bare "powershell" in the current directory first
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                              "powershell.exe")
    subprocess.Popen([powershell, "-NoExit", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                     creationflags=subprocess.CREATE_NEW_CONSOLE, cwd=tempfile.gettempdir())


def _check_owner(action: str) -> None:
    # as another user, update would create a second copy and uninstall would fail halfway
    if sys.platform != "win32" and os.stat(__file__).st_uid != os.geteuid():
        raise LtngError(f"This installation belongs to another user: run `ltng {action}` as them "
                        f"(for a root installation: sudo ltng {action})")


def update(args: argparse.Namespace) -> int:
    _check_owner("update")
    if sys.platform == "win32":
        _after_exit(f"irm {SCRIPT}ps1 | iex")
        print("The update continues in a new window.")
        return 0
    import urllib.request

    try:
        with urllib.request.urlopen(SCRIPT + "sh", timeout=30) as response:
            script = response.read()
    except OSError as exc:
        raise LtngError(f"Cannot download the install script: {exc}") from None
    # from a new private directory: nobody else can put files where the script runs
    with tempfile.TemporaryDirectory() as folder:
        if subprocess.run(["sh"], input=script, cwd=folder).returncode:
            raise LtngError("The update failed, see the messages above")
    return 0


def _remove_receiver(app: Path) -> None:
    root = os.geteuid() == 0
    unit = (Path("/etc/systemd/system") if root else Path.home() / ".config/systemd/user") / UNIT
    # a receiver run by another installation is not ours to remove
    if not unit.is_file() or f"{app}/" not in unit.read_text():
        return
    release.command(release.subprocess_run, release.systemctl() + ["disable", "--now", UNIT])
    unit.unlink()
    release.command(release.subprocess_run, release.systemctl() + ["daemon-reload"])
    print("Receiver stopped and removed.")


def uninstall(args: argparse.Namespace) -> int:
    tool = Path(sys.prefix)  # <program folder>/tools/lightning-deploy
    app = tool.parent.parent
    if tool.parent.name != "tools" or app.name.lower() != "lightning":
        raise LtngError("ltng was not installed by the install script: use `uv tool uninstall lightning-deploy`")
    _check_owner("uninstall")
    if not args.confirm:
        try:
            answer = input(f"Uninstall ltng from {app}? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            raise LtngError("Cancelled")
    if sys.platform == "win32":
        # UV may have been installed next to ltng.exe: it stays, your projects may use it
        paths = [app / "tools", app / "bin" / "ltng.exe", app / "bin" / "lightning.exe"]
        quoted = ", ".join("'" + str(p).replace("'", "''") + "'" for p in paths)
        _after_exit(f"Remove-Item -Recurse -Force -LiteralPath {quoted}; Write-Host 'ltng is uninstalled.'")
        print("The removal continues in a new window.")
    else:
        _remove_receiver(app)
        bin_dir = Path("/usr/local/bin") if os.geteuid() == 0 else Path.home() / ".local/bin"
        for name in ("ltng", "lightning"):
            command = bin_dir / name
            if command.is_symlink() and command.resolve().is_relative_to(app.resolve()):
                command.unlink()
        shutil.rmtree(app)
        print("ltng is uninstalled.")
    print("Kept: deployed services (still running), the receiver's data and keys, and ~/.ltng.")
    return 0


def add_parsers(subparsers) -> None:
    subparsers.add_parser("update", help="update Lightning to the latest version").set_defaults(func=update)
    remove = subparsers.add_parser("uninstall", help="remove Lightning from this machine")
    remove.add_argument("--confirm", action="store_true", help="do not ask for confirmation")
    remove.set_defaults(func=uninstall)
