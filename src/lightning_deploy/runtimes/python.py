"""Built-in Python runtime plugin."""

from __future__ import annotations

from pathlib import Path

from .base import Runtime
from ..transport.base import Transport


class PythonRuntime(Runtime):
    name = "python"
    version = "builtin"

    @property
    def default_ignore_send(self) -> tuple[str, ...]:
        return (".venv", "__pycache__", "*.pyc", "*.log", ".idea", ".vscode")

    @property
    def default_ignore_protect(self) -> tuple[str, ...]:
        return ("data/",)

    @property
    def default_exec(self) -> str:
        return "uv run --no-sync main.py"

    @property
    def default_build(self) -> tuple[str, ...]:
        return ("uv sync --frozen",)

    @property
    def default_healthcheck(self) -> tuple[str, ...]:
        return ("service",)

    def build_env(self, target_path: str) -> dict[str, str]:
        return {
            "HOME": target_path,
            "UV_CACHE_DIR": f"{target_path}/.lightning/uv-cache",
            "UV_PYTHON_INSTALL_DIR": f"{target_path}/.lightning/python",
            "UV_PROJECT_ENVIRONMENT": f"{target_path}/.venv",
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        }

    def preflight(self, transport: Transport) -> None:
        result = transport.run("command -v uv")
        if result.returncode != 0:
            raise RuntimeError("UV is not installed on the target")

    def detect(self, project_dir: Path) -> bool:
        return (project_dir / "pyproject.toml").exists() or any(project_dir.glob("*.py"))

    def metadata(self) -> dict[str, str]:
        return {"name": self.name, "version": self.version, "origin": "built-in"}
