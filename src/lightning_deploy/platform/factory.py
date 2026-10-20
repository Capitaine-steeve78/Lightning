"""Platform selection."""

import sys

from .base import Platform, UnsupportedPlatformError
from .windows import WindowsPlatform


def current_platform() -> Platform:
    if sys.platform == "win32":
        return WindowsPlatform()
    raise UnsupportedPlatformError(
        f"Unsupported platform: {sys.platform} (supported: Windows)"
    )
