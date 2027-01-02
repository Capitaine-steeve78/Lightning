<p align="center">
  <img
    src="pictures/logo/Lightning0,25K.png"
    alt="Lightning"
    width="256"
  >
</p>

# Lightning

> [!caution]
> Lightning is under development and has never been tried against a real
> systemd server. Do not use it in production.

Lightning (`ltng`) deploys a Python or Go project from your PC (Windows or
Linux) to your own Linux server running `systemd`, over TLS, with a health
check and automatic rollback. It is meant for a LAN or a VPN.

## Install

Needs Git. On both the PC and the server:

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

To update later: `ltng update`.

## 5-minute quick start

1. On the server, as the user that will run the services:

   ```sh
   ltng server install
   ```

   It prints a pairing code. If that user is not root, an administrator also
   runs `sudo loginctl enable-linger <user>` once.

2. On the PC, within 15 minutes:

   ```sh
   ltng pair <server-address>    # asks for the code
   ```

3. In your project directory:

   ```sh
   git init      # if it is not a Git repository yet
   ltng init     # asks three questions and writes lightning.conf
   ltng deploy   # asks for confirmation and a commit message
   ```

If the service does not stay up, the previous version is restored.

## Documentation

- [Installation](docs/installation.md)
- [Usage](docs/usage.md)
- [Configuration](docs/configuration.md): every `lightning.conf` key
- [Security](docs/security.md): read this before using it
- [Third-party program](docs/third-party.md)
- [Troubleshooting](docs/troubleshooting.md)

## Development

```sh
uv sync
uv run pytest -q
```

## License

[Apache 2.0](LICENSE). See [NOTICE](NOTICE). Copyright The Lightning authors.

Not yet: manual rollback.
