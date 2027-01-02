# Configuration: lightning.conf

A TOML file in the project directory, created by `ltng init`.

```toml
[project]
name = "my-app"
version = "0.1.0"
version_name = ""

[server]
host = "192.168.1.10"
port = 7420

[service]
exec = "uv run --no-sync main.py"
protect = []

[health]
wait = 10
check = ""

[checks]
run = []

[build]
arch = "amd64"
```

| Key | Type | Default | Meaning |
|-----|------|---------|---------|
| `project.name` | string | required | Lowercase letters, digits and `-`; starts with a letter or digit; 41 characters at most; not `receiver`. Names the service `ltng-<name>`. |
| `project.version` | string | required | Prod version: one to four numbers, optional `v`. See the [version rule](usage.md#version-rule). |
| `project.version_name` | string | `""` | Optional release title, passed to the third-party program. |
| `server.host` | string | required | Server address (host name or IP address), the same as in `ltng pair`. |
| `server.port` | integer | `7420` | Receiver port, 1 to 65535. |
| `service.exec` | string | required | Start command, one line, run by `/bin/sh` in the release folder. |
| `service.protect` | list of strings | `[]` | Relative paths kept on the server across versions. [End folders with `/`](usage.md#protected-files-and-folders). |
| `health.wait` | integer | `10` | Seconds the service must stay up, 0 to 600. |
| `health.check` | string | `""` | Shell command run on the server, in the release folder, after the wait. Must exit 0. Empty: no check. |
| `checks.run` | list of strings | `[]` | Commands run on the PC before committing. |
| `build.arch` | string | `"amd64"` | Server architecture for Go builds: `amd64` or `arm64`. |

A key of the wrong type, or a missing required key, gives
`lightning.conf: [section] key is missing or invalid`.

Check lines in `lightning.conf` are executed by your shell: read the file before
running `ltng deploy` in a project you did not write.
