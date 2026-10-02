"""任务注册表（契约见 SPEC.md 第 6.2 章）。

持有任务，自动生成 id，负责渲染到 GridState。纯逻辑，不依赖硬件/MCP。
竖条布局：全局最多 16 个任务（一列一个），不再按 workspace 分区限制数量。
"""
from __future__ import annotations

from .model import Task, TaskState
from .grid import GridState, MAX_TASKS

MAX_TASKS = MAX_TASKS  # 16


class TaskRegistry:
    def __init__(self) -> None:
        self._tasks: list[Task] = []
        self._counter = 0
        self._grid = GridState()

    def register(
        self,
        label: str,
        workspace: str = "default",
        progress: int = 0,
        state: TaskState = TaskState.QUEUED,
    ) -> Task:
        label = label.strip()
        if not label:
            raise ValueError("label must be a non-empty string")
        if not isinstance(workspace, str) or not workspace.strip():
            raise ValueError("workspace must be a non-empty string")
        # 全局最多 MAX_TASKS 个任务（竖条布局，一列一个）
        if len(self._tasks) >= MAX_TASKS:
            raise ValueError(f"registry already has {MAX_TASKS} tasks (max)")
        task = Task(
            id=f"t{self._counter}", label=label, progress=progress,
            state=state, workspace=workspace,
        )
        self._counter += 1
        self._tasks.append(task)
        return task

    def get(self, id: str) -> Task:
        for t in self._tasks:
            if t.id == id:
                return t
        raise KeyError(f"no task with id {id!r}")

    def update_progress(
        self,
        id: str,
        progress: int,
        state: TaskState | None = None,
    ) -> Task:
        task = self.get(id)
        # 先校验 progress 范围（复用 Task 的校验逻辑，通过构造临时值触发）
        if not isinstance(progress, int) or progress < 0 or progress > 3:
            raise ValueError(f"progress must be int in [0, 3], got {progress!r}")
        if state is not None:
            task.transition(state)
        task.progress = progress
        return task

    def list_tasks(self) -> list[Task]:
        return list(self._tasks)

    def snapshot(self) -> list[list[int]]:
        """渲染当前任务并返回 8×16 亮度矩阵（竖条布局）。"""
        self._grid.render(self._tasks)
        # 深拷贝，避免外部修改内部状态
        return [row[:] for row in self._grid.levels]
