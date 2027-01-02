# Installation

Lightning has two sides, installed from the same repository: the **PC** you
deploy from and the **server** that runs your services (the receiver).

Lightning has never been tried against a real systemd server yet. Try it on a
machine you can afford to lose.

## Requirements

| Machine | Needs |
|---------|-------|
| PC (Windows or Linux) | Git; [Go](https://go.dev/doc/install) for Go projects |
| Server | Linux with `systemd`, Git, and `curl` or `wget` |

The install scripts add [UV](https://docs.astral.sh/uv/) if it is missing, and UV
provides Python 3.12 or newer.

## Install

Linux (PC or server):

```sh
curl -LsSf https://raw.githubusercontent.com/Capitaine-steeve78/Lightning/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/Capitaine-steeve78/Lightning/main/install.ps1 | iex
```

The script installs UV if it is missing, then `ltng` (also `lightning`).
From a clone, run `sh install.sh` or
`powershell -ExecutionPolicy Bypass -File .\install.ps1` instead.

| Installed for | Program folder | Commands |
|---------------|----------------|----------|
| Windows user | `%LOCALAPPDATA%\Programs\Lightning` | its `bin` subfolder, added to `PATH` |
| Linux user | `~/.local/share/lightning` | `~/.local/bin` |
| Linux root | `/opt/lightning` | `/usr/local/bin` |

Open a new terminal afterwards if `ltng` is not found.

## PC

Git must know who you are, because `ltng deploy` commits:

```sh
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
```

Your private key and the list of paired servers are kept in `~/.ltng`
(`%USERPROFILE%\.ltng` on Windows). Set `LTNG_HOME` to use another folder.
It must be private: inside your user folder on Windows, writable only by you on
Linux. `ltng` refuses it otherwise.

## Server

Run `install.sh` **logged in as the user that will run the services**, then:

```sh
ltng server install
```

It writes the unit `ltng-receiver.service`, starts it on TCP port 7420 and
prints a pairing code (valid 15 minutes, one use, admin role). `uv` must be in
your `PATH`: the receiver keeps that `PATH` for itself and for your services.

Options:

- `--port N`: listen on another port. Then use `ltng pair <host> --port N`,
  and set `port` in `lightning.conf`.
- `--allow-public`: accept clients from public addresses (not recommended, see
  [security.md](security.md)).

Open the port in the server's firewall for your LAN or VPN only.

`ltng server run` runs the receiver in the foreground, without installing it.

### Non-root (recommended)

The receiver and your services are `systemctl --user` units, stored in
`~/.config/systemd/user`. State is in `~/.local/share/ltng`. An administrator
must run this once, otherwise the services stop at logout and do not start at
boot:

```sh
sudo loginctl enable-linger <user>
```

Log in directly as that user (for example over SSH), not with `su`, so that
`systemctl --user` works.

### Root

Run `install.sh` as root: a root receiver refuses code owned by another user.
Units are system units in `/etc/systemd/system`, and state is in `/var/lib/ltng`.
Read the root caveat in [security.md](security.md).

`LTNG_STATE` overrides the state folder. `ltng server install` writes it into
the receiver's unit; set the same value when you run `ltng server pair`. The
folder must belong to the receiver's user and be closed to the others
(`chmod 700`); for root, only root may be able to write in the folders above it.
The receiver refuses to start otherwise.

## Pair

On the PC:

```sh
ltng pair <host>
```

It asks for the code: other users of a PC can read command lines, so it is not an
argument.

If the code expired, run `ltng server pair` on the server. To give someone else
access, see [usage.md](usage.md#keys).

## Upgrading

Run this on the server and on the PC:

```sh
ltng update          # root installation on the server: sudo ltng update
```

It runs the latest install script from the `main` branch. On Windows the update
continues in a new window. On the server it restarts the receiver. Keys, the
server certificate and installed releases are kept, so there is no need to pair
again. Running services are not restarted.

If your `ltng` has no `update` command yet, run the install script again once.

## Uninstalling

```sh
ltng uninstall       # root installation on the server: sudo ltng uninstall
```

It asks for confirmation (`--confirm` skips it), removes the program and, on a
server, stops and removes the receiver. On Windows the removal finishes in a new
window.

It keeps:

- deployed services, which keep running;
- the receiver's data, keys and releases (`~/.local/share/ltng`, or
  `/var/lib/ltng` for root);
- your key and paired servers (`~/.ltng`);
- UV.

Delete those folders yourself if you want nothing left.
