# M0 technical spikes

These notes record the M0 checks that can be run on the Windows development
machine. They are deliberately separate from production code.

## C1/C2: SSH library and host keys

M0 uses Paramiko. It supports the Windows OpenSSH agent, Ed25519 keys,
OpenSSH `known_hosts` loading (including hashed entries and non-standard
`[host]:port` entries), connection timeouts, and synchronous command
execution. `RejectPolicy` intentionally refuses unknown or changed host keys;
first-contact confirmation and persistence are wired in M1.

## C3: Git plumbing

The snapshot implementation is M2 scope. The required Windows checks are:

```powershell
$env:GIT_INDEX_FILE = "$env:TEMP\lightning index"
git -c core.autocrlf=input -c core.safecrlf=false update-index --add --stdin -z
git write-tree
git commit-tree <tree> -m "lightning spike"
```

## C4: UV

UV 0.10.4 is available on the development machine. Target-side install
semantics remain an M0-to-M1 verification item because they require a Linux
target with systemd.

## C5-C12

Systemd, privilege tools, GNU tar ownership, `noclobber`, target utilities,
console fallback, Windows `known_hosts` creation, and `watchfiles` behavior
require the test LXC or editor environment. They remain explicit acceptance
checks rather than silently assumed behavior.
