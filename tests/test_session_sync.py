"""session_sync 合并逻辑测试（SPEC.md 第 11.5 章）。"""
from __future__ import annotations

from monomewb.model import Task, TaskState
from monomewb.session_sync import merge_sessions


def _session(sid: str, title: str) -> dict:
    return {"id": sid, "title": title, "selected": False}


def test_merge_adds_new_sessions_as_queued():
    existing: list[Task] = []
    sessions = [_session("a", "会话A"), _session("b", "会话B")]
    merged, changed = merge_sessions(existing, sessions)
    assert changed is True
    ids = [t.id for t in merged]
    assert ids == ["hook:a", "hook:b"]
    # 新增会话占位为空闲 QUEUED
    assert all(t.state is TaskState.QUEUED for t in merged)
    assert merged[0].label == "会话A"


def test_merge_preserves_existing_session_state():
    existing = [
        Task(id="hook:a", label="会话A", progress=2,
             state=TaskState.WORKING, workspace="monome"),
    ]
    sessions = [_session("a", "会话A新标题")]
    merged, changed = merge_sessions(existing, sessions)
    # 保留已推进的 state/progress，不覆盖
    t = next(x for x in merged if x.id == "hook:a")
    assert t.state is TaskState.WORKING
    assert t.progress == 2
    assert t.workspace == "monome"


def test_merge_keeps_non_hook_tasks():
    existing = [
        Task(id="t0", label="VO整理", progress=3,
             state=TaskState.DONE, workspace="vo库"),
    ]
    sessions = [_session("a", "会话A")]
    merged, _ = merge_sessions(existing, sessions)
    ids = [t.id for t in merged]
    assert "t0" in ids  # MCP 任务保留
    assert "hook:a" in ids  # 会话任务追加


def test_merge_fills_empty_label():
    existing = [Task(id="hook:a", label="", progress=0, state=TaskState.QUEUED)]
    sessions = [_session("a", "有标题了")]
    merged, changed = merge_sessions(existing, sessions)
    t = next(x for x in merged if x.id == "hook:a")
    assert t.label == "有标题了"
    assert changed is True


def test_merge_no_change_when_identical():
    existing = [
        Task(id="hook:a", label="会话A", progress=0, state=TaskState.THINKING),
    ]
    sessions = [_session("a", "会话A")]
    merged, changed = merge_sessions(existing, sessions)
    # label 已存在且相同 → 无变化
    assert changed is False
    assert [t.id for t in merged] == ["hook:a"]


def test_merge_empty_sessions_keeps_existing():
    existing = [Task(id="hook:a", label="会话A", progress=0, state=TaskState.THINKING)]
    merged, changed = merge_sessions(existing, [])
    assert changed is False
    assert len(merged) == 1


def test_merge_filters_empty_id_sessions():
    sessions = [_session("", "无id"), _session("a", "会话A")]
    merged, _ = merge_sessions([], sessions)
    assert [t.id for t in merged] == ["hook:a"]
