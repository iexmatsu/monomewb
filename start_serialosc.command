#!/bin/bash
# start_serialosc.command - 手动启动 serialosc（当 brew services 的 LaunchAgent 坏掉时用）
#
# 双击运行；关掉这个终端窗口就等于停掉 serialosc。
# 想恢复开机自启，在终端执行：brew services start serialosc
set -uo pipefail

SERIALOSCD="/opt/homebrew/opt/serialosc/bin/serialoscd"

if [ ! -x "$SERIALOSCD" ]; then
  echo "[ERROR] 找不到 serialoscd: $SERIALOSCD"
  echo "        需要先安装: brew install serialosc"
  read -r -p "按回车关闭..." _
  exit 1
fi

echo "启动 serialosc…（这个窗口别关，关掉设备就断了）"
echo

exec "$SERIALOSCD"
