#!/bin/bash
# start_daemon.command - macOS: start monomewb daemon in foreground (manual mode).
# Prefer start_tray.command for daily use; this is the fallback/manual entry.
cd "$(dirname "$0")"
PY=".venv/bin/python"
if [ ! -f "$PY" ]; then
  echo "[ERROR] venv python not found: $PY"
  echo "Run first:  uv sync --extra dev"
  read -r -p "Press Enter to close..."
  exit 1
fi
exec "$PY" -u -m monomewb.daemon
