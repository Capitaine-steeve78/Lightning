"""Runtime discovery through Python entry points."""

from __future__ import annotations

import importlib.metadata
from dataclasses import dataclass
from typing import Any

from .base import Runtime
from .python import PythonRuntime


@dataclass(frozen=True)
class RuntimeLoadWarning:
    name: str
    error: str


_last_warnings: tuple[RuntimeLoadWarning, ...] = ()


def load_runtime_plugins() -> dict[str, Runtime]:
    global _last_warnings
    runtimes: dict[str, Runtime] = {"python": PythonRuntime()}
    warnings: list[RuntimeLoadWarning] = []
    entries = importlib.metadata.entry_points()
    selected = entries.select(group="lightning.runtimes") if hasattr(entries, "select") else entries.get("lightning.runtimes", [])
    for entry in selected:
        try:
            factory: Any = entry.load()
            runtime = factory() if isinstance(factory, type) else factory()
            if not isinstance(runtime, Runtime):
                raise TypeError("entry point did not return a Runtime")
            if runtime.name in runtimes:
                raise ValueError(f"runtime '{runtime.name}' is already registered")
            runtimes[runtime.name] = runtime
        except Exception as exc:
            warnings.append(RuntimeLoadWarning(entry.name, str(exc)))
    _last_warnings = tuple(warnings)
    return runtimes


def available_runtimes() -> tuple[Runtime, ...]:
    return tuple(load_runtime_plugins().values())


def get_runtime(name: str) -> Runtime:
    runtime = load_runtime_plugins().get(name)
    if runtime is None:
        available = ", ".join(sorted(load_runtime_plugins()))
        raise ValueError(f"unknown runtime '{name}' (available: {available})")
    return runtime


def runtime_warnings() -> tuple[RuntimeLoadWarning, ...]:
    return _last_warnings
