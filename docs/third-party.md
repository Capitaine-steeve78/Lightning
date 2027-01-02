# Third-party program

You can have the receiver ask your own program before each deployment (prod and
dev). It may allow it, refuse it, or take it over.

An admin registers it from a project directory:

```sh
ltng hook set https://host/path     # http:// or https://
```

The secret is printed once. `hook set` again replaces the URL and the secret.
`ltng hook show` and `ltng hook remove` complete the set. There is one program
per server.

## Request

The receiver sends a `POST` with `Content-Type: application/json`, after the
version has been checked and before anything is installed.

| Field | Content |
|-------|---------|
| `project` | project name |
| `server` | host name of the server |
| `env` | `"prod"` or `"dev"` |
| `version` | for dev: `<version>-dev+<commit>` |
| `version_name` | release title, may be empty |
| `user` | user name recorded when the key was paired |
| `commit` | commit id |
| `notes` | commit message |
| `exec` | start command that will run |
| `check` | health check command that will run, may be empty |
| `protect` | protected paths |
| `date` | UTC, ISO 8601, to the second |
| `archive` | path where the archive will be if you answer `handled` |
| `sha256` | SHA-256 of the archive, hex |
| `nonce` | random, different for each request |

`commit` is what the sender says; only `sha256` identifies the content.

## Signature

The header `X-Ltng-Signature` is the HMAC-SHA256, in hex, of the raw request
body. The key is the secret string as printed (its text bytes, not hex-decoded).
Check it before parsing:

```python
import hashlib, hmac

def authentic(secret: str, body: bytes, signature: str) -> bool:
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
```

## Response

A 2xx response with a JSON body, 64 KiB at most, **signed with the same secret**:

```json
{"decision": "allow", "reason": "optional text"}
```

The response header `X-Ltng-Signature` is the HMAC-SHA256, in hex, of the
request's `X-Ltng-Signature` value followed by the raw response body:

```python
def sign_answer(secret: str, request_signature: str, body: bytes) -> str:
    return hmac.new(secret.encode(), request_signature.encode() + body, hashlib.sha256).hexdigest()
```

An answer without the right signature counts as no answer.

`reason` is cut at 500 characters and shown to the person deploying for `refuse`
and `handled`.

## The four outcomes

| Outcome | Effect |
|---------|--------|
| `allow` | Lightning installs as usual. |
| `refuse` | Nothing is installed; the deployment fails. |
| `handled` | Lightning keeps the archive and installs nothing; the deployment succeeds. |
| no answer | Nothing is installed; the deployment fails. |

"No answer" covers a timeout (30 s in total), a missing or wrong signature, a connection or certificate error, a non-2xx
status, a redirect (not followed), invalid JSON and an unknown `decision`. No
proxy is used. With `https://`, the certificate must be trusted by the server.

Nothing is installed either if the sender's key was removed, or the program changed
or removed, before the answer.

Because the number is reserved before asking, a refused or unanswered prod
version can be retried only with the same commit.

## handled

The archive (`.tar.gz`) is copied to `<state>/handled/<project>/<version>.tar.gz`,
the path given in `archive`. The copy is made **after** your response has been
received, so read it after answering, not during the request. The last 3 per
project are kept.

Your program must run **on the same machine** as the receiver: only a path is
sent, and the folder is readable only by the receiver's user (and root). Verify
`sha256` before using the file.

A `handled` prod version counts as the current version: the next one must be
newer.
