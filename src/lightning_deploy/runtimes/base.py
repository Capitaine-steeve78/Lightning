"""Stable contract implemented by Lightning runtime plugins."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from ..transport.base import Transport


class Runtime(ABC):
    """Language/runtime integration used by the deployment pipeline."""

    name: str
    version: str = "builtin"

    @property
    @abstractmethod
    def default_ignore_send(self) -> tuple[str, ...]:
        ...

    @property
    @abstractmethod
    def default_ignore_protect(self) -> tuple[str, ...]:
        ...

    @property
    @abstractmethod
    def default_exec(self) -> str:
        ...

    @property
    @abstractmethod
    def default_build(self) -> tuple[str, ...]:
        ...

    @property
    @abstractmethod
    def default_healthcheck(self) -> tuple[str, ...]:
        ...

    @abstractmethod
    def build_env(self, target_path: str) -> dict[str, str]:
        ...

    @abstractmethod
    def preflight(self, transport: Transport) -> None:
        ...

    @abstractmethod
    def detect(self, project_dir: Path) -> bool:
        ...

    def metadata(self) -> dict[str, Any]:
        return {"name": self.name, "version": self.version, "origin": "plugin"}
