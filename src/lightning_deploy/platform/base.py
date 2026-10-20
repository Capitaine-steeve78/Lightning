"""Platform abstraction for development-machine operations."""

from abc import ABC, abstractmethod
from pathlib import Path


class UnsupportedPlatformError(RuntimeError):
    """Raised when Lightning is run on an unsupported development platform."""


class Platform(ABC):
    """Operations that vary between development operating systems."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Return the user-facing platform name."""

    @property
    @abstractmethod
    def config_dir(self) -> Path:
        """Return the Lightning configuration/data directory."""

    @property
    @abstractmethod
    def known_hosts_path(self) -> Path:
        """Return the OpenSSH known_hosts path."""

    @abstractmethod
    def resolve_user_path(self, value: str) -> Path:
        """Resolve a user-facing path such as ``~/.ssh/key``."""

    @abstractmethod
    def is_supported(self) -> bool:
        """Return whether this platform is supported by v1."""
