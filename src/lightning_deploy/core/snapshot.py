"""Git snapshots which do not modify the user's branch or index."""

from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from fnmatch import fnmatch

from .versions import version_id


BUILTIN_EXCLUDES = (".git", ".lightning", ".env", ".env.*", "*.pem", "id_rsa*", "id_ed25519*")


@dataclass(frozen=True)
class SnapshotFile:
    path: str
    sha256: str
    size: int
    mode: str
    executable: bool


@dataclass(frozen=True)
class Snapshot:
    commit: str
    tree: str
    version_id: str
    files: tuple[SnapshotFile, ...]
    warnings: tuple[str, ...]


def _run(args: list[str], cwd: Path, env: dict[str, str] | None = None, stdin: bytes | None = None) -> str:
    result = subprocess.run(args, cwd=cwd, env=env, input=stdin, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip())
    return result.stdout.decode("utf-8", errors="replace")


def _ignored(path: str, patterns: tuple[str, ...]) -> bool:
    parts = PurePosixPath(path).parts
    return any(
        fnmatch(path, pattern) or any(fnmatch(part, pattern.rstrip("/")) for part in parts)
        for pattern in patterns
    )


def create_snapshot(
    project_dir: Path,
    *,
    project_name: str,
    version: str,
    send_patterns: tuple[str, ...] = (),
    protect_patterns: tuple[str, ...] = (),
    executable_patterns: tuple[str, ...] = (),
) -> Snapshot:
    candidates = _run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        project_dir,
    ).split("\0")
    patterns = BUILTIN_EXCLUDES + send_patterns + protect_patterns
    selected: list[tuple[str, Path, bool]] = []
    warnings: list[str] = []
    for relative in candidates:
        if not relative or _ignored(relative, patterns):
            continue
        path = project_dir / Path(relative)
        if path.is_symlink():
            warnings.append(f"symlink ignored: {relative}")
            continue
        if not path.is_file():
            continue
        data = path.read_bytes()
        executable = data.startswith(b"#!") or _ignored(relative, executable_patterns)
        selected.append((relative.replace("\\", "/"), path, executable))

    with tempfile.TemporaryDirectory(prefix="lightning-index-") as temp:
        index = Path(temp) / "index"
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = str(index)
        _run(["git", "read-tree", "--empty"], project_dir, env)
        paths = b"".join(path.encode("utf-8") + b"\0" for path, _, _ in selected)
        if paths:
            _run(
                ["git", "-c", "core.autocrlf=input", "-c", "core.safecrlf=false",
                 "update-index", "--add", "-z", "--stdin"],
                project_dir, env, paths,
            )
        for relative, _, executable in selected:
            if executable:
                _run(["git", "update-index", "--chmod=+x", "--", relative], project_dir, env)
        tree = _run(["git", "write-tree"], project_dir, env).strip()
        message = (
            f"lightning deploy: {version}\n\nproject: {project_name}\n"
            f"version: {version}\nversion_id: {version_id(version)}\n"
        ).encode()
        commit = _run(
            ["git", "-c", "user.name=Lightning", "-c", "user.email=lightning@localhost",
             "commit-tree", tree, "-m", message.decode()],
            project_dir, env,
        ).strip()

    files: list[SnapshotFile] = []
    for relative, path, executable in selected:
        data = path.read_bytes()
        files.append(SnapshotFile(
            relative, hashlib.sha256(data).hexdigest(), len(data),
            "0755" if executable else "0644", executable,
        ))
    return Snapshot(commit, tree, version_id(version), tuple(sorted(files, key=lambda item: item.path)), tuple(warnings))
