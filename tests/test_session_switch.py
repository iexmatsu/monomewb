"""session_switch 纯逻辑与 daemon select 行为测试（SPEC.md 第 11 章）。"""
from __future__ import annotations

from monomewb.model import Task, TaskState
from monomewb.session_switch import (
    extract_session_id,
    build_click_js,
    build_list_js,
)
from monomewb.daemon import handle_select


# ---------- extract_session_id ----------

def test_extract_session_id_from_hook_task():
    assert extract_session_id("hook:abc-123") == "abc-123"


def test_extract_session_id_non_hook_returns_none():
    assert extract_session_id("t0") is None
    assert extract_session_id("") is None


# ---------- build_click_js ----------

def test_build_click_js_contains_session_id_and_selector():
    js = build_click_js("abc-123")
    assert 'data-conversation-id="abc-123"' in js
    assert ".conversation-item" in js
    assert ".cb-agent-card" in js
    assert ".click()" in js


def test_build_click_js_escapes_nothing_in_id():
    # 正常 uuid 不含引号；若含引号应被原样放入（选择器语法由调用方保证 id 合法）
    js = build_click_js("plain-id")
    assert js.count('"') == 2  # 只有 id 两侧两个引号


# ---------- build_list_js ----------

def test_build_list_js_enumerates_items():
    js = build_list_js()
    assert ".conversation-item" in js
    assert "data-conversation-id" in js
    assert "selected" in js


# ---------- handle_select ----------

def test_handle_select_non_hook_task_cannot_switch():
    t = Task(id="t0", label="a", progress=0, state=TaskState.QUEUED)
    ok, msg = handle_select(t)
    assert ok is False
    assert "无法切换" in msg


def test_handle_select_hook_task_attempts_switch():
    # hook 来源任务会尝试切换（实际 CDP IO 在此测试中会失败，但应安全降级不抛异常）
    t = Task(id="hook:abc-123", label="a", progress=0, state=TaskState.QUEUED)
    ok, msg = handle_select(t)
    # 无论 CDP 是否可用，都不抛异常；结果要么成功要么降级失败
    assert isinstance(ok, bool)
    assert isinstance(msg, str)
