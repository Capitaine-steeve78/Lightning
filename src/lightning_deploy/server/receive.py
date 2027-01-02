"""What happens to a received version: check it, ask the third party, install it."""

import datetime
import hashlib
import shutil
import socket
from pathlib import Path

from ..protocol import LtngError, write_atomic
from . import auth, hook, release

KEEP_HANDLED = 3


def receive(state: Path, meta: dict, archive: Path, run: release.Runner = release.subprocess_run) -> str:
    release.reserve(state, meta)  # the third party is never alerted about a version that would be refused
    project, version = meta["project"], meta["version"]
    folder = state.resolve() / "handled" / project
    kept = folder / f"{version}.tar.gz"
    with archive.open("rb") as file:
        sha = hashlib.file_digest(file, "sha256").hexdigest()
    decision, reason = hook.ask(state, {
        "project": project, "server": socket.gethostname(), "env": meta["env"], "version": version,
        "version_name": meta["version_name"], "user": meta["user"], "commit": meta["commit"],
        "notes": meta["message"], "exec": meta["exec"], "check": meta["check"], "protect": meta["protect"],
        "date": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        # where the files will be if it answers "handled"
        "archive": str(kept), "sha256": sha,
    })
    # the answer can take a while: the key may have been removed meanwhile
    if not auth.may(auth.find_key(state, meta["key"]), f"deploy-{meta['env']}"):
        raise LtngError("Your key was removed while the third-party program was answering: nothing was installed")
    because = f" ({reason})" if reason else ""
    if decision == "allow":
        return release.install(state, meta, archive, run)
    if decision == "refuse":
        raise LtngError(f"Refused by the third-party program{because}: nothing was installed")
    if decision is None:
        raise LtngError("The third-party program did not answer: nothing was installed")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copyfile(archive, kept)
    same_env = [p for p in folder.glob("*.tar.gz") if ("-dev+" in p.name) == (meta["env"] == "dev")]
    for old in sorted(same_env, key=lambda p: p.stat().st_mtime_ns)[:-KEEP_HANDLED]:
        old.unlink()
    if meta["env"] == "prod":
        app = state.resolve() / "apps" / project
        write_atomic(app / "handled", version.encode())
    return f"The third-party program takes care of {project} {version}{because}: ltng installed nothing"
