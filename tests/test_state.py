"""状态文件同步层测试（契约见 SPEC.md 第 7.2 章）。"""
from __future__ import annotations

import json
import os

import pytest

from monomewb.model import Task, TaskState
from monomewb.state import (
    StateFile,
    tasks_to_state,
    state_to_tasks,
    StateStore,
)


# ---------- 序列化 / 反序列化 ----------

def test_tasks_to_state_shape():
    tasks = [
        Task(id="t0", label="VO整理", progress=3, state=TaskState.DONE, workspace="vo库"),
        Task(id="t1", label="模组整理", progress=2, state=TaskState.WORKING, workspace="vo库"),
    ]
    state = tasks_to_state(tasks)
    assert state["version"] == 1
    assert len(state["tasks"]) == 2
    t0 = state["tasks"][0]
    assert t0 == {"id": "t0", "label": "VO整理", "progress": 3,
                  "state": "done", "workspace": "vo库",
                  "priority": 0, "paused": False, "idle_since": None,
                  "selected": False}


def test_state_to_tasks_roundtrip():
    tasks = [
        Task(id="t0", label="VO整理", progress=3, state=TaskState.DONE),
        Task(id="t1", label="模组整理", progress=2, state=TaskState.BLOCKED),
    ]
    state = tasks_to_state(tasks)
    restored = state_to_tasks(state)
    assert [t.id for t in restored] == ["t0", "t1"]
    assert restored[0].progress == 3
    assert restored[0].state is TaskState.DONE
    assert restored[1].state is TaskState.BLOCKED
    assert restored[1].label == "模组整理"


def test_state_to_tasks_empty():
    restored = state_to_tasks({"version": 1, "tasks": []})
    assert restored == []


def test_state_roundtrip_preserves_priority_and_paused():
    tasks = [
        Task(id="t0", label="a", progress=2, state=TaskState.WORKING,
             priority=3, paused=True),
    ]
    restored = state_to_tasks(tasks_to_state(tasks))
    assert restored[0].priority == 3
    assert restored[0].paused is True


def test_state_to_tasks_unknown_state_rejected():
    with pytest.raises(ValueError):
        state_to_tasks({"version": 1, "tasks": [
            {"id": "t0", "label": "x", "progress": 0, "state": "bogus"}
        ]})


# ---------- 原子写入 ----------

def test_state_file_write_and_read(tmp_path):
    p = tmp_path / "state.json"
    sf = StateFile(str(p))
    tasks = [Task(id="t0", label="a", progress=2, state=TaskState.WORKING)]
    sf.write(tasks)

    assert p.exists()
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["tasks"][0]["id"] == "t0"

    restored = sf.read()
    assert restored[0].id == "t0"
    assert restored[0].progress == 2


def test_state_file_write_is_atomic_no_tmp_left(tmp_path):
    p = tmp_path / "state.json"
    sf = StateFile(str(p))
    sf.write([Task(id="t0", label="a", progress=0, state=TaskState.QUEUED)])
    # 临时文件应已通过 os.replace 清理
    leftovers = [f for f in os.listdir(tmp_path) if f != "state.json"]
    assert leftovers == []


def test_state_file_read_missing_returns_empty(tmp_path):
    p = tmp_path / "does_not_exist.json"
    sf = StateFile(str(p))
    assert sf.read() == []


def test_state_file_read_corrupt_returns_empty(tmp_path):
    p = tmp_path / "state.json"
    p.write_text("not json {{{", encoding="utf-8")
    sf = StateFile(str(p))
    assert sf.read() == []


# ---------- StateStore（带 hash 变更检测） ----------

def test_store_hash_changed_detection(tmp_path):
    p = tmp_path / "state.json"
    store = StateStore(str(p))

    # MCP 侧通过 StateFile 写入
    StateFile(str(p)).write(
        [Task(id="t0", label="a", progress=1, state=TaskState.THINKING)]
    )
    assert store.poll() is True   # 首次读到变更
    h1 = store.last_hash
    assert h1 is not None

    # 未变更 -> unchanged
    assert store.poll() is False

    # 变更 -> changed
    StateFile(str(p)).write(
        [Task(id="t0", label="a", progress=2, state=TaskState.WORKING)]
    )
    assert store.poll() is True


def test_store_poll_loads_tasks(tmp_path):
    p = tmp_path / "state.json"
    store = StateStore(str(p))
    StateFile(str(p)).write(
        [Task(id="t0", label="a", progress=3, state=TaskState.WORKING)]
    )
    store.poll()
    tasks = store.tasks
    assert len(tasks) == 1
    assert tasks[0].progress == 3


def test_store_poll_missing_file(tmp_path):
    p = tmp_path / "nope.json"
    store = StateStore(str(p))
    # 文件不存在，首次 poll 应返回 False 且 tasks 为空
    assert store.poll() is False
    assert store.tasks == []


# ---------- 防御性去重与体积护栏 ----------
# 回归：2026-10-02 状态文件指数膨胀到 3.3GB，读方（daemon 10Hz 轮询、
# 每次工具调用的 hook 进程）全量解析导致内存溢出。

def test_tasks_to_state_dedupes_by_id():
    tasks = [
        Task(id="t0", label="a", progress=2, state=TaskState.WORKING),
        Task(id="t0", label="b", progress=1, state=TaskState.WORKING),
    ]
    state = tasks_to_state(tasks)
    assert len(state["tasks"]) == 1
    assert state["tasks"][0]["label"] == "a"  # 保留首次出现


def test_state_to_tasks_dedupes_by_id():
    raw = {"version": 1, "tasks": [
        {"id": "t0", "label": "a", "progress": 0, "state": "queued"},
        {"id": "t0", "label": "a", "progress": 0, "state": "queued"},
    ]}
    restored = state_to_tasks(raw)
    assert len(restored) == 1


def test_state_file_read_oversized_returns_empty(tmp_path):
    from monomewb.state import MAX_STATE_BYTES
    p = tmp_path / "state.json"
    # 超过 MAX_STATE_BYTES 的文件视为损坏，拒绝解析（防 OOM）
    with open(p, "w", encoding="utf-8") as f:
        f.write(" " * (MAX_STATE_BYTES + 1))
    sf = StateFile(str(p))
    assert sf.read() == []


def test_store_poll_skips_oversized_file(tmp_path):
    from monomewb.state import MAX_STATE_BYTES
    p = tmp_path / "state.json"
    with open(p, "w", encoding="utf-8") as f:
        f.write(" " * (MAX_STATE_BYTES + 1))
    store = StateStore(str(p))
    assert store.poll() is False
    assert store.tasks == []


def test_idle_since_roundtrip():
    """idle_since 能序列化并反序列化回来（宽限期状态需要跨进程持久化）。"""
    t = Task(id="t0", label="a", progress=0, state=TaskState.QUEUED, idle_since=1700000000.5)
    raw = tasks_to_state([t])["tasks"][0]
    assert raw["idle_since"] == 1700000000.5
    back = state_to_tasks({"version": 1, "tasks": [raw]})[0]
    assert back.idle_since == 1700000000.5


def test_idle_since_missing_defaults_none():
    """旧状态文件没有 idle_since 字段时，反序列化为 None（向后兼容）。"""
    raw = {"id": "t0", "label": "a", "progress": 0, "state": "queued",
           "workspace": "w", "priority": 0, "paused": False}
    back = state_to_tasks({"version": 1, "tasks": [raw]})[0]
    assert back.idle_since is None


# ---------- selected 字段（v2.12，SPEC 3.6）----------

def test_selected_roundtrip():
    # 选中标记必须落盘并能读回（否则 daemon 每轮重读会被清掉）
    tasks = [
        Task(id="hook:a", label="A", progress=0, state=TaskState.QUEUED, selected=True),
        Task(id="hook:b", label="B", progress=0, state=TaskState.QUEUED),
    ]
    state = tasks_to_state(tasks)
    assert state["tasks"][0]["selected"] is True
    assert state["tasks"][1]["selected"] is False
    restored = state_to_tasks(state)
    assert [t.selected for t in restored] == [True, False]


def test_selected_missing_in_legacy_state_defaults_false():
    # 旧状态文件没有 selected 字段 → 安全降级为 False，不抛异常
    legacy = {"version": 1, "tasks": [
        {"id": "t0", "label": "旧任务", "progress": 0, "state": "queued"},
    ]}
    restored = state_to_tasks(legacy)
    assert restored[0].selected is False
