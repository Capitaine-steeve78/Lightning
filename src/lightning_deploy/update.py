"""`ltng update`: run the latest install script again."""

import argparse
import os
import subprocess
import sys
import tempfile
import urllib.request

from .protocol import LtngError

SCRIPT = "https://raw.githubusercontent.com/Capitaine-steeve78/Lightning/main/install."


def update(args: argparse.Namespace) -> int:
    if sys.platform == "win32":
        # Windows cannot replace a running program: a second window installs once this one has ended.
        command = (f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; Start-Sleep 2; "
                   f"irm {SCRIPT}ps1 | iex")
        subprocess.Popen(["powershell", "-NoExit", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                         creationflags=subprocess.CREATE_NEW_CONSOLE, cwd=tempfile.gettempdir())
        print("The update continues in a new window.")
        return 0
    # the script installs for whoever runs it: as another user it would create a second copy
    if os.stat(__file__).st_uid != os.geteuid():
        raise LtngError("This installation belongs to another user: run `ltng update` as them "
                        "(for a root installation: sudo ltng update)")
    try:
        with urllib.request.urlopen(SCRIPT + "sh", timeout=30) as response:
            script = response.read()
    except OSError as exc:
        raise LtngError(f"Cannot download the install script: {exc}") from None
    # from a neutral directory: in a clone, the script would install that clone instead
    if subprocess.run(["sh"], input=script, cwd=tempfile.gettempdir()).returncode:
        raise LtngError("The update failed, see the messages above")
    return 0


def add_parsers(subparsers) -> None:
    subparsers.add_parser("update", help="update Lightning to the latest version").set_defaults(func=update)
