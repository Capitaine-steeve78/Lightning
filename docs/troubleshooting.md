# Troubleshooting

Lightning has never been tried against a real systemd server yet, so expect
problems this page does not list.

Receiver logs: `journalctl --user -u ltng-receiver` (root: without `--user`).
Service logs: the same with `ltng-<name>`.

## Connection and pairing

| Message | What to do |
|---------|------------|
| `Cannot reach host:port` | Check the address, the port, the firewall, and that `ltng-receiver` is running. |
| `Server fingerprint of ... does not match` | Nothing was sent. If you reinstalled the receiver, pair again; if not, find out which machine answers. |
| `Not paired with host:port` | `ltng pair` with the same address and port as in `lightning.conf`. |
| `Invalid pairing code` | Copy the whole code, including the part after `-`. |
| `Pairing refused: wrong, used or expired code` | `ltng server pair` on the server, as the receiver's user. |
| `Unknown key: pair this computer with the server first` | Your key was removed or the server state was reset. Pair again. |
| `Request expired: check the clock ...` | Synchronize both clocks (5 minutes of difference at most). |
| `Your key has the 'dev' role, which does not allow this` | Use `--dev`, or ask an admin for another role. |
| `... is damaged: delete it and pair again` | Delete the named file in `~/.ltng`. |
| `LTNG_HOME must be inside ...` / `Other users can change ...` | Move the folder into your user folder (Windows), or `chmod 700` it (Linux). |
| `Too many connections, try again` | Something on the network floods the receiver. Try again, and look at its log. |
| Connection closed at once from a public address | The receiver refuses it (see its log). Use a VPN. |

## Before sending

| Message | What to do |
|---------|------------|
| `... is not in a git repository` | `git init` in the project directory. |
| `git does not know who you are` | Set `user.name` and `user.email`. |
| `... does not compile (line N)` | Fix the syntax error. |
| `Check failed: ...` | A `[checks]` command exited non-zero. |
| `go was not found` / `go build failed` | Install Go; the main package must be next to `go.mod`. |
| `... already exists in the project: the Go program is sent under that name` | Rename that file or folder, or the project. |
| `No answer (not an interactive terminal): cancelled` | Use `--confirm` and `-m`, with a newer version. |
| `Nothing to deploy: git sees no file in this directory` | Check `.gitignore` and the directory. |
| `The archive is larger than 500 MB` | Remove large files from Git. |

## On the server

| Message | What to do |
|---------|------------|
| `Version X is not newer than Y` | Raise `version`. |
| `Version X was already used for another commit` | Use a new number. |
| `Another deployment is running, try again later` | Wait. |
| `Version X failed (...): rolled back to Y` | Read the service logs. |
| `Version X failed (...): the service is stopped` | First deployment failed. Read the logs, then deploy again. |
| `Dev version ... is installed but failed` | Dev has no rollback and the service is the same as prod: fix and deploy again (a dev or a newer prod version). |
| `the service did not stay up` / `restarted` | Your program exited. It must run in the foreground. A one-off script fails this check. |
| `Could not prepare version X` | Often `uv sync --frozen`: commit an up-to-date `uv.lock`. Nothing was switched. |
| `The third-party program did not answer` / `Refused by ...` | See [third-party.md](third-party.md). |
| `Connection to the server was lost` | The client waits 15 minutes at most. Check the server logs: the installation may have gone on. |

## ltng server install

| Message or symptom | What to do |
|--------------------|------------|
| `uv is not in PATH` | Install UV for this user. |
| `Other users can read or change ...` / `Other users can change ...` | See `LTNG_STATE` in [installation.md](installation.md#root). |
| `This installation belongs to another user` | Clone and install Lightning as root itself. |
| `systemctl --user ... failed` (cannot connect to bus) | Log in directly as the user, not with `su`, and enable lingering. |
| Services stop when you log out | `sudo loginctl enable-linger <user>`. |
| `ltng: command not found` | Open a new shell. Still missing: run the install script again. |
| `An older ltng ... comes first` | Run the command the warning gives. One installed with pip needs `uv pip uninstall --python <that python> lightning-deploy`, not `uv tool uninstall`. |
