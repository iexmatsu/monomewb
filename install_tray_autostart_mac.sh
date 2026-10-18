#!/bin/bash
# install_tray_autostart_mac.sh - register monomewb tray as a macOS LaunchAgent
# (auto-start on login). Uninstall: bash uninstall_tray_autostart_mac.sh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$PROJECT_DIR/.venv/bin/python"

if [ ! -f "$PY" ]; then
  echo "[ERROR] venv python not found: $PY"
  echo "Run first:  uv sync --extra dev"
  exit 1
fi

LABEL="com.monomewb.tray"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/monomewb-tray.log"
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"

# NOTE: 不设 WorkingDirectory、日志放 ~/Library/Logs——launchd 对外置卷
# （/Volumes/...，尤其路径含空格）chdir/建日志文件可能直接 EX_CONFIG 拒启。
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PY</string>
    <string>-m</string>
    <string>monomewb.tray</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <!-- v2.15: 后台 LaunchAgent 默认 QoS 低，内核会把 time.sleep 的定时器合并到
       ~100ms 精度（实测 30fps 掉到 10.9fps，水波纹一卡一卡）。
       ProcessType=Interactive 让 launchd 以用户交互优先级启动并解除该限制。 -->
  <key>ProcessType</key>
  <string>Interactive</string>
  <key>KeepAlive</key>
  <false/>
  <key>StandardOutPath</key>
  <string>$LOG</string>
  <key>StandardErrorPath</key>
  <string>$LOG</string>
</dict>
</plist>
EOF

# (re)load the agent for the current GUI session
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo "[OK] LaunchAgent installed and started: $PLIST"
echo "     Tray will auto-start on login. Logs: $LOG"
