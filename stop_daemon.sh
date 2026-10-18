#!/bin/bash
# stop_daemon.sh - stop a manually started monomewb daemon (macOS/Linux).
# Tray users: use the tray menu "Stop Daemon" instead.
pkill -f "monomewb.daemon" && echo "[OK] daemon stopped" || echo "[INFO] no daemon running"
