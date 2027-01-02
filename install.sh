#!/bin/sh
# Install or upgrade ltng on Linux: sh install.sh (as the user that will use it, or as root).
set -eu

if [ "$(id -u)" -eq 0 ]; then
    app=/opt/lightning
    bin=/usr/local/bin
    # a root receiver refuses code another user could edit: keep Python and the cache root-owned too
    export UV_PYTHON_INSTALL_DIR="$app/python" UV_CACHE_DIR="$app/cache" UV_LINK_MODE=copy
else
    app="$HOME/.local/share/lightning"
    bin="$HOME/.local/bin"
fi
export UV_TOOL_DIR="$app/tools" UV_TOOL_BIN_DIR="$bin"
old_path=$PATH
PATH="$bin:$PATH"

command -v git >/dev/null || { echo "Git is required: install it (apt install git) and run again." >&2; exit 1; }
if ! command -v uv >/dev/null; then
    echo "Installing UV..."
    if command -v curl >/dev/null; then
        script=$(curl -LsSf https://astral.sh/uv/install.sh)
    else
        script=$(wget -qO- https://astral.sh/uv/install.sh)
    fi
    printf '%s\n' "$script" | env UV_INSTALL_DIR="$bin" sh
fi

# from a clone, install that code; otherwise (piped from the web) fetch it
source=git+https://github.com/Capitaine-steeve78/Lightning
# piped from the web, $0 is the shell and the current directory says nothing: only trust it for the script file
case "$0" in
    install.sh | */install.sh)
        here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
        if grep -qs '^name = "lightning-deploy"' "$here/pyproject.toml"; then source=$here; fi ;;
esac
uv tool install --compile-bytecode --force --reinstall --python '>=3.12' "$source"

case ":$old_path:" in
    *":$bin:"*) ;;
    *) uv tool update-shell || true
       echo "Open a new shell so that ltng is found." ;;
esac
found=$(PATH=$old_path command -v ltng || true)
if [ -n "$found" ] && [ "$found" != "$bin/ltng" ]; then
    # one installed with pip is a plain script naming its Python; uv tool makes a link
    remove="uv tool uninstall lightning-deploy"
    [ -L "$found" ] || remove="uv pip uninstall --python $(sed -n '1s/^#!//p' "$found") lightning-deploy"
    echo "Warning: an older ltng at $found comes first. Remove it with: $remove"
fi

# an upgraded server: restart the receiver, if there is one
if [ "$(id -u)" -eq 0 ]; then
    unit=/etc/systemd/system/ltng-receiver.service
    scope=--system
else
    unit="$HOME/.config/systemd/user/ltng-receiver.service"
    scope=--user
fi
if [ -f "$unit" ]; then
    if grep -qF "$app/" "$unit"; then
        systemctl "$scope" try-restart ltng-receiver.service
        echo "Receiver restarted."
    else
        echo "The receiver still runs the previous installation: run 'ltng server install' again."
    fi
fi
echo "ltng is installed in $app"
