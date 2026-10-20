"""Deterministic healthcheck logic for M3."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from ..transport.base import CommandResult, Transport


@dataclass(frozen=True)
class HealthResult:
    healthy: bool
    reason: str | None = None


def _ok(result: CommandResult) -> bool:
    return result.returncode == 0


def check_health(
    transport: Transport,
    service_name: str,
    checks: tuple[str, ...],
    wait: int,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> HealthResult:
    if "service" in checks:
        baseline = transport.run(f"systemctl show -p NRestarts,ActiveState,SubState {service_name}")
        if not _ok(baseline):
            return HealthResult(False, "service status unavailable")
        for second in range(wait + 1):
            state = transport.run(f"systemctl is-active {service_name}")
            if not _ok(state) or state.stdout.strip() != "active":
                return HealthResult(False, f"service is not active: {state.stdout.strip()}")
            if second < wait:
                sleep(1)
    for check in checks:
        if check.startswith("cmd:"):
            result = transport.run(check[4:])
            if not _ok(result):
                return HealthResult(False, check)
        elif check.startswith("port:"):
            port = check[5:]
            result = transport.run(f"ss -ltn | grep -E ':{port}([[:space:]]|$)'")
            if not _ok(result):
                return HealthResult(False, check)
        elif check.startswith("http:"):
            result = transport.run(f"curl -fsS -o /dev/null -m 5 {check[5:]}")
            if not _ok(result):
                return HealthResult(False, check)
        elif check != "service":
            return HealthResult(False, f"unknown healthcheck: {check}")
    return HealthResult(True)
