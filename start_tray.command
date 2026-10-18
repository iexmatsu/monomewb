#!/bin/bash
# start_tray.command - macOS entry: start monomewb tray (menu bar) app.
# Double-clickable from Finder. Auto-starts the daemon inside the tray.
cd "$(dirname "$0")"
PY=".venv/bin/python"
if [ ! -f "$PY" ]; then
  echo "[ERROR] venv python not found: $PY"
  echo "Run first:  uv sync --extra dev"
  read -r -p "Press Enter to close..."
  exit 1
fi
exec "$PY" -m monomewb.tray
