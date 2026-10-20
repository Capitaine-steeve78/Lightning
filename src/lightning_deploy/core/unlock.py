"""Remote lock inspection and removal."""

from __future__ import annotations

import shlex

from ..transport.base import Transport


def unlock(transport: Transport, root: str) -> str:
    path = root + "/.lightning/lock"
    result = transport.run(f"cat {shlex.quote(path)}")
    if result.returncode != 0:
        raise RuntimeError("No Lightning lock found.")
    transport.run(f"rm -f {shlex.quote(path)}")
    return result.stdout
