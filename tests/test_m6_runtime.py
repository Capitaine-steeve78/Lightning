"""M6 regression checks for the runtime plugin contract."""

from pathlib import Path

import pytest

from lightning_deploy.core.init import build_config
from lightning_deploy.runtimes import available_runtimes, get_runtime
from lightning_deploy.runtimes.base import Runtime
from lightning_deploy.runtimes import loader
from lightning_deploy.transport.base import Transport
from lightning_deploy.runtimes.python import PythonRuntime


def test_m6_builtin_python_runtime_contract(tmp_path: Path) -> None:
    runtime = get_runtime("python")
    assert isinstance(runtime, PythonRuntime)
    assert runtime.default_build == ("uv sync --frozen",)
    assert runtime.build_env("/opt/demo")["UV_PROJECT_ENVIRONMENT"] == "/opt/demo/.venv"
    assert runtime.detect(tmp_path) is False


def test_m6_runtime_defaults_are_used_by_init() -> None:
    config = build_config(
        "Runtime defaults",
        "python",
        "host",
        22,
        "root",
        "~/.ssh/lightning_ed25519",
        "/opt/runtime-defaults",
    )
    assert 'exec = "uv run --no-sync main.py"' in config
    assert 'before_restart = ["uv sync --frozen"]' in config


def test_m6_unknown_runtime_is_explicit() -> None:
    with pytest.raises(ValueError, match="unknown runtime 'missing'"):
        get_runtime("missing")


def test_m6_plugins_lists_builtin_runtime() -> None:
    runtimes = {runtime.name: runtime for runtime in available_runtimes()}
    assert "python" in runtimes


def test_m6_fake_runtime_can_be_added_through_entry_point(monkeypatch) -> None:
    class FakeRuntime(Runtime):
        name = "fake"

        @property
        def default_ignore_send(self):
            return ()

        @property
        def default_ignore_protect(self):
            return ()

        @property
        def default_exec(self):
            return "fake start"

        @property
        def default_build(self):
            return ()

        @property
        def default_healthcheck(self):
            return ("service",)

        def build_env(self, target_path):
            return {"FAKE_TARGET": target_path}

        def preflight(self, transport: Transport):
            return None

        def detect(self, project_dir):
            return (project_dir / "fake.project").exists()

    class Entry:
        name = "fake"

        def load(self):
            return FakeRuntime

    class Entries:
        def select(self, *, group):
            assert group == "lightning.runtimes"
            return [Entry()]

    monkeypatch.setattr(loader.importlib.metadata, "entry_points", lambda: Entries())
    runtimes = loader.load_runtime_plugins()
    assert runtimes["fake"].default_exec == "fake start"
