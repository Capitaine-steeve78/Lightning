# Installation

Lightning has two sides, installed from the same repository: the **PC** you
deploy from and the **server** that runs your services (the receiver).

Lightning has never been tried against a real systemd server yet. Try it on a
machine you can afford to lose.

## Requirements

| Machine | Needs |
|---------|-------|
| PC (Windows or Linux) | [UV](https://docs.astral.sh/uv/getting-started/installation/), Git; [Go](https://go.dev/doc/install) for Go projects |
| Server | Linux with `systemd`, UV, Git (to clone Lightning) |

Lightning needs Python 3.12 or newer; UV provides it.

## PC (Windows or Linux)

```sh
git clone https://github.com/Capitaine-steeve78/Lightning.git
cd Lightning
uv tool install .
uv tool update-shell   # if `ltng` is not found, then open a new shell
```

Git must know who you are, because `ltng deploy` commits:

```sh
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
```

Your private key and the list of paired servers are kept in `~/.ltng`
(`%USERPROFILE%\.ltng` on Windows). Set `LTNG_HOME` to use another folder.

## Server

Install the same way, **logged in as the user that will run the services**, then:

```sh
ltng server install
```

It writes the unit `ltng-receiver.service`, starts it on TCP port 7420 and
prints a pairing code (valid 15 minutes, one use, admin role). `uv` must be in
your `PATH`: the receiver keeps that `PATH` for itself and for your services.

Options:

- `--port N`: listen on another port. Then use `ltng pair <host> <code> --port N`,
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

Clone and install **while logged in as root**: a root receiver refuses code
owned by another user. Units are system units in `/etc/systemd/system`, and
state is in `/var/lib/ltng`. Read the root caveat in [security.md](security.md).

`LTNG_STATE` overrides the state folder. `ltng server install` writes it into
the receiver's unit; set the same value when you run `ltng server pair`.

## Pair

On the PC:

```sh
ltng pair <host> <code>
```

If the code expired, run `ltng server pair` on the server. To give someone else
access, see [usage.md](usage.md#keys).

## Upgrading

Do the server and the PC together. In the cloned repository:

```sh
git pull
uv tool install --reinstall .
```

Then, on the server only, restart the receiver:

```sh
systemctl --user restart ltng-receiver    # non-root
systemctl restart ltng-receiver           # root
```

Keys, the server certificate and installed releases are kept, so there is no
need to pair again. Running services are not restarted.
