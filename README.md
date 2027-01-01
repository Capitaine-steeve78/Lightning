<p align="center">
  <img
    src="pictures/logo/Lightning0,25K.png"
    alt="Lightning"
    width="256"
  >
</p>

# Lightning

> [!caution]
> Lightning is under development. Do not use it in production.

Deploy a Python project from your PC to a Linux receiver running `systemd`,
over TLS, with a health check and automatic rollback.

## Requirements

- PC: [UV](https://docs.astral.sh/uv/getting-started/installation/) and Git.
- Server: Linux with `systemd`, UV and Git.

## Install

On both the PC and the server:

```sh
git clone https://github.com/Capitaine-steeve78/Lightning.git
cd Lightning
uv tool install .
uv tool update-shell   # if `ltng` is not found, then open a new shell
```

`ltng` and `lightning` are the same command.

## Set up the server

Run as the user that will run the services (root or not). For root, clone and
install while logged in as root: a root receiver refuses code owned by another user.

```sh
ltng server install
```

This starts the receiver on port 7420 and prints a pairing code.
As root, it uses system units. Otherwise it uses `systemctl --user` units, and
an administrator must run this once so they survive logout:

```sh
sudo loginctl enable-linger <user>
```

The receiver only accepts private network addresses unless you pass
`--allow-public`. `ltng server pair` prints a new code.

## Pair

On the PC, within 15 minutes (the code works once):

```sh
ltng pair <host> <code>
```

## Create a project

In the project directory, which must be a Git repository (`git init`):

```sh
ltng init
```

This writes `lightning.conf`:

```toml
[project]
name = "my-app"
version = "0.1.0"
version_name = ""          # optional release title

[server]
host = "192.168.1.10"      # same address as in `ltng pair`
port = 7420

[service]
exec = "uv run --no-sync main.py"
protect = []               # e.g. ["data/"] (folders end with "/"): kept across versions

[health]
wait = 10                  # seconds the service must stay up
check = ""                 # optional shell command, must exit 0
```

## Deploy

```sh
ltng deploy
```

It asks for confirmation (`--confirm` skips it) and a commit message (`-m`),
commits the project directory, sends it and installs it. Each deployment needs
a newer `version` (a failed number can only be retried with the same commit). If the service does not stay up or the check fails, the
previous version is restored.

`.env`, `.env.*`, `*.pem`, `id_rsa*`, `id_ed25519*`, `.git/` and `protect`
entries are never sent.

## Development

```sh
uv sync
uv run pytest -q
```

A flaw in a receiver running as root would give away the whole server; prefer a
normal user when you can.

## License

[Apache 2.0](LICENSE). See [NOTICE](NOTICE).

Not yet: `--dev`, rights management, third-party program, Go, version-change prompt, manual rollback.
