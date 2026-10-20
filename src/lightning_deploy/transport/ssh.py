"""Paramiko-based SSH transport for M0."""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import BinaryIO, TextIO

import paramiko

from .base import CommandResult, Transport, TransportError


class SshTransport(Transport):
    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        key_path: Path,
        known_hosts: Path,
        timeout: float = 10,
    ) -> None:
        self.host, self.port, self.user = host, port, user
        self.key_path, self.known_hosts, self.timeout = key_path, known_hosts, timeout
        self._client: paramiko.SSHClient | None = None

    def connect(self) -> None:
        client = paramiko.SSHClient()
        client.load_system_host_keys(str(self.known_hosts))
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            client.connect(
                self.host,
                port=self.port,
                username=self.user,
                key_filename=str(self.key_path),
                timeout=self.timeout,
                look_for_keys=False,
                allow_agent=True,
            )
        except (OSError, paramiko.SSHException) as exc:
            client.close()
            raise TransportError(f"SSH connection failed: {exc}") from exc
        self._client = client

    def run(self, command: str, *, stdin: TextIO | None = None, timeout: float = 60) -> CommandResult:
        if self._client is None:
            raise TransportError("SSH transport is not connected")
        escaped = f"sh -c {shlex.quote(command)}"
        channel_in, channel_out, channel_err = self._client.exec_command(escaped, timeout=timeout)
        if stdin is not None:
            channel_in.write(stdin.read())
        channel_in.close()
        return CommandResult(
            channel_out.channel.recv_exit_status(),
            channel_out.read().decode("utf-8", errors="replace"),
            channel_err.read().decode("utf-8", errors="replace"),
        )

    def upload_stream(self, fileobj: BinaryIO, command: str, *, timeout: float = 60) -> CommandResult:
        if self._client is None:
            raise TransportError("SSH transport is not connected")
        channel_in, channel_out, channel_err = self._client.exec_command(
            f"sh -c {shlex.quote(command)}", timeout=timeout
        )
        while chunk := fileobj.read(1024 * 1024):
            channel_in.write(chunk)
        channel_in.close()
        return CommandResult(
            channel_out.channel.recv_exit_status(),
            channel_out.read().decode("utf-8", errors="replace"),
            channel_err.read().decode("utf-8", errors="replace"),
        )

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
