from typer.testing import CliRunner

from lightning_deploy.cli import app


runner = CliRunner()


def test_help_lists_available_commands() -> None:
    result = runner.invoke(app, ["help"])
    assert result.exit_code == 0
    assert "doctor" in result.stdout
    assert "init" in result.stdout
    assert "help" in result.stdout


def test_help_shows_command_options() -> None:
    result = runner.invoke(app, ["help", "init"])
    assert result.exit_code == 0
    assert "--no-connect" in result.stdout
    assert "--regenerate-id" in result.stdout


def test_help_rejects_unknown_command() -> None:
    result = runner.invoke(app, ["help", "missing"])
    assert result.exit_code == 2
    assert "Unknown command 'missing'" in result.output
