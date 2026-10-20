"""Transport interface."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import BinaryIO, TextIO


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


class TransportError(RuntimeError):
    """Raised when a target cannot be reached or authenticated."""


class Transport(ABC):
    """Access to a Linux target."""

    @abstractmethod
    def connect(self) -> None:
        """Connect and verify the host key."""

    @abstractmethod
    def run(self, command: str, *, stdin: TextIO | None = None, timeout: float = 60) -> CommandResult:
        """Run a shell command remotely."""

    @abstractmethod
    def upload_stream(self, fileobj: BinaryIO, command: str, *, timeout: float = 60) -> CommandResult:
        """Pipe a binary stream to a remote command."""

    @abstractmethod
    def close(self) -> None:
        """Close the connection."""
