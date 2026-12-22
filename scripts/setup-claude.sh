#!/bin/sh
# Run from the project where Claude Code will use this checkout.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd -P)
launcher="$root/scripts/claude-mcp.sh"
app="$root/app/build/Freefall.app"
launch=yes
case "${1:-}" in
    "") build=yes ;;
    --connect-only) build=no; launch=no ;;
    --no-open) build=yes; launch=no ;;
    *) echo "Usage: scripts/setup-claude.sh [--connect-only|--no-open]" >&2; exit 2 ;;
esac
command -v claude >/dev/null || { echo "Claude Code is required on PATH." >&2; exit 1; }
registered=no
if existing=$(claude mcp get freefall 2>/dev/null); then
    if ! printf '%s\n' "$existing" | grep -Fqx "  Command: $launcher"; then
        echo "A different freefall registration exists. Inspect it with claude mcp get freefall. No changes made." >&2
        exit 1
    fi
    registered=yes
fi
if [ "$build" = yes ]; then
    "$root/scripts/install.sh"
fi
[ -x "$app/Contents/MacOS/Freefall" ] && [ -x "$root/.venv/bin/python" ] || {
    echo "Missing source build. Run scripts/setup-claude.sh without --connect-only." >&2
    exit 1
}
"$root/.venv/bin/python" -I "$root/scripts/check-claude.py"
if [ "$registered" = no ]; then
    claude mcp add --scope local freefall -- "$launcher"
fi
claude mcp get freefall
if [ "$launch" = yes ]; then
    open "$app"
fi
echo "Open Claude Code in $PWD. Reconnect freefall in /mcp or restart Claude Code."
echo "Call freefall_connection before using the screen. Finish consent and permissions in Freefall."
