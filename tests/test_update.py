import io
import os
import subprocess
import sys

from lightning_deploy import cli, update


def test_update_runs_the_latest_script(monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(update.subprocess, "run", run)
    monkeypatch.setattr(update.subprocess, "Popen", run)
    monkeypatch.setattr(update.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(b"echo " + url.encode()))
    if sys.platform == "win32":
        monkeypatch.setattr(update.subprocess, "CREATE_NEW_CONSOLE", 16, raising=False)
        assert cli.main(["update"]) == 0
        assert "install.ps1 | iex" in calls[0][0][-1]
    else:
        assert cli.main(["update"]) == 0
        assert calls[0][0] == ["sh"] and calls[0][1]["input"].endswith(b"/install.sh")
        monkeypatch.setattr(update.os, "geteuid", lambda: os.stat(update.__file__).st_uid + 1)
        assert cli.main(["update"]) == 1
        assert len(calls) == 1


def test_uninstall_refuses_what_the_script_did_not_install(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(update.sys, "prefix", str(tmp_path / ".venv"))
    assert cli.main(["uninstall", "--confirm"]) == 1
    assert "uv tool uninstall" in capsys.readouterr().err
