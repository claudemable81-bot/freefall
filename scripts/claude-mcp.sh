#!/bin/sh
# Absolute entry point for Claude Code, independent of its working directory.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd -P)
export FREEFALL_MCP_REQUIRE_APP=1
exec "$root/.venv/bin/python" -I -m freefall.cli mcp
