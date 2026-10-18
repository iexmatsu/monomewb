#!/bin/bash
# ============================================================
#  start_workbuddy_cdp.command  (macOS)
#  Launch WorkBuddy with Chrome DevTools Protocol (CDP) port open,
#  so the monome grid can switch the focused session via CDP.
#
#  Usage:
#    - Run this script. WorkBuddy restarts with --remote-debugging-port=9222.
#    - After startup, verify:  http://127.0.0.1:9222/json
#  Restore normal startup (no CDP): run start_workbuddy_normal.command
#  Core logic lives in workbuddy_cdp_launch.sh (shared with login autostart).
# ============================================================

cd "$(dirname "$0")"
CDP_PORT=9222

echo
echo "============================================"
echo " Starting WorkBuddy with CDP port $CDP_PORT"
echo "============================================"
echo

echo "[1/2] (Re)launching WorkBuddy with remote debugging..."
if ! bash workbuddy_cdp_launch.sh; then
  read -r -p "Press Enter to close..."
  exit 1
fi

echo "[2/2] Waiting for CDP endpoint to come up..."
TRIES=0
while [ $TRIES -lt 20 ]; do
  sleep 1
  TRIES=$((TRIES + 1))
  if curl -sf --max-time 2 "http://127.0.0.1:$CDP_PORT/json" >/dev/null 2>&1; then
    echo
    echo "============================================"
    echo " CDP is UP at http://127.0.0.1:$CDP_PORT"
    echo "============================================"
    echo
    echo " Verify targets with:"
    echo "   http://127.0.0.1:$CDP_PORT/json"
    echo
    echo " NOTE: WorkBuddy now runs with debugging open."
    echo "       To go back to normal (no CDP), close WorkBuddy"
    echo "       and run  start_workbuddy_normal.command."
    echo
    read -r -p "Press Enter to close..."
    exit 0
  fi
done

echo
echo "[WARN] CDP endpoint did not respond within $TRIES seconds."
echo "       WorkBuddy may have started without the port, or it is"
echo "       slow to boot. Check manually:  http://127.0.0.1:$CDP_PORT/json"
echo
read -r -p "Press Enter to close..."
exit 1
