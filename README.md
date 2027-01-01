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

Needs [UV](https://docs.astral.sh/uv/getting-started/installation/) and Git, on
both the PC and the server. On both:

```sh
git clone https://github.com/Capitaine-steeve78/Lightning.git
cd Lightning
uv tool install .
uv tool update-shell   # if `ltng` is not found, then open a new shell
```

`ltng` and `lightning` are the same command.

## 5-minute quick start

1. On the server, as the user that will run the services:

   ```sh
   ltng server install
   ```

   It prints a pairing code. If that user is not root, an administrator also
   runs `sudo loginctl enable-linger <user>` once.

2. On the PC, within 15 minutes:

   ```sh
   ltng pair <server-address> <code>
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
