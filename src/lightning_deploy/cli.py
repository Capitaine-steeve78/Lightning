"""`ltng` / `lightning` entry point."""

import argparse
import sys

from . import update
from .client import commands
from .protocol import LtngError
from .server import setup


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ltng", description="Deploy a project to a Lightning receiver.")
    subparsers = parser.add_subparsers(required=True, metavar="command")
    commands.add_parsers(subparsers)
    setup.add_parsers(subparsers)
    update.add_parsers(subparsers)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except LtngError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
