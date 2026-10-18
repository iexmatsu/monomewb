#!/bin/bash
# uninstall_tray_autostart_mac.sh - remove the monomewb tray LaunchAgent.
set -euo pipefail

LABEL="com.monomewb.tray"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
if [ -f "$PLIST" ]; then
  rm "$PLIST"
  echo "[OK] removed $PLIST"
else
  echo "[INFO] no LaunchAgent installed ($PLIST not found)"
fi
