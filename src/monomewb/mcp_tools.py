"""MCP 工具函数（纯逻辑，契约见 SPEC.md 第 6.3 章）。

这些函数共享一个 TaskRegistry，把领域操作暴露为可被 MCP server 调用的函数。
与硬件/MCP 传输解耦，便于单元测试。
"""
from __future__ import annotations

import json

from .model import TaskState
from .registry import TaskRegistry
from .grid import assign_cols

# 状态字符串 -> TaskState 枚举
_STATE_STRINGS = {
    "queued": TaskState.QUEUED,
    "thinking": TaskState.THINKING,
    "working": TaskState.WORKING,
    "blocked": TaskState.BLOCKED,
    "done": TaskState.DONE,
    "error": TaskState.ERROR,
}


def _state_from_string(s: str) -> TaskState:
    try:
        return _STATE_STRINGS[s.strip().lower()]
    except KeyError:
        raise ValueError(
            f"unknown state {s!r}; expected one of {list(_STATE_STRINGS)}"
        )


def register_task(reg: TaskRegistry, label: str, workspace: str = "default") -> str:
    """登记一个新任务，返回包含 id 与列号的文本。"""
    task = reg.register(label, workspace=workspace)
    # 用 assign_cols 计算竖条布局后的真实 grid 列号（而非 registry 内部索引）
    col = next(c for t, c in assign_cols(reg.list_tasks()) if t.id == task.id)
    return json.dumps(
        {"id": task.id, "col": col, "label": task.label,
         "workspace": task.workspace}
    )


def update_task_progress(
    reg: TaskRegistry, id: str, progress: int, state: str | None = None
) -> str:
    """更新任务进度（可选同时改状态），返回任务快照。"""
    st = _state_from_string(state) if state is not None else None
    task = reg.update_progress(id, progress, st)
    return json.dumps(
        {"id": task.id, "label": task.label, "progress": task.progress,
         "state": task.state.value, "workspace": task.workspace}
    )


def list_tasks(reg: TaskRegistry) -> str:
    """返回当前全部任务的 JSON 列表。"""
    data = [
        {"id": t.id, "label": t.label, "progress": t.progress,
         "state": t.state.value, "workspace": t.workspace}
        for t in reg.list_tasks()
    ]
    return json.dumps(data)


def approve_task(reg: TaskRegistry, id: str) -> str:
    """把 BLOCKED 任务 transition 到 THINKING（审批通过）。"""
    task = reg.get(id)
    task.transition(TaskState.THINKING)
    return json.dumps(
        {"id": task.id, "label": task.label, "state": task.state.value,
         "workspace": task.workspace}
    )
