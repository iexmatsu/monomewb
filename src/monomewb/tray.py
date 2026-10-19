"""monomewb 系统托盘应用（Windows tray，取代手动双击 BAT 脚本）。

把 daemon 包装成 Windows 系统托盘程序：
- 运行后最小化到右下角托盘，显示 monome 网格图标（无控制台窗口）。
- 右键菜单：grid / arc 连接状态、启动 Daemon / 停止 Daemon / 退出程序。
- 图标颜色直观反映 daemon 状态（亮绿=运行中，灰=已停止），tooltip 显示状态与设备。
- 菜单项按状态禁用：运行中禁「启动」，已停止禁「停止」。

设备状态来源（v2.19）：daemon 每 5 秒把 grid/arc 的连接信息写到
`~/.workbuddy/monomewb-devices.json`，托盘读取它来显示。
两个进程拿不到对方内存里的对象，用文件通信最省事；`updated` 时间戳
超过 12 秒没更新就视为过期（daemon 卡死或已退出）。

用法：
    python -m monomewb.tray            # 前台跑（调试用，Ctrl+C 退出）
    pythonw -m monomewb.tray           # 无窗口跑（推荐，直接进托盘）

依赖：pystray + pillow（已装入 monomewb venv）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

import pystray
from PIL import Image, ImageDraw

APP_NAME = "monomewb"
# Windows：启动 daemon 子进程时不弹控制台黑窗
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 设备状态文件（daemon 写、托盘读）
DEVICES_PATH = os.environ.get(
    "MONOMEWB_DEVICES_PATH",
    os.path.expanduser("~/.workbuddy/monomewb-devices.json"),
)
# 超过这个秒数没更新，就认为 daemon 不再存活（daemon 每 5 秒写一次）
DEVICES_STALE_SEC = 12.0

# daemon 子进程（tray 控制其启动/停止）
_proc: subprocess.Popen | None = None
_lock = threading.Lock()


def _is_running() -> bool:
    """daemon 子进程是否存活。"""
    with _lock:
        return _proc is not None and _proc.poll() is None


def _read_devices() -> dict | None:
    """读取 daemon 发布的设备状态；文件缺失或过期返回 None。"""
    try:
        with open(DEVICES_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:  # noqa: BLE001 - 无文件 / 半截内容都当作无状态
        return None
    try:
        if time.time() - float(data.get("updated") or 0) > DEVICES_STALE_SEC:
            return None
    except (TypeError, ValueError):
        return None
    return data


def _device_label(kind: str) -> str:
    """生成菜单里的设备状态行，如 `grid   monome 128  ✓`。"""
    data = _read_devices()
    if data is None:
        return f"{kind}   —（daemon 未运行）"
    info = data.get(kind)
    if not info:
        return f"{kind}   未连接  ✗"
    name = info.get("type") or info.get("id") or "已连接"
    port = info.get("port")
    return f"{kind}   {name}  ✓" + (f"  :{port}" if port else "")


def _make_icon(running: bool, degraded: bool = False) -> Image.Image:
    """生成托盘图标：4x2 的 monome 网格简化图案。

    - 运行中且设备齐全：亮绿
    - 运行中但有设备没连上：琥珀色（一眼看出「daemon 活着但硬件掉了」）
    - 已停止：灰色
    """
    W = H = 64
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if not running:
        color = (110, 110, 110, 255)  # 灰
    elif degraded:
        color = (251, 191, 36, 255)   # 琥珀
    else:
        color = (52, 211, 153, 255)   # 绿
    cols, rows, pad, gap = 4, 2, 10, 6
    cw = (W - pad * 2 - gap * (cols - 1)) // cols
    ch = (H - pad * 2 - gap * (rows - 1)) // rows
    for r in range(rows):
        for c in range(cols):
            x0 = pad + c * (cw + gap)
            y0 = pad + r * (ch + gap)
            d.rounded_rectangle((x0, y0, x0 + cw, y0 + ch), radius=3, fill=color)
    return img


def _is_degraded() -> bool:
    """daemon 在跑，但 grid 或 arc 至少有一个没连上。"""
    data = _read_devices()
    if data is None:
        return False
    return not data.get("grid") or not data.get("arc")


def _title() -> str:
    """tooltip 文本：优先显示设备连接情况（daemon 每 5 秒发布一次）。"""
    data = _read_devices()
    if data is None:
        return f"{APP_NAME} Daemon - {'运行中' if _is_running() else '已停止'}"
    grid = "grid ✓" if data.get("grid") else "grid ✗"
    arc = "arc ✓" if data.get("arc") else "arc ✗"
    return f"{APP_NAME} - {grid}   {arc}"


def _start() -> None:
    """启动 daemon 子进程（幂等：已在运行则跳过）。"""
    global _proc
    with _lock:
        if _proc is not None and _proc.poll() is None:
            return
        _proc = subprocess.Popen(
            [sys.executable, "-u", "-m", "monomewb.daemon"],
            creationflags=_NO_WINDOW,
        )


def _stop() -> None:
    """停止 daemon 子进程（先 terminate，超时则 kill）。"""
    global _proc
    with _lock:
        if _proc is not None and _proc.poll() is None:
            _proc.terminate()
            try:
                _proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                _proc.kill()
        _proc = None


def main() -> None:
    icon = pystray.Icon(
        APP_NAME,
        _make_icon(_is_running(), _is_degraded()),
        _title(),
        pystray.Menu(
            # 设备状态（信息行，不可点击；文本每次展开菜单时重新求值）
            pystray.MenuItem(lambda item: _device_label("grid"), None, enabled=False),
            pystray.MenuItem(lambda item: _device_label("arc"), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "启动 Daemon",
                lambda icon, item: _start(),
                enabled=lambda item: not _is_running(),
            ),
            pystray.MenuItem(
                "停止 Daemon",
                lambda icon, item: _stop(),
                enabled=lambda item: _is_running(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出程序", lambda icon, item: icon.stop()),
        ),
    )

    def refresher() -> None:
        """后台线程：每 1.5s 刷新图标/tooltip/菜单（含 daemon 意外退出的情况）。"""
        while True:
            time.sleep(1.5)
            try:
                icon.icon = _make_icon(_is_running(), _is_degraded())
                icon.title = _title()
                icon.update_menu()
            except Exception:  # noqa: BLE001 - icon 已停止则退出刷新
                break

    threading.Thread(target=refresher, daemon=True).start()

    # 启动托盘即自动拉起 daemon（取代原来手动双击 BAT 启动 daemon 的步骤）；
    # 用户仍可通过菜单「停止 Daemon」手动停掉。
    _start()

    try:
        icon.run()
    finally:
        _stop()  # 退出托盘前确保 daemon 被停止


if __name__ == "__main__":
    main()
