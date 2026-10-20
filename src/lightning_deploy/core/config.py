"""Strict loading and validation of lightning.conf."""

from __future__ import annotations

import difflib
import re
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import tomllib

from ..runtimes import get_runtime


class ConfigError(ValueError):
    """A user-correctable configuration error."""


@dataclass(frozen=True)
class ProjectConfig:
    id: str
    name: str
    version: str
    runtime: str


@dataclass(frozen=True)
class TargetConfig:
    host: str
    port: int
    user: str
    key: str
    path: str


@dataclass(frozen=True)
class ServiceConfig:
    name: str
    exec: str
    user: str
    create_user: bool
    group: str
    restart: str
    restart_sec: int
    working_dir: str | None
    env_file: str | None
    environment: dict[str, str]
    enable: bool
    unit_file: str | None


@dataclass(frozen=True)
class LightningConfig:
    path: Path
    schema: int
    project: ProjectConfig
    target: TargetConfig
    service: ServiceConfig
    ignore_send: tuple[str, ...]
    ignore_protect: tuple[str, ...]
    build_commands: tuple[str, ...]
    executable: tuple[str, ...]
    health_wait: int
    health_checks: tuple[str, ...]
    rollback_on_failure: bool
    deploy_keep: int
    deploy_keep_archives: int
    stop_before_swap: bool


TOP_LEVEL = {"schema", "project", "target", "ignore", "service", "build", "healthcheck", "deploy"}
SECTION_KEYS: dict[str, set[str]] = {
    "project": {"id", "name", "version", "runtime"},
    "target": {"host", "port", "user", "key", "path"},
    "ignore": {"send", "protect", "max_file_size", "max_total_size"},
    "service": {
        "name", "exec", "user", "group", "create_user", "restart", "restart_sec",
        "working_dir", "env_file", "environment", "enable", "unit_file",
    },
    "build": {"before_restart", "timeout"},
    "healthcheck": {"wait", "checks", "rollback_on_failure"},
    "deploy": {"keep", "keep_archives", "stop_before_swap", "executable"},
}


def _unknown_keys(section: str, values: dict[str, Any], allowed: set[str]) -> None:
    for key in values:
        if key not in allowed:
            suggestion = difflib.get_close_matches(key, allowed, n=1, cutoff=0.6)
            suffix = f", did you mean '{suggestion[0]}'?" if suggestion else ""
            raise ConfigError(f"unknown key '{key}'{suffix}")


def _string(value: Any, key: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"'{key}' must be a string")
    return value


def _required(table: dict[str, Any], key: str) -> Any:
    if key not in table:
        raise ConfigError(f"missing required key '{key}'")
    return table[key]


def _validate_path(value: str) -> str:
    path = PurePosixPath(value)
    if not value.startswith("/") or ".." in path.parts or "//" in value:
        raise ConfigError("'target.path' must be an absolute POSIX path without '..' or '//'")
    if value in {"/etc", "/usr", "/bin", "/sbin", "/lib", "/boot", "/dev", "/proc", "/sys", "/root", "/home", "/var", "/opt", "/srv", "/tmp", "/run"}:
        raise ConfigError(f"unsafe target.path '{value}'")
    if len(path.parts) < 3:
        raise ConfigError("'target.path' must contain at least two components")
    return value


def _validate_version(value: str) -> str:
    normalized = unicodedata.normalize("NFC", value.strip())
    if not normalized or len(normalized) > 128 or any(ord(char) < 32 for char in normalized):
        raise ConfigError("'project.version' must be 1-128 characters without control characters")
    return normalized


def load_config(path: Path) -> LightningConfig:
    try:
        data = path.read_bytes()
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        raw = tomllib.loads(data.decode("utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"configuration file not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc

    _unknown_keys("root", raw, TOP_LEVEL)
    schema = raw.get("schema")
    if schema != 1:
        raise ConfigError("unsupported schema version")

    for section, allowed in SECTION_KEYS.items():
        values = raw.get(section, {})
        if not isinstance(values, dict):
            raise ConfigError(f"'{section}' must be a table")
        _unknown_keys(section, values, allowed)

    project_raw = raw.get("project", {})
    target_raw = raw.get("target", {})
    service_raw = raw.get("service", {})
    ignore_raw = raw.get("ignore", {})
    build_raw = raw.get("build", {})
    deploy_raw = raw.get("deploy", {})
    health_raw = raw.get("healthcheck", {})
    project_id = _string(_required(project_raw, "id"), "project.id")
    try:
        parsed_id = uuid.UUID(project_id)
    except ValueError as exc:
        raise ConfigError("'project.id' must be a UUID") from exc
    if parsed_id.version != 4:
        raise ConfigError("'project.id' must be a UUID v4")
    project_name = _string(_required(project_raw, "name"), "project.name").strip()
    if not 1 <= len(project_name) <= 64 or any(ord(char) < 32 for char in project_name):
        raise ConfigError("'project.name' must be 1-64 characters without control characters")
    project_version = _validate_version(_string(_required(project_raw, "version"), "project.version"))
    runtime = _string(_required(project_raw, "runtime"), "project.runtime")
    try:
        get_runtime(runtime)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc

    host = _string(_required(target_raw, "host"), "target.host")
    port = target_raw.get("port", 22)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ConfigError("'target.port' must be an integer between 1 and 65535")
    user = _string(_required(target_raw, "user"), "target.user")
    key = _string(target_raw.get("key", "~/.ssh/lightning_ed25519"), "target.key")
    target_path = _validate_path(_string(_required(target_raw, "path"), "target.path"))

    service_name = _string(_required(service_raw, "name"), "service.name")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", service_name):
        raise ConfigError("'service.name' contains invalid characters")
    service_exec = _string(_required(service_raw, "exec"), "service.exec")
    service_user = _string(service_raw.get("user", user), "service.user")
    service_group = _string(service_raw.get("group", service_user), "service.group")
    create_user = service_raw.get("create_user", False)
    if not isinstance(create_user, bool):
        raise ConfigError("'service.create_user' must be a boolean")
    restart = service_raw.get("restart", "on-failure")
    if restart not in {"no", "on-failure", "always"}:
        raise ConfigError("'service.restart' must be one of: no, on-failure, always")
    restart_sec = service_raw.get("restart_sec", 2)
    if not isinstance(restart_sec, int) or isinstance(restart_sec, bool) or restart_sec < 0:
        raise ConfigError("'service.restart_sec' must be a non-negative integer")
    working_dir = service_raw.get("working_dir")
    if working_dir is not None:
        working_dir = _string(working_dir, "service.working_dir")
    env_file = service_raw.get("env_file")
    if env_file is not None:
        env_file = _string(env_file, "service.env_file")
    environment = service_raw.get("environment", {})
    if not isinstance(environment, dict) or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in environment.items()
    ):
        raise ConfigError("'service.environment' must be a table of strings")
    enable = service_raw.get("enable", True)
    if not isinstance(enable, bool):
        raise ConfigError("'service.enable' must be a boolean")
    unit_file = service_raw.get("unit_file")
    if unit_file is not None:
        unit_file = _string(unit_file, "service.unit_file")
    send = ignore_raw.get("send", [])
    protect = ignore_raw.get("protect", [])
    build_commands = build_raw.get("before_restart", ["uv sync --frozen"])
    executable = deploy_raw.get("executable", [])
    health_wait = health_raw.get("wait", 10)
    health_checks = health_raw.get("checks", ["service"])
    rollback_on_failure = health_raw.get("rollback_on_failure", True)
    deploy_keep = deploy_raw.get("keep", 10)
    deploy_keep_archives = deploy_raw.get("keep_archives", 3)
    stop_before_swap = deploy_raw.get("stop_before_swap", False)
    if not all(
        isinstance(values, list)
        and all(isinstance(item, str) for item in values)
        for values in (send, protect, build_commands, executable)
    ):
        raise ConfigError("ignore, build and deploy lists must contain strings")
    if not isinstance(health_wait, int) or health_wait < 0:
        raise ConfigError("'healthcheck.wait' must be a non-negative integer")
    if not isinstance(health_checks, list) or not all(isinstance(item, str) for item in health_checks):
        raise ConfigError("'healthcheck.checks' must be a list of strings")
    if not isinstance(rollback_on_failure, bool):
        raise ConfigError("'healthcheck.rollback_on_failure' must be a boolean")
    if not all(
        isinstance(value, int) and not isinstance(value, bool) and value >= 0
        for value in (deploy_keep, deploy_keep_archives)
    ):
        raise ConfigError("'deploy.keep' and 'deploy.keep_archives' must be non-negative integers")
    if not isinstance(stop_before_swap, bool):
        raise ConfigError("'deploy.stop_before_swap' must be a boolean")

    return LightningConfig(
        path=path,
        schema=schema,
        project=ProjectConfig(project_id, project_name, project_version, runtime),
        target=TargetConfig(host, port, user, key, target_path),
        service=ServiceConfig(
            service_name, service_exec, service_user, create_user, service_group,
            restart, restart_sec, working_dir, env_file, dict(environment), enable, unit_file,
        ),
        ignore_send=tuple(send),
        ignore_protect=tuple(protect),
        build_commands=tuple(build_commands),
        executable=tuple(executable),
        health_wait=health_wait,
        health_checks=tuple(health_checks),
        rollback_on_failure=rollback_on_failure,
        deploy_keep=deploy_keep,
        deploy_keep_archives=deploy_keep_archives,
        stop_before_swap=stop_before_swap,
    )
