"""按键交互层（竖条布局，契约见 SPEC.md 第 5 章）。

- KeyEvent：结构化按键事件（x, y, state）。
- Action：交互动作（select / cancel / speak / voice / send / new）。
- InteractionMapper：把按键事件映射为动作（纯查询，不修改状态）。

竖条布局：x（列）选择任务，命令键在底部固定行：
  y=4 朗读、y=5 语音输入、y=6 停止、y=7 发送；y=0~3 状态区，其余行 select（切会话）。
空列（新建任务输入区）：y=5 语音、y=7 发送可用；y=4 朗读 / y=6 停止禁用；其余行新建。
"""
from __future__ import annotations

from dataclasses import dataclass

from .model import Task, TaskState
from .grid import assign_cols, WIDTH

GRID_WIDTH = 16
GRID_HEIGHT = 8


def to_cols(tasks: list[Task]) -> list[Task | None]:
    """把任务列表映射为 16 列视图（竖条布局），空列为 None。

    供 InteractionMapper.handle_key 使用：cols[i] 是第 i 列的任务。
    """
    cols: list[Task | None] = [None] * WIDTH
    for task, col in assign_cols(tasks):
        cols[col] = task
    return cols


def windowed(tasks: list[Task], offset: int) -> list[Task]:
    """横向滚动窗口视图（v2.2）：返回 tasks[offset:offset+16]。

    任务列表可超过 16 个，grid/巡航环一次只显示一个 16 列窗口；
    offset 由 arc ring 3 转动控制（WindowController）。渲染、按键映射、
    巡航环、ring 3 数据源必须统一走这个视图，保证亮灭与窗口一致。
    """
    if offset <= 0:
        return tasks[:WIDTH]
    return tasks[offset:offset + WIDTH]


@dataclass(frozen=True)
class KeyEvent:
    x: int
    y: int
    state: int  # 1=按下，0=释放

    def __post_init__(self):
        if not (0 <= self.x < GRID_WIDTH):
            raise ValueError(f"x out of range: {self.x}")
        if not (0 <= self.y < GRID_HEIGHT):
            raise ValueError(f"y out of range: {self.y}")
        if self.state not in (0, 1):
            raise ValueError(f"state must be 0 or 1, got {self.state}")

    @classmethod
    def from_osc_args(cls, args) -> "KeyEvent":
        """从 OSC 消息参数 [x, y, s] 构造。"""
        if len(args) < 3:
            raise ValueError(f"expected 3 args (x, y, s), got {len(args)}")
        x, y, s = args[0], args[1], args[2]
        return cls(x=int(x), y=int(y), state=int(s))


@dataclass(frozen=True)
class Action:
    kind: str  # "select" | "cancel" | "speak" | "voice" | "send" | "new"
    col: int


# 命令行（底部固定行，v0.19）：y=4 朗读、y=5 语音、y=6 停止、y=7 发送
ROW_SPEAK = 4
ROW_VOICE = 5
ROW_CANCEL = 6
ROW_SEND = 7


class InteractionMapper:
    """按键 → 动作映射。纯查询，不修改 Task 状态。

    handle_key 接收 `cols`：长度 16 的列表，cols[i] 是第 i 列的任务（或 None 表示空列）。
    行分区命令：y=7 发送、y=6 停止、y=5 语音、y=4 朗读；其余行 select（切会话）。
    空列 = 新建任务输入区：y=5 语音 / y=7 发送作用于新建区；y=4 / y=6 禁用；其余行 new。
    """

    def handle_key(
        self, cols: list[Task | None], event: KeyEvent
    ) -> Action | None:
        # 释放事件忽略
        if event.state == 0:
            return None
        # 越界忽略
        if event.x >= len(cols):
            return None
        task = cols[event.x]
        if task is None:
            # 空列 = 新建任务输入区（SPEC 5.6）：命令键映射到新建区的对应能力
            if event.y == ROW_VOICE:
                return Action(kind="voice", col=event.x)  # 语音输入（新建区）
            if event.y == ROW_SEND:
                return Action(kind="send", col=event.x)   # 发送新建区消息
            if event.y in (ROW_SPEAK, ROW_CANCEL):
                # 任务尚未创建，无回答可朗读、无 agent 可停止 → 禁用（忽略按键）
                return None
            # 其余行 → 打开/聚焦新建输入框
            return Action(kind="new", col=event.x)
        # 停止键（y=6）：终态任务忽略（已完成，无 agent 可停止）
        if not TaskState.is_terminal(task.state):
            if event.y == ROW_CANCEL:
                return Action(kind="cancel", col=event.x)
        # 朗读键（y=4）：对所有任务可用（含终态，仍可朗读其回答）
        if event.y == ROW_SPEAK:
            return Action(kind="speak", col=event.x)
        # 语音输入键（y=5）：对所有任务可用（CDP 点语音按钮，等价 Ctrl+D）
        if event.y == ROW_VOICE:
            return Action(kind="voice", col=event.x)
        # 发送键（y=7）：对所有任务可用（语音输入后直接发送消息）
        if event.y == ROW_SEND:
            return Action(kind="send", col=event.x)
        # 列级默认：select（切会话）
        return Action(kind="select", col=event.x)


# ---------- 幽灵按键过滤（v2.11，SPEC 7.9）----------

# 相邻事件到达间隔小于此值 → 视为同一串（人类最快连按也在 60ms 以上）
BURST_GAP_SEC = 0.025
# 一串里事件数达到此值 → 判为噪声/重放（25ms 内连按 3 次不可能发生）
BURST_MIN_EVENTS = 3
# 单帧（约 33ms）内事件数达到此值 → 整批判为噪声。
# 即便个别包的到达间隔被 drain 抖动拉大，人手也不可能 33ms 内按出 6 次。
BURST_FRAME_MIN_EVENTS = 6
# 同一 (x, y, state) 的最小重复间隔：更近的重复当作抖动
DEBOUNCE_SEC = 0.20


class KeyGate:
    """过滤 grid 的「幽灵按键」（SPEC 7.9）。

    三种异常各对应一层过滤：

    - ``burst``：串口噪声 / serialosc 事件重放在几十毫秒内涌入**成串**事件。
      单帧只取一条会把一串噪声摊到十几帧，看起来就是"人类快速连点"。
    - ``post_assert``：重发 `/sys/port` 后短时间窗内到达的事件——端口注册
      本身会触发 serialosc 重放积压，这一段必须静默。
    - ``debounce``：同一按键在极短时间内重复。

    `filter_batch` 是纯函数式用法（输入带到达时刻的事件列表，输出判定），
    便于单测；daemon 只需把一次 poll 到的事件批量喂进来。
    """

    def __init__(
        self,
        burst_gap: float = BURST_GAP_SEC,
        burst_min: int = BURST_MIN_EVENTS,
        burst_frame_min: int = BURST_FRAME_MIN_EVENTS,
        debounce: float = DEBOUNCE_SEC,
    ) -> None:
        self.burst_gap = burst_gap
        self.burst_min = burst_min
        self.burst_frame_min = burst_frame_min
        self.debounce = debounce
        self._silence_until = 0.0
        # 按键组合有限（16×8×2），不必担心无界增长
        self._last_pass: dict[tuple[int, int, int], float] = {}

    def silence_for(self, now: float, seconds: float) -> None:
        """now 之后 seconds 内丢弃所有事件（用于 /sys/port 重发后的静默窗）。"""
        self._silence_until = max(self._silence_until, now + seconds)

    def filter_batch(
        self, batch: list[tuple[float, KeyEvent]]
    ) -> list[tuple[KeyEvent, str]]:
        """对一批带到达时刻的事件做过滤，返回 [(事件, 丢弃原因)]。

        丢弃原因为空字符串表示**放行**；否则为 ``burst`` / ``post_assert``
        / ``debounce``。判定顺序：成串 → 静默窗 → 同键去抖。
        """
        n = len(batch)
        reasons: list[str] = [""] * n

        # 0. 单帧总量兜底：一帧内 6 条以上绝不可能是人类操作 → 整批丢弃
        if n >= self.burst_frame_min:
            return [(ev, "burst") for _t, ev in batch]

        # 1. 成串短路：把相邻间隔 < burst_gap 的事件连成一组，够长就整组丢弃
        i = 0
        while i < n:
            j = i + 1
            while j < n and batch[j][0] - batch[j - 1][0] < self.burst_gap:
                j += 1
            if j - i >= self.burst_min:
                for k in range(i, j):
                    reasons[k] = "burst"
            i = j

        # 2. 静默窗 + 3. 同键去抖
        for idx, (t, ev) in enumerate(batch):
            if reasons[idx]:
                continue
            if t < self._silence_until:
                reasons[idx] = "post_assert"
                continue
            key = (ev.x, ev.y, ev.state)
            last = self._last_pass.get(key)
            if last is not None and t - last < self.debounce:
                reasons[idx] = "debounce"
                continue
            self._last_pass[key] = t

        return [(ev, reasons[idx]) for idx, (_t, ev) in enumerate(batch)]
