#!/bin/bash
# start_arc_color.command - 启动 arc 4 颜色调节 GUI（本地静态服务 + Chrome）
# 双击运行；关闭终端窗口即停止服务。
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PAGE="arc_color_gui.html"

if [ ! -f "$DIR/$PAGE" ]; then
  echo "[ERROR] 找不到 $PAGE（应在 $DIR）"
  exit 1
fi

# 选一个空闲端口（默认 8787 起）
PORT=8787
while lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; do
  PORT=$((PORT + 1))
  [ "$PORT" -gt 8810 ] && { echo "[ERROR] 找不到空闲端口"; exit 1; }
done

PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then
  echo "[ERROR] 找不到 python3"
  exit 1
fi

echo "服务目录: $DIR"
echo "端口: $PORT"

"$PY" -m http.server "$PORT" --bind 127.0.0.1 --directory "$DIR" >/dev/null 2>&1 &
SERVER_PID=$!
cleanup() { kill "$SERVER_PID" 2>/dev/null; }
trap cleanup EXIT INT TERM

sleep 0.8
URL="http://127.0.0.1:$PORT/$PAGE"

# Web Serial 只在 Chrome / Edge 可用（Safari 不支持）
if [ -d "/Applications/Google Chrome.app" ]; then
  open -a "Google Chrome" "$URL"
elif [ -d "/Applications/Microsoft Edge.app" ]; then
  open -a "Microsoft Edge" "$URL"
elif [ -d "/Applications/Chromium.app" ]; then
  open -a "Chromium" "$URL"
else
  echo "[WARN] 没找到 Chrome / Edge，已用默认浏览器打开；Web Serial 可能不可用"
  open "$URL"
fi

echo
echo "GUI 地址: $URL"
echo "在本窗口按 Ctrl+C（或直接关闭）结束服务。"
wait "$SERVER_PID"
