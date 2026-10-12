"""session_sync 合并逻辑测试（SPEC.md 第 11.5 章）。"""
from __future__ import annotations

from monomewb.model import Task, TaskState
from monomewb.session_sync import merge_sessions


def _session(sid: str, title: str, running: bool = True, tag: str = "") -> dict:
    # running 默认 True：模拟「会话仍在运行」的常规情形，
    # 不触发 CDP 纠偏（running=False 会把卡死的 WORKING/THINKING 纠为 QUEUED）
    return {"id": sid, "title": title, "selected": False, "running": running, "tag": tag}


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


def test_cdp_correction_stuck_working_to_queued():
    # 用户在 WorkBuddy 结束任务后，hook 竞态（Stop 被迟到的 PostToolUse 覆盖）
    # 导致状态卡 WORKING 跑马灯；CDP 侧边栏无运行标记 → 纠为 QUEUED 水波
    existing = [Task(id="hook:a", label="会话A", progress=1, state=TaskState.WORKING)]
    merged, changed = merge_sessions(existing, [_session("a", "会话A", running=False)])
    t = next(x for x in merged if x.id == "hook:a")
    assert t.state is TaskState.QUEUED
    assert changed is True


def test_cdp_correction_stuck_thinking_to_queued():
    existing = [Task(id="hook:a", label="会话A", progress=0, state=TaskState.THINKING)]
    merged, changed = merge_sessions(existing, [_session("a", "会话A", running=False)])
    t = next(x for x in merged if x.id == "hook:a")
    assert t.state is TaskState.QUEUED
    assert changed is True


def test_cdp_correction_keeps_active_when_running():
    # 侧边栏有运行标记（旋转菊花）→ 不动 hook 推进的活跃状态
    for state in (TaskState.THINKING, TaskState.WORKING, TaskState.BLOCKED):
        existing = [Task(id="hook:a", label="会话A", progress=1, state=state)]
        merged, changed = merge_sessions(existing, [_session("a", "会话A", running=True)])
        t = next(x for x in merged if x.id == "hook:a")
        assert t.state is state
        assert changed is False


def test_cdp_tag_done_and_pending():
    # 「已完成」→ DONE 呼吸灯；「待确认」→ BLOCKED 慢闪
    existing = [
        Task(id="hook:a", label="A", progress=1, state=TaskState.WORKING),
        Task(id="hook:b", label="B", progress=1, state=TaskState.WORKING),
    ]
    sessions = [
        _session("a", "A", running=False, tag="已完成"),
        _session("b", "B", running=True, tag="待确认"),
    ]
    merged, changed = merge_sessions(existing, sessions)
    ta = next(x for x in merged if x.id == "hook:a")
    tb = next(x for x in merged if x.id == "hook:b")
    assert ta.state is TaskState.DONE
    assert tb.state is TaskState.BLOCKED
    assert changed is True


def test_cdp_correction_does_not_touch_terminal_or_queued():
    # 终态（DONE/ERROR）与空闲态不被纠偏影响
    for state in (TaskState.DONE, TaskState.ERROR, TaskState.QUEUED):
        existing = [Task(id="hook:a", label="A", progress=0, state=state)]
        merged, changed = merge_sessions(existing, [_session("a", "A", running=False)])
        t = next(x for x in merged if x.id == "hook:a")
        assert t.state is state
    assert len(merged) == 1


def test_merge_filters_empty_id_sessions():
    sessions = [_session("", "无id"), _session("a", "会话A")]
    merged, _ = merge_sessions([], sessions)
    assert [t.id for t in merged] == ["hook:a"]
