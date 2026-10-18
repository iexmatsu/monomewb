"""领域模型：TaskState / Task / InvalidTransitionError（契约见 SPEC.md 第 2 章）。"""
from __future__ import annotations

from enum import Enum


class InvalidTransitionError(Exception):
    """非法状态迁移时抛出。"""


class TaskState(Enum):
    QUEUED = "queued"
    THINKING = "thinking"
    WORKING = "working"
    BLOCKED = "blocked"
    DONE = "done"
    ERROR = "error"

    @classmethod
    def is_terminal(cls, state: "TaskState") -> bool:
        return state in (cls.DONE, cls.ERROR)


# 允许的状态迁移表：src -> 允许的 dst 集合
_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    TaskState.QUEUED: frozenset({TaskState.THINKING, TaskState.ERROR}),
    TaskState.THINKING: frozenset({
        TaskState.WORKING,
        TaskState.BLOCKED,
        TaskState.DONE,
        TaskState.ERROR,
        TaskState.QUEUED,
    }),
    TaskState.WORKING: frozenset({
        TaskState.THINKING,
        TaskState.BLOCKED,
        TaskState.DONE,
        TaskState.ERROR,
        TaskState.QUEUED,  # 回答结束 → 回到空闲（perlin noise）
    }),
    TaskState.BLOCKED: frozenset({
        TaskState.THINKING,
        TaskState.WORKING,
        TaskState.ERROR,
    }),
    TaskState.DONE: frozenset(),
    TaskState.ERROR: frozenset(),
}


class Task:
    """一个并行任务。progress 为 0–3 整数（竖条布局，进度条 3 格），state 为 TaskState。"""

    __slots__ = (
        "id", "label", "progress", "state", "workspace", "priority", "paused",
        "idle_since", "selected",
    )

    def __init__(
        self,
        id: str,
        label: str,
        progress: int,
        state: TaskState,
        workspace: str = "default",
        priority: int = 0,
        paused: bool = False,
        idle_since: float | None = None,
        selected: bool = False,
    ):
        if not isinstance(progress, int) or progress < 0 or progress > 3:
            raise ValueError(f"progress must be int in [0, 3], got {progress!r}")
        if not isinstance(workspace, str) or not workspace.strip():
            raise ValueError(f"workspace must be a non-empty string, got {workspace!r}")
        if not isinstance(priority, int):
            raise ValueError(f"priority must be int, got {priority!r}")
        self.id = id
        self.label = label
        self.progress = progress
        self.state = state
        self.workspace = workspace
        self.priority = priority
        self.paused = bool(paused)
        # 进入空闲（QUEUED）的时刻（epoch 秒）；None 表示非空闲/未记录。
        # 用于「空闲宽限期」判定：刚被 Stop/SessionStart 置空闲后的短暂窗口内，
        # 仍按 THINKING 渲染，避免上一轮迟到的 Stop 覆盖本轮刚写入的 THINKING。
        self.idle_since = idle_since
        # 是否为 WorkBuddy 侧边栏当前选中的会话（SPEC 3.6）。
        # 由 CDP 会话同步写入；渲染时该列状态区中间两格（y=1/y=2）恒亮。
        self.selected = bool(selected)

    def transition(self, dst: TaskState) -> None:
        """迁移到 dst；非法迁移抛 InvalidTransitionError。"""
        if dst is self.state:
            return  # 自迁移视为 no-op
        if dst not in _TRANSITIONS[self.state]:
            raise InvalidTransitionError(
                f"illegal transition: {self.state.value} -> {dst.value}"
            )
        self.state = dst

    def __repr__(self) -> str:
        return (
            f"Task(id={self.id!r}, label={self.label!r}, "
            f"progress={self.progress}, state={self.state.value}, "
            f"workspace={self.workspace!r})"
        )