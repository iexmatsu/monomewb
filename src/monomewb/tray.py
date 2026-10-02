"""monomewb 系统托盘应用（Windows tray，取代手动双击 BAT 脚本）。

把 daemon 包装成 Windows 系统托盘程序：
- 运行后最小化到右下角托盘，显示 monome 网格图标（无控制台窗口）。
- 右键菜单：启动 Daemon / 停止 Daemon / 退出程序。
- 图标颜色直观反映 daemon 状态（亮绿=运行中，灰=已停止），tooltip 显示文字状态。
- 菜单项按状态禁用：运行中禁「启动」，已停止禁「停止」。

用法：
    python -m monomewb.tray            # 前台跑（调试用，Ctrl+C 退出）
    pythonw -m monomewb.tray           # 无窗口跑（推荐，直接进托盘）

依赖：pystray + pillow（已装入 monomewb venv）。
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time

import pystray
from PIL import Image, ImageDraw

APP_NAME = "monomewb"
# Windows：启动 daemon 子进程时不弹控制台黑窗
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# daemon 子进程（tray 控制其启动/停止）
_proc: subprocess.Popen | None = None
_lock = threading.Lock()


def _is_running() -> bool:
    """daemon 子进程是否存活。"""
    with _lock:
        return _proc is not None and _proc.poll() is None


def _make_icon(running: bool) -> Image.Image:
    """生成托盘图标：4x2 的 monome 网格简化图案，运行中亮绿、停止灰色。"""
    W = H = 64
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    color = (52, 211, 153, 255) if running else (110, 110, 110, 255)  # 绿/灰
    cols, rows, pad, gap = 4, 2, 10, 6
    cw = (W - pad * 2 - gap * (cols - 1)) // cols
    ch = (H - pad * 2 - gap * (rows - 1)) // rows
    for r in range(rows):
        for c in range(cols):
            x0 = pad + c * (cw + gap)
            y0 = pad + r * (ch + gap)
            d.rounded_rectangle((x0, y0, x0 + cw, y0 + ch), radius=3, fill=color)
    return img


def _title() -> str:
    return f"{APP_NAME} Daemon - {'运行中' if _is_running() else '已停止'}"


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
        _make_icon(False),
        _title(),
        pystray.Menu(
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
                icon.icon = _make_icon(_is_running())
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
