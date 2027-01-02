"""`ltng` / `lightning` entry point."""

import argparse
import sys

from . import update
from .client import commands
from .protocol import LtngError, printable
from .server import setup


class _Version(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        from importlib.metadata import version

        print(f"ltng {version('lightning-deploy')}")
        parser.exit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ltng", description="Deploy a project to a Lightning receiver.")
    parser.add_argument("-V", "--version", action=_Version, nargs=0, help="show the version and exit")
    subparsers = parser.add_subparsers(metavar="command")
    commands.add_parsers(subparsers)
    setup.add_parsers(subparsers)
    update.add_parsers(subparsers)
    help_command = subparsers.add_parser("help", help="show help, also for one command")
    help_command.add_argument("topic", nargs="*", help="for example: deploy, or keys invite")
    help_command.set_defaults(func=lambda args: parser.parse_args([*args.topic, "--help"]))
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except LtngError as exc:
        print(f"Error: {printable(str(exc))}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
