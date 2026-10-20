"""Windows development-machine implementation."""

import os
from pathlib import Path

from platformdirs import user_data_dir

from .base import Platform


class WindowsPlatform(Platform):
    """Platform implementation for Windows 10/11."""

    @property
    def name(self) -> str:
        return "Windows"

    @property
    def config_dir(self) -> Path:
        return Path(os.environ.get("LIGHTNING_HOME", user_data_dir("Lightning", appauthor=False)))

    @property
    def known_hosts_path(self) -> Path:
        return Path.home() / ".ssh" / "known_hosts"

    def resolve_user_path(self, value: str) -> Path:
        return Path(value).expanduser()

    def is_supported(self) -> bool:
        return True
