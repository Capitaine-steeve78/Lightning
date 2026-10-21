<p align="center">
  <img
    src="pictures/logo/Lightning0,125K.png"
    alt="Lightning"
    width="256"
  >
</p>

# Lightning

> [!caution]
> Lightning is still under development and may contain bugs or invalid commands. We strongly advise against using it in production at this time.

Lightning is a Windows-first command-line deployment tool for sending a
development project to a Linux machine running `systemd`. It uses SSH, Git
snapshots, controlled archives, health checks, and automatic rollback.

Lightning provides two equivalent commands:

```powershell
ltng ...
lightning ...
```

The current v1 implementation targets Windows 10/11 as the development
machine, Linux with `systemd` as the deployment target, and Python projects
using UV.

## What Lightning guarantees

- SSH host keys are verified on every connection.
- SSH passwords are used only during initial setup and are never stored.
- Deployment snapshots do not change the user's branch, index, or working
  tree.
- `lightning.conf` and built-in secret patterns are never uploaded.
- Protected files on the target are not overwritten.
- A deployment version is consumed once upload starts.
- A failed deployment can automatically restore the previous healthy version.
- A remote lock prevents two deployments from changing the same target at once.
- No Lightning agent is installed on the target. Only UV and the `.lightning`
  deployment directory are used.

## Requirements

Development machine:

- Windows 10 or Windows 11
- Python 3.11 or newer
- Git
- UV

Deployment target:

- Linux with `systemd`
- SSH server
- An SSH user with root privileges, or passwordless `sudo` where required
- UV installed for the target service account

Install UV from the official documentation:
<https://docs.astral.sh/uv/getting-started/installation/>

## Installation

### One-command installation from GitHub

If the repository is not cloned yet, run this command in PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass; irm https://raw.githubusercontent.com/Capitaine-steeve78/Lightning/main/install-lightning.ps1 | iex
```

The script downloads the package directly from the public GitHub repository
through UV, installs `ltng` and `lightning` globally, and updates the UV tools
directory in `PATH`. This command executes the installer currently published
on the `main` branch; inspect the script first if you need to review it before
execution.

### Install from this checkout

From the repository root:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\install-lightning.ps1
```

The script installs the editable package with UV and adds the UV tools
directory to `PATH`. Open a new PowerShell window if the commands are not
recognized immediately.

To update an editable installation:

```powershell
.\install-lightning.ps1 -Force
```

To uninstall the commands:

```powershell
.\install-lightning.ps1 -Uninstall
```

The equivalent manual installation is:

```powershell
uv tool install --editable .
uv tool update-shell
```

### Install a built wheel

Build the package and install the wheel:

```powershell
uv build
$wheel = (Get-ChildItem dist\*.whl | Select-Object -First 1).FullName
uv tool install $wheel --force
```

Verify both aliases:

```powershell
ltng --help
lightning --help
```

## Create a project

Run `init` from the directory that contains the application:

```powershell
cd C:\work\my-service
ltng init
```

Interactive initialization asks for the target host and SSH user. It creates
an Ed25519 key when needed, verifies the target host key, prepares SSH access,
writes `lightning.conf`, and registers the project locally.

For a non-interactive local setup that does not contact the target:

```powershell
ltng init `
  --name "My Service" `
  --runtime python `
  --host 192.0.2.10 `
  --user root `
  --path /opt/my-service `
  --yes `
  --no-connect
```

Use `--force` to replace an existing configuration. Use
`--regenerate-id` when the project must receive a new UUID.

`lightning.conf` is strict TOML. The most important fields are:

```toml
schema = 1

[project]
id = "00000000-0000-4000-8000-000000000000"
name = "My Service"
version = "0.1.0"
runtime = "python"

[target]
host = "192.0.2.10"
port = 22
user = "root"
key = "~/.ssh/lightning_ed25519"
path = "/opt/my-service"

[service]
name = "my-service"
exec = "uv run --no-sync main.py"
user = "my-service"
create_user = true
restart = "on-failure"
restart_sec = 2
enable = true

[build]
before_restart = ["uv sync --frozen"]

[healthcheck]
wait = 10
checks = ["service"]
rollback_on_failure = true
```

The Python runtime also provides safe defaults for ignored files, build
environment variables, the build command, and the health check.

## Deploy

Validate the local setup first:

```powershell
ltng doctor
```

Create a deployment:

```powershell
ltng deploy
```

Preview the local snapshot and generated systemd unit without connecting:

```powershell
ltng deploy --dry-run
```

If the target directory already contains files and no Lightning manifest,
Lightning refuses to continue. Explicitly adopt it only after reviewing the
backup behavior:

```powershell
ltng deploy --adopt
```

The deployment pipeline creates an isolated Git snapshot, uploads a controlled
tar archive, swaps the files, runs the configured build, installs the systemd
unit, restarts the service, runs health checks, and records the result in the
remote manifest and JSONL history.

## Watch mode

Deploy after filesystem changes:

```powershell
ltng deploy --watch
```

Watch mode waits two seconds after the last event, ignores internal folders
such as `.git`, `.lightning`, `.venv`, and `__pycache__`, and uses versions such
as `0.1.0.w1`. It stops on `Ctrl+C` or on the first failed deployment.
`--watch` cannot be combined with `--dry-run`.

## Rollback and locks

Restore the last healthy version:

```powershell
ltng rollback
```

Restore a named version:

```powershell
ltng rollback 0.1.0 --yes
```

Preview a rollback:

```powershell
ltng rollback --dry-run
```

If a process crashed while holding the remote lock, inspect and remove it
explicitly:

```powershell
ltng unlock
ltng unlock --yes
```

## Project registry and status

Lightning stores the local registry in
`%LOCALAPPDATA%\Lightning\registry.db`. Set `LIGHTNING_HOME` to use another
directory.

```powershell
ltng projects list
ltng status
ltng status --check
ltng status "My Service"
ltng projects relink "My Service" C:\work\my-service
ltng projects forget "My Service"
```

`status` keeps unreachable registered projects visible and can return a
non-zero exit code with `--check` when a project is unhealthy or unreachable.

## Help and runtimes

List commands and inspect command options:

```powershell
ltng help
ltng help deploy
```

List built-in and installed runtime plugins:

```powershell
ltng plugins
```

Third-party runtimes expose an entry point in the
`lightning.runtimes` group and implement the `Runtime` contract in
`src/lightning_deploy/runtimes/base.py`.

## Development and verification

Install all development dependencies with UV:

```powershell
uv sync --all-groups
```

Run the complete test suite and packaging checks:

```powershell
uv run pytest -q
uv run python -m compileall -q src tests
uv lock --check
uv build
git diff --check
```

The repository includes a commented M3 regression scenario at
`tests/test_m3_integration.py` and transport, registry, watch, runtime, and
packaging tests. GitHub Actions repeats the checks on Windows for every push
and pull request.

## Current scope

Implemented commands are:

`help`, `doctor`, `init`, `deploy`, `rollback`, `unlock`, `status`,
`projects list`, `projects forget`, `projects relink`, and `plugins`.

The v1 architecture reserves names such as `diff`, `history`, `logs`,
`version`, `bump`, `start`, `stop`, and `restart`, but they are not exposed by
the current CLI yet.

No real LXC or systemd target is bundled with the test suite. The automated
tests use the fake transport; a real target is still required to validate SSH,
systemd, UV installation, and the end-to-end health-check path.
