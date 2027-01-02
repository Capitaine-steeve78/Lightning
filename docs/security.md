# Security

Lightning has not been audited, and has never been tried against a real systemd
server. A receiver runs whatever a paired key sends it.

## LAN or VPN only

The receiver accepts only loopback, private (10/8, 172.16/12, 192.168/16),
link-local, `100.64.0.0/10` (used by some VPNs), and local IPv6 ranges, unless
started with `--allow-public`. It listens on IPv4. This filter is not a
firewall: close the port to the Internet as well.

## Transport and server identity

- TLS 1.2 or newer, with a self-signed certificate created on the server.
- The pairing code contains the certificate's fingerprint (the first 32 hex
  characters of its SHA-256). The PC stores it and compares it on every
  connection, before sending anything. No certificate authority is involved, so
  pass the code over a channel you trust.

## Keys and requests

- Each PC has one Ed25519 key, in `~/.ltng/key.pem`. It is **not encrypted by a
  passphrase**: anyone who can read the file can deploy.
- Each request is signed, including the archive hash and the server fingerprint.
  Requests older than 5 minutes are refused, and each one is accepted once. Keep
  both clocks correct.
- A pairing code works once, for 15 minutes. Only one is pending at a time.

## Roles

| Role | Can |
|------|-----|
| `dev` | deploy with `--dev` |
| `prod` | deploy dev and prod |
| `admin` | deploy, manage keys and the third-party program |

**Roles guard against mistakes, not against a hostile user.** Any deployment,
including `--dev`, runs the sender's code as the receiver's user. That code can
read the receiver's state (TLS key, paired keys, third-party secret), change it,
and touch every project on that server. Give a key only to people you would give
a shell as that user. Keys are not limited to one project.

To revoke access: `ltng keys remove <id>`. It does not undo what that key already
deployed. A third-party program set by that key stays active: `keys remove` says so.

## Root

A root receiver runs your services as root: a flaw in Lightning, in a deployed
program, or one stolen key gives away the whole server. Prefer a normal user.

## What is not protected against

- A paired person, or a stolen key or PC, acting maliciously.
- Anyone who has the receiver's user or root on the server.
- Bad dependencies: `uv sync` runs on the server as the receiver's user.
- Secrets already committed to your Git history (`--push` pushes them).
- Denial of service from a machine on your network, beyond basic limits: when the
  receiver is full, the oldest connection without a valid signature is closed.
- Data damage: protected data is shared by prod and dev and is never rolled back
  or backed up.
- Skipping the third-party program: code already deployed can remove its
  configuration.
- Reading what is sent to a third-party program over plain `http://` on a network
  (commands, user name, release notes). Its answer is signed and cannot be forged.
  Use `https://` or `127.0.0.1`.
