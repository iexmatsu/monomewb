#!/bin/bash
# workbuddy_cdp_launch.sh - non-interactive core: (re)start WorkBuddy with the
# CDP debugging port open. Safe to call from launchd (no prompts, no reads).
# Manual entry with verification: start_workbuddy_cdp.command
APP_NAME="WorkBuddy"
CDP_PORT=9222

if ! ls "/Applications/${APP_NAME}.app" >/dev/null 2>&1 && ! ls "$HOME/Applications/${APP_NAME}.app" >/dev/null 2>&1; then
  echo "[ERROR] ${APP_NAME}.app not found in /Applications or ~/Applications"
  exit 1
fi

# Kill a running instance first: `open -na` on an already-running Electron app
# does NOT apply new args (single-instance lock), so the CDP port would be lost.
pkill -x "$APP_NAME" >/dev/null 2>&1
sleep 2

open -na "$APP_NAME" --args --remote-debugging-port=$CDP_PORT
echo "[OK] WorkBuddy launched with --remote-debugging-port=$CDP_PORT"
