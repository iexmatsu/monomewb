#!/bin/bash
# uninstall_workbuddy_cdp_autostart_mac.sh - remove the WorkBuddy CDP login agent.
set -euo pipefail

LABEL="com.workbuddy.cdp"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
if [ -f "$PLIST" ]; then
  rm "$PLIST"
  echo "[OK] removed $PLIST"
else
  echo "[INFO] no LaunchAgent installed ($PLIST not found)"
fi
