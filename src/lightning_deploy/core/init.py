"""Project initialization and SSH bootstrap for M1."""

from __future__ import annotations

import getpass
import re
import shlex
import subprocess
import uuid
from pathlib import Path, PurePosixPath
from typing import Callable

import paramiko
from tomlkit import dumps, document, parse, table

from ..platform.base import Platform
from ..transport.base import TransportError
from ..runtimes import get_runtime


class InitError(RuntimeError):
    """A user-correctable initialization error."""


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return slug or "project"


def generate_key_pair(private_path: Path) -> None:
    private_path.parent.mkdir(parents=True, exist_ok=True)
    if private_path.exists():
        return
    result = subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-f", str(private_path), "-N", "", "-C", "lightning"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise InitError(f"Unable to generate SSH key: {result.stderr.strip()}")


def _host_key_name(host: str, port: int) -> str:
    return host if port == 22 else f"[{host}]:{port}"


def _fingerprint(key: paramiko.PKey) -> str:
    import base64
    import hashlib

    encoded = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
    return f"SHA256:{encoded}"


def _connect(
    host: str,
    port: int,
    user: str,
    key_path: Path,
    known_hosts: Path,
    password: str | None = None,
    reject_unknown: bool = True,
) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    if known_hosts.exists():
        client.load_host_keys(str(known_hosts))
    client.set_missing_host_key_policy(
        paramiko.RejectPolicy() if reject_unknown else paramiko.AutoAddPolicy()
    )
    try:
        client.connect(
            host,
            port=port,
            username=user,
            key_filename=str(key_path) if key_path.exists() else None,
            password=password,
            timeout=10,
            look_for_keys=False,
            allow_agent=True,
        )
    except (OSError, paramiko.SSHException) as exc:
        client.close()
        raise TransportError(str(exc)) from exc
    return client


def _known_key_matches(known_hosts: Path, host: str, port: int, key: paramiko.PKey) -> bool | None:
    if not known_hosts.exists():
        return None
    keys = paramiko.HostKeys()
    keys.load(str(known_hosts))
    entry = keys.lookup(_host_key_name(host, port))
    if entry is None:
        return None
    return any(existing == key for existing in entry.values())


def _save_host_key(known_hosts: Path, host: str, port: int, key: paramiko.PKey) -> None:
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    keys = paramiko.HostKeys()
    if known_hosts.exists():
        keys.load(str(known_hosts))
    keys.add(_host_key_name(host, port), key.get_name(), key)
    keys.save(str(known_hosts))


def bootstrap_ssh(
    host: str,
    port: int,
    user: str,
    key_path: Path,
    known_hosts: Path,
    confirm: Callable[[str], bool],
    password_reader: Callable[[], str] = lambda: getpass.getpass("SSH password (used once): "),
) -> None:
    """Authenticate by key, or bootstrap the key using one ephemeral password."""
    password: str | None = None
    try:
        client = _connect(host, port, user, key_path, known_hosts)
    except TransportError:
        try:
            client = _connect(host, port, user, key_path, known_hosts, reject_unknown=False)
        except TransportError:
            password = password_reader()
            client = _connect(
                host, port, user, key_path, known_hosts, password=password, reject_unknown=False
            )

    try:
        host_key = client.get_transport().get_remote_server_key()
        matches = _known_key_matches(known_hosts, host, port, host_key)
        if matches is False:
            raise InitError("Host key changed, refusing to connect")
        if matches is None:
            fingerprint = _fingerprint(host_key)
            if not confirm(f"The host key for {host} is {fingerprint}. Trust this host?"):
                raise InitError("Host key was not trusted")
            _save_host_key(known_hosts, host, port, host_key)

        if password is not None:
            public_key = Path(f"{key_path}.pub").read_text(encoding="utf-8").strip()
            command = (
                "umask 077; mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys; "
                f"grep -qxF {shlex.quote(public_key)} ~/.ssh/authorized_keys "
                f"|| printf '%s\\n' {shlex.quote(public_key)} >> ~/.ssh/authorized_keys; "
                "chmod 700 ~/.ssh; chmod 600 ~/.ssh/authorized_keys"
            )
            _, stdout, stderr = client.exec_command(f"sh -c {shlex.quote(command)}")
            if stdout.channel.recv_exit_status() != 0:
                raise InitError(f"Unable to install SSH public key: {stderr.read().decode().strip()}")
    finally:
        client.close()

    try:
        client = _connect(host, port, user, key_path, known_hosts)
    except TransportError as exc:
        raise InitError(f"Key authentication failed after installation: {exc}") from exc
    client.close()


def build_config(
    project_name: str,
    runtime: str,
    host: str,
    port: int,
    user: str,
    key: str,
    target_path: str,
) -> str:
    runtime_plugin = get_runtime(runtime)
    service_name = slugify(project_name)
    service_user = service_name if user == "root" else user
    config = document()
    config.add("schema", 1)
    project = table()
    project.update({"id": str(uuid.uuid4()), "name": project_name, "version": "0.1.0", "runtime": runtime})
    config.add("project", project)
    target = table()
    target.update({"host": host, "port": port, "user": user, "key": key, "path": target_path})
    config.add("target", target)
    ignore = table()
    ignore.update({
        "send": list(runtime_plugin.default_ignore_send),
        "protect": list(runtime_plugin.default_ignore_protect),
        "max_file_size": "50MB",
        "max_total_size": "500MB",
    })
    config.add("ignore", ignore)
    service = table()
    service.update({
        "name": service_name,
        "exec": runtime_plugin.default_exec,
        "user": service_user,
        "create_user": user == "root",
        "restart": "on-failure",
        "restart_sec": 2,
        "enable": True,
    })
    config.add("service", service)
    build = table()
    build.update({"before_restart": list(runtime_plugin.default_build), "timeout": "15m"})
    config.add("build", build)
    healthcheck = table()
    healthcheck.update({
        "wait": 10,
        "checks": list(runtime_plugin.default_healthcheck),
        "rollback_on_failure": True,
    })
    config.add("healthcheck", healthcheck)
    deploy = table()
    deploy.update({"keep": 10, "keep_archives": 3, "stop_before_swap": False, "executable": []})
    config.add("deploy", deploy)
    return dumps(config)


def initialize_project(
    directory: Path,
    *,
    name: str,
    runtime: str,
    host: str,
    port: int,
    user: str,
    key: str,
    target_path: str,
    force: bool = False,
    regenerate_id: bool = False,
    no_connect: bool = False,
    confirm: Callable[[str], bool] = lambda _: True,
) -> Path:
    config_path = directory / "lightning.conf"
    if config_path.exists() and regenerate_id:
        config = parse(config_path.read_text(encoding="utf-8-sig"))
        project = config.get("project")
        if not isinstance(project, dict):
            raise InitError("lightning.conf has no [project] table")
        project["id"] = str(uuid.uuid4())
        config_path.write_text(dumps(config), encoding="utf-8", newline="\n")
        return config_path
    if config_path.exists() and not force:
        raise InitError("lightning.conf already exists (use --force to replace it)")
    key_path = Path(key).expanduser()
    generate_key_pair(key_path)
    if not no_connect:
        bootstrap_ssh(host, port, user, key_path, Path.home() / ".ssh" / "known_hosts", confirm)
    config_path.write_text(
        build_config(name, runtime, host, port, user, key, target_path),
        encoding="utf-8",
        newline="\n",
    )
    if not (directory / ".git").exists():
        result = subprocess.run(["git", "init", str(directory)], capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise InitError(f"git init failed: {result.stderr.strip()}")
    return config_path
