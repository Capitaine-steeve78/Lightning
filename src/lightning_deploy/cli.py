"""Typer command-line presentation layer."""

from pathlib import Path

import typer
from click import Context
from typer.main import get_command

from .core.init import InitError, initialize_project, slugify
from .core.config import ConfigError, load_config
from .core.deploy import deploy
from .core.registry import (
    find_project,
    forget_project,
    list_projects,
    register_project,
    relink_project,
)
from .core.status import inspect_projects
from .core.manifest import load_manifest_json
from .core.rollback import RollbackError, rollback
from .core.unlock import unlock
from .core.watch import watch_project
from .runtimes import available_runtimes
from .runtimes.loader import runtime_warnings
from .doctor import render_checks, run_local_checks
from .messages import UNKNOWN_COMMAND

app = typer.Typer(add_completion=False, no_args_is_help=True)
projects_app = typer.Typer(no_args_is_help=True)
app.add_typer(projects_app, name="projects")


def _transport_for(config):
    from .platform.windows import WindowsPlatform
    from .transport.ssh import SshTransport

    platform = WindowsPlatform()
    return SshTransport(
        config.target.host,
        config.target.port,
        config.target.user,
        platform.resolve_user_path(config.target.key),
        platform.known_hosts_path,
    )


@app.callback()
def callback() -> None:
    """Lightning deployment CLI. Use 'light help' for available commands."""


@app.command("help")
def help_command(command: str | None = typer.Argument(None)) -> None:
    """Show general help or detailed help for one command."""
    root = get_command(app)
    context = Context(root, info_name="light")
    if command is None:
        typer.echo(root.get_help(context))
        return
    command_context = Context(root, info_name="light")
    command_object = root.get_command(command_context, command)
    if command_object is None:
        typer.echo(UNKNOWN_COMMAND.format(command=command), err=True)
        raise typer.Exit(2)
    typer.echo(command_object.get_help(Context(command_object, info_name=f"light {command}")))


@app.command("doctor")
def doctor(config: Path | None = typer.Option(None, "--config", "-c")) -> None:
    """Run read-only local diagnostics."""
    raise typer.Exit(render_checks(run_local_checks(config or Path.cwd() / "lightning.conf")))


@app.command("plugins")
def plugins_command() -> None:
    """List installed runtimes and plugin-provided integrations."""
    for runtime in available_runtimes():
        metadata = runtime.metadata()
        typer.echo(f"{metadata['name']} | {metadata['version']} | {metadata['origin']}")
    for warning in runtime_warnings():
        typer.echo(f"Warning: plugin '{warning.name}' ignored: {warning.error}", err=True)


@app.command("init")
def init(
    name: str | None = typer.Option(None, "--name"),
    runtime: str = typer.Option("python", "--runtime"),
    host: str | None = typer.Option(None, "--host"),
    port: int = typer.Option(22, "--port"),
    user: str | None = typer.Option(None, "--user"),
    target_path: str | None = typer.Option(None, "--path"),
    key: str = typer.Option("~/.ssh/lightning_ed25519", "--key"),
    yes: bool = typer.Option(False, "--yes"),
    force: bool = typer.Option(False, "--force"),
    regenerate_id: bool = typer.Option(False, "--regenerate-id"),
    no_connect: bool = typer.Option(False, "--no-connect"),
) -> None:
    """Create lightning.conf and prepare SSH access."""
    directory = Path.cwd()
    project_name = name or (directory.name if not yes else None)
    if project_name is None:
        raise typer.BadParameter("--name is required with --yes")
    project_host = host or (None if yes else typer.prompt("Target host"))
    project_user = user or (None if yes else typer.prompt("SSH user", default="root"))
    if project_host is None or project_user is None:
        raise typer.BadParameter("--host and --user are required with --yes")
    project_slug = slugify(project_name)
    project_target_path = target_path or f"/opt/{project_slug}"
    trust = lambda message: typer.confirm(message, abort=True)
    try:
        config_path = initialize_project(
            directory,
            name=project_name,
            runtime=runtime,
            host=project_host,
            port=port,
            user=project_user,
            key=key,
            target_path=project_target_path,
            force=force,
            regenerate_id=regenerate_id,
            no_connect=no_connect,
            confirm=trust,
        )
    except InitError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    try:
        loaded = load_config(config_path)
        register_project(loaded.project.id, loaded.project.name, directory)
    except (ConfigError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Created {config_path}")


@app.command("deploy")
def deploy_command(
    dry_run: bool = typer.Option(False, "--dry-run"),
    adopt: bool = typer.Option(False, "--adopt"),
    watch: bool = typer.Option(False, "--watch"),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Snapshot the project and deploy it to the configured target."""
    config_path = config or Path.cwd() / "lightning.conf"
    try:
        if watch and dry_run:
            raise typer.BadParameter("--watch cannot be combined with --dry-run")
        loaded = load_config(config_path)
        if watch:
            def deploy_watched(project_dir, watched_config):
                watched_transport = _transport_for(watched_config)
                try:
                    result = deploy(
                        project_dir,
                        watched_config,
                        watched_transport,
                        dry_run=False,
                        adopt=adopt,
                    )
                    typer.echo(
                        f"Deployed '{result.version}' ({result.changed_files} files, "
                        f"commit {result.commit[:7]})"
                    )
                    return result
                finally:
                    watched_transport.close()

            typer.echo("Watch mode active. Press Ctrl+C to stop.")
            watch_project(config_path.parent, loaded, deploy_watched)
            return
        transport = _transport_for(loaded)
        result = deploy(config_path.parent, loaded, transport, dry_run=dry_run, adopt=adopt)
    except (ConfigError, RuntimeError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    finally:
        if "transport" in locals():
            transport.close()
    typer.echo(
        f"Deployed '{result.version}' ({result.changed_files} files, "
        f"commit {result.commit[:7]})"
        if not dry_run
        else f"Dry run '{result.version}' ({result.changed_files} files)"
    )


@app.command("unlock")
def unlock_command(
    yes: bool = typer.Option(False, "--yes"),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Remove a stale remote deployment lock after confirmation."""
    transport = None
    try:
        loaded = load_config(config or Path.cwd() / "lightning.conf")
        transport = _transport_for(loaded)
        transport.connect()
        lock_content = transport.run(f"cat {loaded.target.path}/.lightning/lock")
        if lock_content.returncode != 0:
            typer.echo("No Lightning lock found.")
            return
        typer.echo(lock_content.stdout.strip())
        if not yes and not typer.confirm("Remove this lock?"):
            raise typer.Exit(0)
        unlock(transport, loaded.target.path)
        typer.echo("Lock removed.")
    except (ConfigError, RuntimeError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    finally:
        if transport is not None:
            transport.close()


@app.command("rollback")
def rollback_command(
    version: str | None = typer.Argument(None),
    yes: bool = typer.Option(False, "--yes"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Restore a healthy archived version without changing local files."""
    config_path = config or Path.cwd() / "lightning.conf"
    transport = None
    try:
        loaded = load_config(config_path)
        transport = _transport_for(loaded)
        transport.connect()
        probe = transport.run(f"cat {loaded.target.path}/.lightning/manifest.json")
        if probe.returncode != 0 or not probe.stdout.strip():
            raise RollbackError("No healthy version to roll back to")
        manifest = load_manifest_json(probe.stdout.encode("utf-8"))
        target = (manifest.data.get("last_healthy") or {}).get("version") if version is None else version
        if not target:
            raise RollbackError("No healthy version to roll back to")
        if target == manifest.deployed_version:
            raise RollbackError("Requested version is already online")
        if dry_run:
            typer.echo(f"Would roll back '{manifest.deployed_version}' to '{target}'.")
            return
        if not yes and not typer.confirm(f"Roll back '{manifest.deployed_version}' to '{target}'?"):
            raise typer.Exit(0)
        restored = rollback(
            transport,
            root=loaded.target.path,
            service_name=loaded.service.name,
            manifest=manifest,
            requested=target,
            checks=loaded.health_checks,
            wait=loaded.health_wait,
            host=loaded.target.host,
            user=loaded.target.user,
        )
        typer.echo(f"Rolled back to '{restored}'.")
    except (ConfigError, RollbackError, RuntimeError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(4) from exc
    finally:
        if transport is not None:
            transport.close()


@app.command("status")
def status_command(
    name: str | None = typer.Argument(None),
    errors: bool = typer.Option(False, "--errors"),
    check: bool = typer.Option(False, "--check"),
) -> None:
    """Show live status for registered projects."""
    projects = list_projects()
    if name:
        project = find_project(name)
        if project is None:
            typer.echo(f"No project named '{name}'.", err=True)
            raise typer.Exit(2)
        projects = [project]
    results = inspect_projects(projects, _transport_for)
    if not results:
        typer.echo("No projects registered.")
        return
    typer.echo("PROJECT | TARGET | ONLINE | SERVICE | STATE")
    has_error = False
    for result in results:
        if errors and "healthy" in result.state:
            continue
        has_error = has_error or not result.reachable or result.state.startswith("✗") or result.state.startswith("?")
        target = (
            f"{result.config.target.user}@{result.config.target.host}"
            if result.config else "-"
        )
        service = result.service_state or "?"
        typer.echo(
            f"{result.project.name} | {target} | {result.online_version or '-'} | "
            f"{service} | {result.state}"
        )
    if check and has_error:
        raise typer.Exit(3)


@projects_app.command("list")
def projects_list_command() -> None:
    """List projects registered on this machine."""
    projects = list_projects()
    if not projects:
        typer.echo("No projects registered.")
        return
    typer.echo("NAME | PATH | ID")
    for project in projects:
        typer.echo(f"{project.name} | {project.path} | {project.id}")


@projects_app.command("forget")
def projects_forget_command(name: str) -> None:
    """Forget a project without touching its files or target."""
    if not forget_project(name):
        typer.echo(f"No project named '{name}'.", err=True)
        raise typer.Exit(2)
    typer.echo(f"Forgot project '{name}'.")


@projects_app.command("relink")
def projects_relink_command(name: str, path: Path) -> None:
    """Relink a registered project to another local folder."""
    try:
        project = relink_project(name, path)
    except (ConfigError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Relinked '{project.name}' to {project.path}.")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
