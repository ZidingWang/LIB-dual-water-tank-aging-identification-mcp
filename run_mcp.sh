#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
    echo "[dual-water-tank-mcp] Python 3.10 or newer is required." >&2
    exit 1
  fi
  echo "[dual-water-tank-mcp] First run: creating local Python environment..." >&2
  python3 -m venv .venv
fi

if [ ! -f ".venv/.dual_water_tank_installed" ]; then
  echo "[dual-water-tank-mcp] First run: installing dependencies..." >&2
  .venv/bin/python -m pip install -r requirements.txt >/dev/null
  echo installed > .venv/.dual_water_tank_installed
fi

exec .venv/bin/python -m dual_water_tank_mcp.server
