"""In-memory transport for tests and local development."""

from .base import CommandResult, Transport


class FakeTransport(Transport):
    def __init__(self, responses: dict[str, CommandResult] | None = None) -> None:
        self.responses = responses or {}
        self.commands: list[str] = []
        self.uploads: list[tuple[bytes, str]] = []
        self.connected = False

    def connect(self) -> None:
        self.connected = True

    def run(self, command: str, *, stdin=None, timeout: float = 60) -> CommandResult:
        if not self.connected:
            raise RuntimeError("fake transport is not connected")
        self.commands.append(command)
        if command.startswith("systemctl show "):
            return CommandResult(0, "NRestarts=0\nActiveState=active\nSubState=running\n", "")
        if command.startswith("systemctl is-active "):
            return CommandResult(0, "active\n", "")
        return self.responses.get(command, CommandResult(0, "", ""))

    def upload_stream(self, fileobj, command: str, *, timeout: float = 60) -> CommandResult:
        if not self.connected:
            raise RuntimeError("fake transport is not connected")
        self.uploads.append((fileobj.read(), command))
        self.commands.append(command)
        return self.responses.get(command, CommandResult(0, "", ""))

    def close(self) -> None:
        self.connected = False
