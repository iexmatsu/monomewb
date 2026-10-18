"""session_sync 合并逻辑测试（SPEC.md 第 11.5 章）。"""
from __future__ import annotations

from monomewb.model import Task, TaskState
from monomewb.session_sync import merge_sessions, mark_selected


def _session(sid: str, title: str, running: bool = True, tag: str = "",
             unread: bool = False, selected: bool = False) -> dict:
    # running 默认 True：模拟「会话仍在运行」的常规情形，
    # 不触发 CDP 纠偏（running=False 会把卡死的 WORKING/THINKING 纠为 QUEUED）
    return {"id": sid, "title": title, "selected": selected, "running": running,
            "tag": tag, "unread": unread}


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


def test_cdp_unread_dot_marks_done_and_read_returns_to_queued():
    # 未读小绿点（_unreadDot_）= 任务正常完成且未查看 → DONE 呼吸灯；
    # 绿点消失（用户已查看）→ 回到 QUEUED 水波
    existing = [Task(id="hook:a", label="A", progress=1, state=TaskState.WORKING)]
    merged, changed = merge_sessions(
        existing, [_session("a", "A", running=False, unread=True)])
    ta = next(x for x in merged if x.id == "hook:a")
    assert ta.state is TaskState.DONE
    assert changed is True

    # 用户查看后绿点消失 → 回水波
    merged2, changed2 = merge_sessions(
        merged, [_session("a", "A", running=False, unread=False)])
    ta2 = next(x for x in merged2 if x.id == "hook:a")
    assert ta2.state is TaskState.QUEUED
    assert changed2 is True


def test_cdp_unread_does_not_override_running():
    # 正在运行（旋转菊花）时即使残留绿点也不动活跃状态
    existing = [Task(id="hook:a", label="A", progress=1, state=TaskState.WORKING)]
    merged, changed = merge_sessions(
        existing, [_session("a", "A", running=True, unread=True)])
    ta = next(x for x in merged if x.id == "hook:a")
    assert ta.state is TaskState.WORKING
    assert changed is False


def test_cdp_tag_pending_blocks():
    # 「待确认」标签 → BLOCKED 慢闪（等待审批）
    existing = [Task(id="hook:b", label="B", progress=1, state=TaskState.WORKING)]
    merged, changed = merge_sessions(
        existing, [_session("b", "B", running=False, tag="待确认")])
    tb = next(x for x in merged if x.id == "hook:b")
    assert tb.state is TaskState.BLOCKED
    assert changed is True


def test_cdp_correction_does_not_touch_terminal_or_queued():
    # ERROR 与空闲态不被纠偏影响
    # （DONE 不在此列：DONE 且绿点消失 = 已读，应回 QUEUED，见上用例）
    for state in (TaskState.ERROR, TaskState.QUEUED):
        existing = [Task(id="hook:a", label="A", progress=0, state=state)]
        merged, changed = merge_sessions(existing, [_session("a", "A", running=False)])
        t = next(x for x in merged if x.id == "hook:a")
        assert t.state is state
    assert len(merged) == 1


def test_merge_filters_empty_id_sessions():
    sessions = [_session("", "无id"), _session("a", "会话A")]
    merged, _ = merge_sessions([], sessions)
    assert [t.id for t in merged] == ["hook:a"]


# ---------- 选中标记（v2.12，SPEC 3.6）----------

def test_merge_syncs_selected_flag_from_cdp():
    existing = [
        Task(id="hook:a", label="A", progress=0, state=TaskState.QUEUED),
        Task(id="hook:b", label="B", progress=0, state=TaskState.QUEUED),
    ]
    sessions = [_session("a", "A"), _session("b", "B", selected=True)]
    merged, changed = merge_sessions(existing, sessions)
    assert changed is True
    assert [t.selected for t in merged] == [False, True]


def test_merge_selected_switch_alone_counts_as_changed():
    # 状态/标题都没变，只有选中项从 a 切到 b —— 也必须算 changed，
    # 否则不落盘，daemon 下一轮重读会把标记读回旧值。
    existing = [
        Task(id="hook:a", label="A", progress=0, state=TaskState.QUEUED, selected=True),
        Task(id="hook:b", label="B", progress=0, state=TaskState.QUEUED),
    ]
    sessions = [_session("a", "A"), _session("b", "B", selected=True)]
    merged, changed = merge_sessions(existing, sessions)
    assert changed is True
    assert [t.selected for t in merged] == [False, True]


def test_merge_no_change_when_selected_already_matches():
    existing = [
        Task(id="hook:a", label="A", progress=0, state=TaskState.QUEUED, selected=True),
    ]
    sessions = [_session("a", "A", selected=True)]
    merged, changed = merge_sessions(existing, sessions)
    assert changed is False
    assert merged[0].selected is True


def test_mark_selected_is_exclusive_and_idempotent():
    # 乐观更新：只允许一个选中项；重复标同一个不产生变化
    tasks = [
        Task(id="hook:a", label="A", progress=0, state=TaskState.QUEUED, selected=True),
        Task(id="hook:b", label="B", progress=0, state=TaskState.QUEUED),
        Task(id="t9", label="MCP任务", progress=0, state=TaskState.QUEUED),
    ]
    assert mark_selected(tasks, "hook:b") is True
    assert [t.selected for t in tasks] == [False, True, False]
    assert mark_selected(tasks, "hook:b") is False
