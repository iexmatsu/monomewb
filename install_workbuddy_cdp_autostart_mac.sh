#!/bin/bash
# install_workbuddy_cdp_autostart_mac.sh - launch WorkBuddy in CDP mode at login
# (macOS LaunchAgent). Uninstall: bash uninstall_workbuddy_cdp_autostart_mac.sh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAUNCHER="$PROJECT_DIR/workbuddy_cdp_launch.sh"

if [ ! -f "$LAUNCHER" ]; then
  echo "[ERROR] launcher not found: $LAUNCHER"
  exit 1
fi

LABEL="com.workbuddy.cdp"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/workbuddy-cdp.log"
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"

# NOTE: 不设 WorkingDirectory、日志放 ~/Library/Logs——launchd 对外置卷
# （/Volumes/...，尤其路径含空格）可能直接 EX_CONFIG 拒启。
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$LAUNCHER</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <false/>
  <key>StandardOutPath</key>
  <string>$LOG</string>
  <key>StandardErrorPath</key>
  <string>$LOG</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo "[OK] LaunchAgent installed and started: $PLIST"
echo "     WorkBuddy will launch in CDP mode on login. Logs: $LOG"
