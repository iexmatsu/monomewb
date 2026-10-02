"""模拟器：不接真机，把 GridState 渲染成可视化输出。

- 终端 ANSI：用 ▓ 字符 + 灰度亮度，直观看到 16×8 帧。
- HTML：生成可刷新的网格页（便于观察动态进度）。

MVP 阶段仅做静态/演示渲染；后续接 serialosc 后，此模块与真机输出同源。
"""
from __future__ import annotations

from .model import Task, TaskState
from .grid import GridState

# 亮度 -> 终端字符（低→高）
_ANSI_BLOCK = " .:*#"
_ANSI_LEVELS = 5  # 把 0..15 映射到 0..4 档


def _ansi_char(level: int) -> str:
    if level <= 0:
        return "·"
    idx = min(_ANSI_LEVELS - 1, int(level / 16 * _ANSI_LEVELS))
    return _ANSI_BLOCK[idx]


def render_ascii(grid: GridState, labels: list[str] | None = None) -> str:
    """返回终端文本可视化，每行前可选标注任务名。"""
    lines: list[str] = []
    for y in range(8):
        row = grid.levels[y]
        body = "".join(_ansi_char(v) for v in row)
        label = (labels[y] if labels and y < len(labels) else "").ljust(8)
        lines.append(f"{label} |{body}|")
    return "\n".join(lines)


def render_html(grid: GridState, labels: list[str] | None = None) -> str:
    """返回一个自包含 HTML 字符串，用灰度方块展示 16×8 帧。"""
    cells = []
    for y in range(8):
        for x in range(16):
            v = grid.levels[y][x]
            # 亮度 0..15 -> 灰度 0..255
            g = int(v / 15 * 255)
            color = f"rgb({g},{g},{g})"
            cells.append(f'<div style="background:{color};width:28px;height:28px;"></div>')
    grid_html = "".join(cells)
    label_col = ""
    if labels:
        label_col = "<div style='display:grid;grid-template-rows:repeat(8,28px);gap:2px;margin-right:8px;'>" + "".join(
            f"<div style='font:12px sans-serif;line-height:28px;'>{labels[y] if y < len(labels) else ''}</div>"
            for y in range(8)
        ) + "</div>"
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><title>monomewb simulator</title></head>"
        "<body style='background:#111;color:#eee;font-family:sans-serif;'>"
        f"<div style='display:flex;align-items:flex-start;'>{label_col}"
        "<div style='display:grid;grid-template-columns:repeat(16,28px);grid-template-rows:repeat(8,28px);gap:2px;background:#222;padding:6px;'>"
        f"{grid_html}</div></div></body></html>"
    )


def demo() -> None:
    """一个演示：展示 5 个任务不同状态下的渲染。"""
    tasks = [
        Task(id="1", label="VO整理", progress=3, state=TaskState.DONE),
        Task(id="2", label="Wiki导入", progress=2, state=TaskState.WORKING),
        Task(id="3", label="模组整理", progress=1, state=TaskState.BLOCKED),
        Task(id="4", label="角色配音", progress=1, state=TaskState.THINKING),
        Task(id="5", label="待办清单", progress=0, state=TaskState.QUEUED),
    ]
    grid = GridState()
    grid.render(tasks)
    labels = [t.label for t in tasks]
    print(render_ascii(grid, labels))
    print("\n亮度档位: ·(0) 空格 . : * #(最亮)")


if __name__ == "__main__":
    demo()
