#!/usr/bin/env bash
# Opens Job Finder, or runs one command, like ./start.sh daily or ./start.sh pipeline. ./start.sh --help lists them.
# The first run installs everything it needs inside this folder.
set -e
cd "$(dirname "$0")"
UV=$(command -v uv || echo .uv/bin/uv)
[ -x "$UV" ] || python3 -m pip install -q --target .uv uv || { echo "Install uv, then try again: https://docs.astral.sh/uv/getting-started/installation/"; exit 1; }
exec "$UV" run --frozen --quiet app.py "$@"
