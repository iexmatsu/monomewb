#!/bin/bash
# start_workbuddy_normal.command (macOS) - relaunch WorkBuddy WITHOUT the CDP
# debugging port (normal mode). Grid status display still works; key actions
# (switch/stop/voice/send) degrade gracefully.
APP_NAME="WorkBuddy"
echo "Closing WorkBuddy..."
pkill -x "$APP_NAME" >/dev/null 2>&1
sleep 2
open -a "$APP_NAME"
echo "[OK] WorkBuddy restarted in normal mode (no CDP)."
