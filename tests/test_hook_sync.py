"""Hook 同步器测试（契约见 SPEC.md 第 10 章）。"""
from __future__ import annotations

import json

import pytest

from monomewb.model import Task, TaskState
from monomewb.hook_sync import (
    HOOK_PREFIX,
    apply_event,
    merge_hook_tasks,
    _workspace_from_cwd,
    _resolve_workspace,
    _is_timestamp_dir,
    _extract_label,
)


# ---------- workspace 推导 ----------

def test_workspace_from_cwd_basename():
    assert _workspace_from_cwd(r"C:\Users\houch\WorkBuddy\WorkbuddyKeyboard", {}) == "WorkbuddyKeyboard"
    assert _workspace_from_cwd("", {}) == "default"


def test_workspace_from_cwd_mapping():
    m = {"WorkbuddyKeyboard": "vo库", "Monome_Grid": "武器库"}
    assert _workspace_from_cwd(r"C:\Users\houch\WorkBuddy\Monome_Grid", m) == "武器库"


# ---------- 时间戳目录过滤 ----------

def test_is_timestamp_dir():
    assert _is_timestamp_dir("2026-10-01-14-06-35") is True
    assert _is_timestamp_dir("WorkbuddyKeyboard") is False
    assert _is_timestamp_dir("Monome_Grid") is False


def test_resolve_workspace_prefers_env_cwd():
    m = {"WorkbuddyKeyboard": "vo库"}
    # env_cwd 是真实项目目录，event.cwd 是时间戳临时目录
    ws = _resolve_workspace(
        cwd=r"C:\x\2026-10-01-14-06-35",
        env_cwd=r"C:\Users\houch\WorkBuddy\WorkbuddyKeyboard",
        workspace_map=m,
    )
    assert ws == "vo库"


def test_resolve_workspace_falls_back_to_default_on_timestamp():
    # 两者都是时间戳 → default
    ws = _resolve_workspace(
        cwd=r"C:\x\2026-10-01-14-06-35",
        env_cwd=r"C:\x\2026-10-01-14-06-35",
        workspace_map={},
    )
    assert ws == "default"


# ---------- label 提取 ----------

def test_extract_label_truncates_and_strips():
    assert _extract_label("整理 ArcRaiders 的 VO 数据", 8) == "整理 ArcRa"
    assert _extract_label("", 8) == ""


# ---------- apply_event：登记新会话 ----------

def test_session_start_creates_task():
    tasks: list[Task] = []
    event = {
        "hook_event_name": "SessionStart",
        "session_id": "abc123",
        "cwd": r"C:\Users\houch\WorkBuddy\WorkbuddyKeyboard",
    }
    updated, task = apply_event(event, tasks)
    assert len(updated) == 1
    assert task is not None
    assert task.id == HOOK_PREFIX + "abc123"
    assert task.workspace == "WorkbuddyKeyboard"
    assert task.state is TaskState.QUEUED  # SessionStart → 空闲


def test_session_start_with_workspace_map():
    config = {"workspace_map": {"WorkbuddyKeyboard": "vo库"}}
    event = {
        "hook_event_name": "SessionStart",
        "session_id": "abc",
        "cwd": r"C:\x\WorkbuddyKeyboard",
    }
    _, task = apply_event(event, [], config=config)
    assert task.workspace == "vo库"


# ---------- apply_event：状态推进 ----------

def test_pre_tool_use_advances_to_working():
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=0,
                  state=TaskState.THINKING, workspace="w")]
    event = {"hook_event_name": "PreToolUse", "session_id": "abc",
             "tool_name": "Bash", "cwd": "C:/x/w"}
    updated, task = apply_event(event, tasks)
    assert task.state is TaskState.WORKING
    assert task.progress == 1  # working 时进度至少亮一点


def test_stop_returns_to_queued():
    # 回答结束（Stop）→ 回到空闲（QUEUED/perlin noise）
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=2,
                  state=TaskState.WORKING, workspace="w")]
    event = {"hook_event_name": "Stop", "session_id": "abc", "cwd": "C:/x/w"}
    updated, task = apply_event(event, tasks)
    assert task.state is TaskState.QUEUED


def test_user_prompt_submit_updates_label():
    tasks = [Task(id=HOOK_PREFIX + "abc", label="w", progress=0,
                  state=TaskState.THINKING, workspace="w")]
    event = {"hook_event_name": "UserPromptSubmit", "session_id": "abc",
             "prompt": "帮我整理武器库的 Wiki", "cwd": "C:/x/w"}
    _, task = apply_event(event, tasks)
    assert task.label == "帮我整理武器库的"


# ---------- 忽略未映射事件 ----------

def test_notification_ignored():
    tasks: list[Task] = []
    event = {"hook_event_name": "Notification", "notification_type": "auth_success"}
    updated, task = apply_event(event, tasks)
    assert updated == tasks
    assert task is None


def test_missing_session_id_ignored():
    tasks: list[Task] = []
    event = {"hook_event_name": "SessionStart"}  # 无 session_id
    updated, task = apply_event(event, tasks)
    assert updated == tasks


# ---------- 终态不倒退 ----------

def test_done_task_not_revived_by_working():
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=3,
                  state=TaskState.DONE, workspace="w")]
    event = {"hook_event_name": "PreToolUse", "session_id": "abc", "cwd": "C:/x/w"}
    _, task = apply_event(event, tasks)
    assert task.state is TaskState.DONE  # 不倒退


def test_error_task_revived_by_new_user_prompt():
    # ERROR 是终态，但新的一轮（UserPromptSubmit）应复活为 THINKING，
    # 否则任务一旦 ERROR（如被 cancel）就永远卡死。
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=0,
                  state=TaskState.ERROR, workspace="w")]
    event = {"hook_event_name": "UserPromptSubmit", "session_id": "abc",
             "prompt": "重新开始", "cwd": "C:/x/w"}
    _, task = apply_event(event, tasks)
    assert task.state is TaskState.THINKING
    assert task.progress == 0


def test_done_task_revived_by_session_start():
    # DONE 任务在 SessionStart 时也应复活为空闲（QUEUED）
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=3,
                  state=TaskState.DONE, workspace="w")]
    event = {"hook_event_name": "SessionStart", "session_id": "abc", "cwd": "C:/x/w"}
    _, task = apply_event(event, tasks)
    assert task.state is TaskState.QUEUED
    assert task.progress == 0


# ---------- 多轮 request 状态一致性（回归：QUEUED 卡死 bug） ----------

def test_working_revives_from_queued_in_multi_turn():
    # 多轮 request：前一轮 Stop 已置 QUEUED，新一轮 PreToolUse 必须恢复 WORKING。
    # （QUEUED→WORKING 在迁移表非法，apply_event 对 WORKING 事件直接置位，
    #  否则任务仍在运行（小菊花在转）状态灯却卡在 perlin noise。）
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=1,
                  state=TaskState.QUEUED, workspace="w")]
    event = {"hook_event_name": "PreToolUse", "session_id": "abc", "cwd": "C:/x/w"}
    _, task = apply_event(event, tasks)
    assert task.state is TaskState.WORKING


def test_multi_turn_full_sequence_stays_consistent():
    # 完整多轮序列：提问→干活→一轮Stop→继续干活→结束。
    # 每一轮 PreToolUse 都应回到 WORKING，最后 Stop 才回 QUEUED。
    tasks: list[Task] = []

    def ev(name):
        return {"hook_event_name": name, "session_id": "abc", "cwd": "C:/x/w"}

    seq_expect = [
        ("UserPromptSubmit", TaskState.THINKING),
        ("PreToolUse", TaskState.WORKING),
        ("PostToolUse", TaskState.WORKING),
        ("Stop", TaskState.QUEUED),          # 第 1 轮结束
        ("PreToolUse", TaskState.WORKING),   # 第 2 轮：关键，恢复 WORKING
        ("PostToolUse", TaskState.WORKING),
        ("Stop", TaskState.QUEUED),          # 真正结束
    ]
    for name, want in seq_expect:
        tasks, t = apply_event(ev(name), tasks)
        assert t.state is want, f"{name}: 期望 {want.value}，实际 {t.state.value}"


# ---------- 来源隔离合并 ----------

def test_merge_keeps_non_hook_tasks():
    mcp_task = Task(id="t0", label="VO整理", progress=3,
                    state=TaskState.DONE, workspace="vo库")
    hook_task = Task(id=HOOK_PREFIX + "abc", label="x", progress=0,
                     state=TaskState.THINKING, workspace="w")
    merged = merge_hook_tasks([mcp_task, hook_task], [hook_task])
    ids = {t.id for t in merged}
    assert "t0" in ids  # MCP 任务保留
    assert HOOK_PREFIX + "abc" in ids
    assert len(merged) == 2


def test_merge_replaces_stale_hook_tasks():
    old_hook = Task(id=HOOK_PREFIX + "gone", label="x", progress=0,
                    state=TaskState.THINKING, workspace="w")
    mcp = Task(id="t0", label="y", progress=1, state=TaskState.THINKING, workspace="d")
    merged = merge_hook_tasks([mcp, old_hook], [])
    # 旧的 hook 任务被清除，只保留非 hook 任务
    assert [t.id for t in merged] == ["t0"]


# ---------- 回归：合并不得指数复制非 hook 任务 ----------
# 2026-10-02 内存溢出事故：apply_event 返回全量列表，merge_hook_tasks 未去重，
# 每个 hook 事件把非 hook 任务翻倍，状态文件膨胀到 3.3GB。

def test_merge_with_full_updated_list_does_not_duplicate():
    """main() 的真实调用形态：updated 是含非 hook 任务的全量列表。"""
    mcp = Task(id="t0", label="VO整理", progress=3,
               state=TaskState.DONE, workspace="vo库")
    hook = Task(id=HOOK_PREFIX + "abc", label="x", progress=0,
                state=TaskState.THINKING, workspace="w")
    existing = [mcp, hook]
    event = {"hook_event_name": "PreToolUse", "session_id": "abc",
             "tool_name": "Bash", "cwd": "C:/x/w"}
    updated, _ = apply_event(event, existing)
    merged = merge_hook_tasks(existing, updated)
    ids = [t.id for t in merged]
    assert len(ids) == len(set(ids)) == 2  # 不重复、不增长


def test_repeated_hook_events_do_not_grow_task_list():
    """连续 50 个 hook 事件后任务数保持不变（指数爆炸防护）。"""
    mcp = Task(id="t0", label="VO整理", progress=3,
               state=TaskState.DONE, workspace="vo库")
    hook = Task(id=HOOK_PREFIX + "abc", label="x", progress=0,
                state=TaskState.THINKING, workspace="w")
    tasks = [mcp, hook]
    event = {"hook_event_name": "PostToolUse", "session_id": "abc",
             "tool_name": "Bash", "cwd": "C:/x/w"}
    for _ in range(50):
        updated, _ = apply_event(event, tasks)
        tasks = merge_hook_tasks(tasks, updated)
    assert [t.id for t in tasks] == ["t0", HOOK_PREFIX + "abc"]


# ---------- 空闲宽限期：Stop 迟到覆盖 THINKING 的竞态 ----------

def test_idle_since_set_when_active_task_goes_idle():
    """Stop/SessionStart 把活跃状态改为 QUEUED 时，记下 idle_since（宽限期起点）。"""
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=1,
                  state=TaskState.WORKING, workspace="w")]
    event = {"hook_event_name": "Stop", "session_id": "abc", "cwd": "C:/x/w"}
    _, task = apply_event(event, tasks)
    assert task.state is TaskState.QUEUED
    assert task.idle_since is not None, "活跃→空闲应记录 idle_since"


def test_idle_since_not_set_when_already_idle():
    """本来就空闲的任务再收到 Stop，不刷新 idle_since（避免宽限期被无限延长）。"""
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=0,
                  state=TaskState.QUEUED, workspace="w")]
    event = {"hook_event_name": "Stop", "session_id": "abc", "cwd": "C:/x/w"}
    _, task = apply_event(event, tasks)
    assert task.idle_since is None


def test_idle_since_cleared_by_active_event():
    """活跃事件（提问/工具调用）清除 idle_since，状态流转恢复正常。"""
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=1,
                  state=TaskState.WORKING, workspace="w", idle_since=12345.0)]
    event = {"hook_event_name": "PreToolUse", "session_id": "abc", "cwd": "C:/x/w"}
    _, task = apply_event(event, tasks)
    assert task.state is TaskState.WORKING
    assert task.idle_since is None, "活跃事件应清除 idle_since"


def test_late_stop_still_allows_thinking_animation():
    """端到端：迟到的 Stop 覆盖 THINKING 后，宽限期内渲染仍为 thinking 动画。

    复现「任务还在跑，状态灯却已是水波」的修复：Stop 之后短时间内渲染端
    必须给出 thinking（随机亮灭），而不是 queued（水波）。
    """
    from monomewb.grid import effective_state

    tasks = []
    tasks, _ = apply_event(
        {"hook_event_name": "UserPromptSubmit", "session_id": "abc", "cwd": "C:/x/w"},
        tasks,
    )
    tasks, task = apply_event(
        {"hook_event_name": "Stop", "session_id": "abc", "cwd": "C:/x/w"}, tasks
    )
    assert task.state is TaskState.QUEUED  # 确实被迟到的 Stop 覆盖了
    # 但渲染在宽限期内仍显示 thinking
    assert effective_state(task, now=task.idle_since + 0.3) is TaskState.THINKING


# ---------- SessionStart 不降级活跃状态（真根因修复）----------

def test_session_start_does_not_downgrade_thinking():
    """迟到的 SessionStart 不得把刚写入的 THINKING 覆盖成 QUEUED。

    实测：WorkBuddy 每次发消息会同时触发 SessionStart + UserPromptSubmit
    （并发短进程，间隔 0.2~0.6 秒）。SessionStart 目标是 QUEUED，一旦晚于
    UserPromptSubmit 完成写入就会把 THINKING 冲成 QUEUED —— 这是
    「任务在思考/运行，状态灯却是水波」的真根因。
    """
    tasks = []
    tasks, _ = apply_event(
        {"hook_event_name": "UserPromptSubmit", "session_id": "abc", "cwd": "C:/x/w"},
        tasks,
    )
    tasks, task = apply_event(
        {"hook_event_name": "SessionStart", "session_id": "abc", "cwd": "C:/x/w"},
        tasks,
    )
    assert task.state is TaskState.THINKING
    assert task.idle_since is None


def test_session_start_does_not_downgrade_working():
    """干活中（WORKING）迟到的 SessionStart 不得打断跑马灯。"""
    tasks = []
    for name in ("UserPromptSubmit", "PreToolUse"):
        tasks, _ = apply_event(
            {"hook_event_name": name, "session_id": "abc", "cwd": "C:/x/w"}, tasks
        )
    tasks, task = apply_event(
        {"hook_event_name": "SessionStart", "session_id": "abc", "cwd": "C:/x/w"},
        tasks,
    )
    assert task.state is TaskState.WORKING


def test_session_start_still_resets_terminal_and_idle():
    """SessionStart 对终态（复活）和空闲态仍按 QUEUED 处理，未被过度放宽。"""
    # 终态复活
    tasks = [Task(id=HOOK_PREFIX + "abc", label="x", progress=3,
                  state=TaskState.DONE, workspace="w")]
    _, task = apply_event(
        {"hook_event_name": "SessionStart", "session_id": "abc", "cwd": "C:/x/w"},
        tasks,
    )
    assert task.state is TaskState.QUEUED
    # 新会话
    _, task2 = apply_event(
        {"hook_event_name": "SessionStart", "session_id": "new", "cwd": "C:/x/w"}, []
    )
    assert task2.state is TaskState.QUEUED
    assert task2.progress == 0


def test_stop_still_ends_turn_to_queued():
    """Stop 仍是唯一的「一轮结束」信号，正常把活跃态置回空闲并记录宽限期。"""
    tasks = []
    for name in ("UserPromptSubmit", "PreToolUse"):
        tasks, _ = apply_event(
            {"hook_event_name": name, "session_id": "abc", "cwd": "C:/x/w"}, tasks
        )
    tasks, task = apply_event(
        {"hook_event_name": "Stop", "session_id": "abc", "cwd": "C:/x/w"}, tasks
    )
    assert task.state is TaskState.QUEUED
    assert task.idle_since is not None
