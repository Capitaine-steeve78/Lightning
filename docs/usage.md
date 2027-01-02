# Usage

`lightning` is the same command as `ltng`. `ltng --help` and
`ltng <command> --help` list the options.

## update

```sh
ltng update
```

Updates Lightning to the latest version: see
[installation.md](installation.md#upgrading).

## uninstall

```sh
ltng uninstall [--confirm]
```

Removes Lightning from this machine: see
[installation.md](installation.md#uninstalling).

## help and version

```sh
ltng help [command]    # same as ltng [command] --help
ltng --version
```

## init

```sh
ltng init [-C DIR]
```

Asks for the project name (default: the folder name), the server address and the
start command, then writes [`lightning.conf`](configuration.md). The default
command is `uv run --no-sync main.py`, or `./<name>` if there is a `go.mod`. It
refuses to overwrite an existing file.

## pair

```sh
ltng pair HOST [--port PORT]
```

It asks for the pairing code, or reads it from standard input in a script: other
users of the PC can read command lines.

Registers this computer's key on a receiver. Use the same `HOST` and port as in
`lightning.conf`: the pairing is stored under that exact address.

## deploy

```sh
ltng deploy [-m MESSAGE] [--confirm] [--dev] [--push] [-C DIR]
```

The project directory must be inside a Git repository. The steps are:

1. Ask the receiver for the current prod version.
2. List the new files that will be added to Git.
   Prod only: settle the version, confirm, ask for a commit message.
3. Stage the changed files of the project directory and check that the tracked
   `.py` files compile.
4. Go projects: build the program. Run the `[checks]` commands.
5. Commit the project directory (if something changed). A failed compile, build
   or check commits nothing, but the files stay staged.
6. Send an archive built from that commit. The server installs it.

The commit is made before the upload, so it exists even if the server then
refuses the version.

### Prod and dev

| | `ltng deploy` (prod) | `ltng deploy --dev` |
|-|----------------------|---------------------|
| Confirmation | asked | not asked |
| Commit message | required | automatic (`ltng dev <date>`) unless `-m` |
| Version | `version` from `lightning.conf` | `<current prod or 0.0.0>-dev+<commit>` |
| Rollback | yes | **no** |
| Role needed | `prod` or `admin` | `dev`, `prod` or `admin` |

**Dev is not a separate environment.** Dev and prod of one project on one server
use the same service and the same protected data. A dev deployment replaces what
is running, and if it fails, the broken dev version stays in place until you
deploy again. For a real test environment, use another server, or another
project name.

### Version rule

A version is one to four numbers, with an optional `v`: `1.4`, `v1.4.0`.
`v1.2` equals `1.2.0`; `1.2` is older than `1.10`.

Each prod deployment needs a version newer than the current one. If yours is not
newer, `ltng` asks for a new number and writes it into `lightning.conf`.

The server ties a number to its commit, even when the deployment is refused or
fails. You can retry the same number only with the same commit.

### --confirm, -m, --push

- `--confirm` skips the question `Tested by hand? [y/N]`. It also means `ltng`
  does not ask for a new version: an old version is an error. It does not skip
  the commit message.
- `-m` sets the commit message (2000 characters at most), also used as release notes. For a script, use
  `ltng deploy --confirm -m "Fix login"`.
- `--push` runs `git push` once the server has accepted. If the push fails, the
  deployment stays done and `ltng` says `Deployed, but not pushed`.

After an accepted prod deployment, the commit is recorded in your repository as
`refs/lightning/deploys/<version>`.

### Checks

```toml
[checks]
run = ["uv run pytest -q"]
```

Each command runs on your PC, in the project directory, through the shell, for
prod and dev. The first non-zero exit cancels the deployment.

The `[health] check` command is different: it runs on the server after start.

### Go

If the project directory has a `go.mod`, `ltng` runs `go build` on your PC for
Linux (`[build] arch`, `CGO_ENABLED=0`). The main package must be next to
`go.mod`. The program is sent under the project name, so set
`exec = "./<name>"` and have no file or folder of that name in the project. The
sources are sent too. The server does not need Go.

### Python dependencies

If the project has a `uv.lock`, the server runs `uv sync --frozen` in the new
release before starting it. Commit `uv.lock`.

## What is never sent

Only files that are in the commit are sent, so files ignored by Git are not.
In addition, these are never added or sent, at any depth and in any letter case:

- `.env`, `.env.*` (this includes `.env.example`)
- `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.ppk`, `*.jks`, `*.keystore`
- `id_rsa*`, `id_dsa*`, `id_ecdsa*`, `id_ed25519*`
- `.git`, `.venv`, `__pycache__`
- everything listed in `protect`
- symbolic links

This only concerns what `ltng` adds and sends. A secret you committed yourself
is still in your Git history, and `--push` pushes that history.

## Protected files and folders

```toml
[service]
protect = ["data/", "settings.json"]
```

Protected entries live on the server only, are shared by all versions, and are
linked into each release. Rollback does not restore their content. If your program saves a
protected file by replacing it, the next deployment moves the new file back into place and
keeps the older one beside it as `<name>.ltng-old`.

**End folders with `/`.** The server then creates the folder. A file entry is not
created: your program creates it, or it is taken from what the previous release
had when you first protect it.

## Install, health check and rollback

The server unpacks the new release, installs dependencies, points `current` at it
and restarts `ltng-<name>.service`. It then waits `[health] wait` seconds. The
version fails if:

- the service is not active,
- systemd had to restart it, or
- the `check` command exits non-zero.

On a failed prod deployment, the previous healthy version is put back and
restarted. On a first deployment there is none: the service is stopped. The last
3 healthy versions are kept. There is no manual rollback command: to go back,
deploy the older code under a new version number.

Only one deployment runs at a time on a server.

## On the server

Releases and protected data are in `<state>/apps/<name>/` (`releases`, `shared`,
`current`); `<state>` is `~/.local/share/ltng`, or `/var/lib/ltng` for root.
Logs:

```sh
journalctl --user -u ltng-<name>    # non-root
journalctl -u ltng-<name>           # root
```

The project name `receiver` is reserved. There is no command to remove a project:
stop and disable `ltng-<name>`, then delete its unit file and its `apps` folder
(which includes the protected data).

## keys

Admin only. Run from a project directory (or with `-C DIR`): `lightning.conf`
says which server to talk to. Keys are valid for the whole server, not for one
project.

```sh
ltng keys list
ltng keys invite dev      # or prod, admin
ltng keys remove <id>
```

`invite` prints the `ltng pair` line and the code to give to the person. User
names are reduced to unaccented letters, digits, `.`, `_` and `-`, and one already
taken by another key gets a number (`ann-2`). A new code replaces
any pending one. The last admin key cannot be removed. On the server itself,
`ltng server pair [--role dev|prod|admin]` does the same as `invite`.

## hook

Admin only. Manages the [third-party program](third-party.md).

```sh
ltng hook set <url>
ltng hook show
ltng hook remove
```
