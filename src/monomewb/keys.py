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
