"""状态文件同步层（契约见 SPEC.md 第 7.2 章）。

职责：
- 把 Task 列表序列化为 JSON 状态，写入文件（原子写）。
- 从状态文件反序列化回 Task 列表。
- StateStore 提供带 hash 变更检测的轮询读取，供 daemon 判断是否需要重渲染。

单写者原则：MCP 工具写任务状态，daemon 写按键审批回写；两者都走原子写。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile

from .model import Task, TaskState

STATE_VERSION = 1

# 状态文件正常只有几 KB（grid 只有 16 列，任务数极少）。
# 超过该阈值即视为已损坏（历史合并 bug 曾把文件膨胀到 GB 级），
# 读方拒绝解析——避免每次读取都分配数 GB 内存导致进程被打爆；
# 写方读到空后会用干净的小文件覆盖，实现自愈。
MAX_STATE_BYTES = 16 * 1024 * 1024

# 状态字符串 -> TaskState（与 mcp_tools 保持一致）
_STATE_STRINGS = {s.value: s for s in TaskState}


def _state_name(s: TaskState) -> str:
    return s.value


def _state_from_string(name: str) -> TaskState:
    try:
        return _STATE_STRINGS[name]
    except KeyError:
        raise ValueError(f"unknown state {name!r}")


def _opt_float(value: object) -> float | None:
    """把序列化值转成 float | None；缺失或非法一律返回 None（向后兼容旧文件）。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def tasks_to_state(tasks: list[Task]) -> dict:
    """把 Task 列表序列化为状态 dict。

    防御性去重：同一 id 只保留首次出现的任务。正常情况下 id 唯一；
    这里兜底，保证任何上游合并 bug 都不会把重复任务写进文件。
    """
    seen: set[str] = set()
    unique: list[Task] = []
    for t in tasks:
        if t.id in seen:
            continue
        seen.add(t.id)
        unique.append(t)
    return {
        "version": STATE_VERSION,
        "tasks": [
            {
                "id": t.id,
                "label": t.label,
                "progress": t.progress,
                "state": _state_name(t.state),
                "workspace": t.workspace,
                "priority": t.priority,
                "paused": t.paused,
                "idle_since": t.idle_since,
                "selected": t.selected,
            }
            for t in unique
        ],
    }


def state_to_tasks(state: dict) -> list[Task]:
    """从状态 dict 反序列化为 Task 列表（按 id 去重，保留首次出现）。"""
    raw_tasks = state.get("tasks", [])
    result: list[Task] = []
    seen: set[str] = set()
    for raw in raw_tasks:
        tid = str(raw["id"])
        if tid in seen:
            continue
        seen.add(tid)
        result.append(
            Task(
                id=tid,
                label=str(raw["label"]),
                progress=int(raw["progress"]),
                state=_state_from_string(str(raw["state"])),
                workspace=str(raw.get("workspace", "default")),
                priority=int(raw.get("priority", 0)),
                paused=bool(raw.get("paused", False)),
                idle_since=_opt_float(raw.get("idle_since")),
                # 缺字段的旧状态文件 → False（向后兼容，SPEC 3.6）
                selected=bool(raw.get("selected", False)),
            )
        )
    return result


class StateFile:
    """单个状态文件的读写（原子写）。"""

    def __init__(self, path: str):
        self.path = path

    def write(self, tasks: list[Task]) -> None:
        """原子写入：写临时文件后 os.replace。"""
        data = json.dumps(tasks_to_state(tasks), ensure_ascii=False, indent=2)
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d or ".", prefix=".state-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def read(self) -> list[Task]:
        """读取状态文件；不存在、过大（视为损坏）或解析失败返回空列表。"""
        if not os.path.exists(self.path):
            return []
        try:
            if os.path.getsize(self.path) > MAX_STATE_BYTES:
                return []  # 巨型文件必是损坏：拒绝解析，避免读方内存被打爆
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return state_to_tasks(data)
        except (json.JSONDecodeError, ValueError, KeyError, OSError):
            return []


class StateStore:
    """带 hash 变更检测的状态读取器，供 daemon 轮询。

    用法：
        store = StateStore(path)
        if store.poll():       # 返回 True 表示状态有变更，已加载到 store.tasks
            render(store.tasks)

    注意：StateStore 只负责「读」，写入由 MCP 工具走 StateFile.write()。
    """

    def __init__(self, path: str):
        self.path = path
        self.last_hash: str | None = None
        self.tasks: list[Task] = []

    def poll(self) -> bool:
        """读取文件，若有变更则加载并返回 True，否则 False。"""
        if not os.path.exists(self.path):
            # 文件被删/未创建：视为空状态；若当前非空则视为变更
            changed = bool(self.tasks)
            self.tasks = []
            if changed:
                self.last_hash = None
            return changed
        try:
            if os.path.getsize(self.path) > MAX_STATE_BYTES:
                # 巨型文件必是损坏：跳过本轮，等写方用干净文件覆盖后自愈。
                # 若不加这个保护，10Hz 轮询每次都全量读 GB 级文件，直接 OOM。
                return False
            raw = open(self.path, "r", encoding="utf-8").read()
        except OSError:
            return False
        h = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        if h == self.last_hash:
            return False
        self.last_hash = h
        self.tasks = StateFile(self.path).read()
        return True
