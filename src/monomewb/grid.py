"""16×8 帧缓冲与渲染器（竖条布局，契约见 SPEC.md 第 3 章）。

竖条布局：monome 128 的 16 列对应 16 个任务槽位，每个任务占一整列（8 格高）。
- y=0~3：状态区（4 点协同动画区分 6 种状态）
- y=4~7：命令键（朗读/取消）
"""
from __future__ import annotations

import math
import time

from .model import Task, TaskState

# 亮度常量
BASE_BRIGHT = 12
ALERT_BRIGHT = 15

# 各状态"状态区"的基准亮度（静态 render 时 4 点同亮度）
_STATUS_BRIGHT: dict[TaskState, int] = {
    TaskState.QUEUED: 3,       # 微弱（待命）
    TaskState.THINKING: 6,     # 中等（思考）
    TaskState.WORKING: 12,     # 亮（工作/回答）
    TaskState.BLOCKED: ALERT_BRIGHT,  # 最亮（等待审批）
    TaskState.DONE: ALERT_BRIGHT,     # 最亮（完成）
    TaskState.ERROR: 3,        # 与 QUEUED 一致（已停止 = 回到空闲水波，见 _ANIMATION 注释）
}

# 动画 kind：
#   static  4 点同亮度（lo）
#   noise   水波：正弦行波（主体，波在行/列间流动）+ 轻微 value noise 扰动
#   random  随机亮灭（电子管矩阵，快速）
#   marquee 正弦跑马灯（4 点依次亮，秩序感）
#   blink   方波闪烁（4 点同步）
#   breath  呼吸灯：4 点同步正弦起伏（顺畅缓慢）
# (kind, lo, hi, p)：p 含义因 kind 而异（noise=波速(周期/秒), random=帧率, marquee=周期秒, blink=频率Hz, breath=周期秒）
#
# 水波参数（次要状态，刻意低亮度 + 明显流动感）：
#   lo/hi 压到 1~4，弱于 THINKING(8) / WORKING(12) 与命令键底标(5~8)，避免视觉冲突；
#   p=1.1 表示每秒约 1.1 个波周期（旧值 0.25 时 1 秒只走 1/4 格，几乎静止）。
_ANIMATION: dict[TaskState, tuple[str, int, int, float]] = {
    TaskState.QUEUED: ("noise", 1, 4, 1.1),             # 水波（缓慢流动，次要状态）
    TaskState.THINKING: ("random", 0, 8, 6.0),          # 随机亮灭（思考感）
    TaskState.WORKING: ("marquee", 6, 12, 0.6),         # 跑马灯（秩序感）
    TaskState.BLOCKED: ("blink", 0, ALERT_BRIGHT, 1.0), # 慢闪（等待审批）
    # DONE 呼吸灯（v1.4）：4 点同步正弦起伏，周期 2.4s，亮度 4~15。
    # 范围宽 + 周期长 = 每帧步进小（30fps 下约 0.5 级/帧），肉眼无顿挫感。
    TaskState.DONE: ("breath", 4, ALERT_BRIGHT, 2.4),   # 呼吸（完成，顺畅缓慢）
    # ERROR 实际来源只有「用户主动按停止」（cancel → ERROR 终态），不是系统异常。
    # 主动停止不需要告警（v1.2 去掉 3Hz 快闪）——v1.3 按用户要求直接回到空闲水波：
    # 停止 = 回到待命，视觉与 QUEUED 完全一致；列仍在（可切会话/朗读/重新提问复活）。
    TaskState.ERROR: ("noise", 1, 4, 1.1),              # 水波（已停止 = 空闲）
}


def _hash1(n: int) -> float:
    """确定性伪随机 hash，返回 [0, 1)。用于随机亮灭（可复现的"随机"）。"""
    x = (n * 374761393 + 668265263) & 0x7FFFFFFF
    x = (x ^ (x >> 13)) * 1274126177
    x &= 0x7FFFFFFF
    return x / 0x7FFFFFFF


def _value_noise(x: float, y: float) -> float:
    """2D value noise，返回 [0, 1)。smoothstep 插值，用于水波。"""
    x0, y0 = math.floor(x), math.floor(y)
    fx, fy = x - x0, y - y0
    sx = fx * fx * (3.0 - 2.0 * fx)
    sy = fy * fy * (3.0 - 2.0 * fy)
    v00 = _hash1(x0 * 73856093 + y0 * 19349663)
    v10 = _hash1((x0 + 1) * 73856093 + y0 * 19349663)
    v01 = _hash1(x0 * 73856093 + (y0 + 1) * 19349663)
    v11 = _hash1((x0 + 1) * 73856093 + (y0 + 1) * 19349663)
    vx0 = v00 + (v10 - v00) * sx
    vx1 = v01 + (v11 - v01) * sx
    return vx0 + (vx1 - vx0) * sy


def status_brightness(state: TaskState, row: int, col: int, t: float) -> int:
    """返回状态区第 row 行（0–3）在列 col、时刻 t 的亮度（0–15 整数）。

    4 点协同动画，不同状态不同质感：
    - QUEUED   value noise 水波（缓慢随机，治愈）
    - THINKING 随机亮灭（电子管矩阵，快速）
    - WORKING  正弦跑马灯（4 点依次亮，秩序）
    - BLOCKED 方波慢闪（等待审批）；DONE 静态全亮；ERROR 水波（已停止，同 QUEUED）。

    纯函数（确定性，可测）。
    """
    kind, lo, hi, p = _ANIMATION[state]
    if kind == "static":
        return lo
    if kind == "noise":
        # 水波 = 正弦行波（主体）+ 轻微 value noise 扰动。
        # 行波：相邻行/列相位递进（row*0.22 / col*0.10），视觉上是"波在流动"；
        #       纯 noise 空间采样是静态的，时间上又慢，看起来像凝固的噪点而非水。
        # 扰动：保留水的随机感，避免正弦过于机械。
        wave = math.sin(2.0 * math.pi * (t * p - row * 0.22 - col * 0.10))
        n = _value_noise(col * 0.5 + row * 0.35, t * p * 0.5)
        v = (wave + 1.0) * 0.5 * 0.72 + n * 0.28
        return lo + round((hi - lo) * min(1.0, max(0.0, v)))
    if kind == "random":
        frame = int(t * p)
        r = _hash1(row * 97 + col * 31 + frame * 17)
        return hi if r > 0.45 else 0
    if kind == "marquee":
        phase = (t / p - row * 0.25) % 1.0
        v = math.sin(2.0 * math.pi * phase)
        return lo + round((hi - lo) * max(0.0, v))
    if kind == "breath":
        # 呼吸：4 点同步，正弦全摆（不过零截断），缓慢顺畅
        v = (math.sin(2.0 * math.pi * t / p) + 1.0) * 0.5
        return lo + round((hi - lo) * v)
    # blink
    if math.sin(2.0 * math.pi * p * t) >= 0:
        return hi
    return 0


WIDTH = 16
HEIGHT = 8
MAX_TASKS = 16  # 一列一个任务

# 布局行号
STATUS_ROWS = 4         # 状态区格数（y=0,1,2,3，4 点协同动画）
# 命令行（底部固定行，v0.19）：y=4 朗读、y=5 语音、y=6 停止、y=7 发送
ROW_SPEAK = 4
ROW_VOICE = 5
ROW_CANCEL = 6
ROW_SEND = 7
# 命令行常亮底标亮度（视觉标记）
_CMD_MARKERS: dict[int, int] = {
    ROW_SPEAK: 8,      # 朗读（最亮，最常用）
    ROW_VOICE: 5,      # 语音输入
    ROW_CANCEL: 6,     # 停止
    ROW_SEND: 7,       # 发送（常用，稍亮）
}
# 空列（新建任务输入区）底标：只画语音/发送（新建区可用），不画朗读/停止
# （任务尚未创建，这两个操作在新建区被禁用——按键直接忽略，LED 也不亮，避免误导）。
# 亮度刻意压到 2~3，弱于任务列的命令底标（5~8），表达"次要/待创建"的语义。
_NEW_COL_MARKERS: dict[int, int] = {
    ROW_VOICE: 2,      # 语音输入（新建区可用）
    ROW_SEND: 3,       # 发送（新建区可用）
}


# 选中列标记（v2.12，SPEC 3.6）：显示 WorkBuddy 侧边栏当前选中的会话在哪一列。
# 状态区中间两格恒亮满亮——位置标记必须稳定，不能参与动画（否则和水波/跑马灯混在一起）。
SELECT_BRIGHT = 15
SELECT_MARK_ROWS = (1, 2)

# 空闲宽限期（秒）：Stop/SessionStart 把「活跃状态」改为 QUEUED 后的一小段时间内，
# 渲染仍按 THINKING 处理。见 effective_state 的说明。
IDLE_GRACE = 1.5


def effective_state(task: Task, now: float | None = None) -> TaskState:
    """渲染用的有效状态（含空闲宽限期修正）。

    WorkBuddy 的 Stop 在「每一轮响应结束」就触发，且 hook 是并发短进程，
    上一轮的 Stop 可能迟到、覆盖掉本轮 UserPromptSubmit 刚写入的 THINKING，
    于是出现「任务还在跑（小菊花在转）但状态灯已是空闲水波」。为此，
    活跃→空闲的切换记下 idle_since，宽限期内保守地仍显示"处理中"(THINKING)；
    一旦有真实活跃事件（提问/工具调用）到达，idle_since 被清除，流转恢复正常。

    注意：now 必须是 epoch 秒（time.time()），不能用 daemon 的 monotonic 时间
    （hook_sync 与 daemon 是不同进程，monotonic 基准不同）。
    """
    if task.paused:
        return TaskState.QUEUED
    if task.state is TaskState.QUEUED and task.idle_since is not None:
        base = time.time() if now is None else now
        if 0.0 <= (base - task.idle_since) < IDLE_GRACE:
            return TaskState.THINKING
    return task.state


def assign_cols(tasks: list[Task]) -> list[tuple[Task, int]]:
    """把任务分配到 grid 列号（竖条布局）。

    规则（SPEC 2.3 竖条版，v0.17）：
    - 最多 16 个任务，按列 0–15 依次分配。
    - **按传入列表顺序**（= 状态文件顺序 = WorkBuddy 会话从上到下），
      不再按 priority 排序（priority 按钮已移除，避免列顺序跳变）。

    返回 [(task, col), ...]，col 为 0–15 整数。
    """
    assigned: list[tuple[Task, int]] = []
    for i, t in enumerate(tasks):
        if i >= MAX_TASKS:
            break
        assigned.append((t, i))
    return assigned


class GridState:
    """8×16 亮度帧缓冲。render 为纯函数（不修改传入 Task）。"""

    def __init__(self) -> None:
        self.levels: list[list[int]] = [
            [0] * WIDTH for _ in range(HEIGHT)
        ]

    def render(self, tasks: list[Task]) -> None:
        """把 tasks 渲染进 levels（纯静态，无动画）。"""
        self._render_impl(tasks, animate=False, t=0.0)

    def render_frame(self, tasks: list[Task], t: float) -> None:
        """把 tasks 渲染进 levels，并对"当前格"施加时间动画（SPEC 3.5）。"""
        self._render_impl(tasks, animate=True, t=t)

    def _render_impl(self, tasks: list[Task], animate: bool, t: float) -> None:
        # 清空上一帧
        for y in range(HEIGHT):
            for x in range(WIDTH):
                self.levels[y][x] = 0

        assigned = assign_cols(tasks)
        occupied = {col for _, col in assigned}

        for task, col in assigned:
            # 命令行常亮底标（y=4~7）
            for row, bright in _CMD_MARKERS.items():
                self.levels[row][col] = bright
            # 状态区（y=0~3）：4 点协同动画显示任务状态
            if animate:
                # 暂停态用 QUEUED 的微弱静态（弱提示"暂停中"）；
                # 空闲宽限期内把刚变空闲的任务仍按 THINKING 渲染（见 effective_state）。
                eff_state = effective_state(task)
                for row in range(STATUS_ROWS):
                    self.levels[row][col] = status_brightness(eff_state, row, col, t)
            else:
                for row in range(STATUS_ROWS):
                    self.levels[row][col] = _STATUS_BRIGHT[task.state]

            # 选中列标记（SPEC 3.6）：状态区中间两格恒亮覆盖，
            # 让「侧边栏现在选中的是哪个任务」在 grid 上一眼可辨。
            if task.selected:
                for row in SELECT_MARK_ROWS:
                    self.levels[row][col] = SELECT_BRIGHT

        # 空列 = 新建任务输入区：只画语音/发送底标（低亮度），朗读/停止不亮（禁用）
        for col in range(WIDTH):
            if col in occupied:
                continue
            for row, bright in _NEW_COL_MARKERS.items():
                self.levels[row][col] = bright
