"""session_switch 纯逻辑与 daemon select 行为测试（SPEC.md 第 11 章）。"""
from __future__ import annotations

import pytest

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


# ---------- 新建任务输入区（build_new_js / build_voice_new_js / build_send_new_js） ----------

def test_build_new_js_focuses_editable():
    # 点击「新建任务」后必须显式 focus 输入框（否则 Ctrl+D 等快捷键不生效）
    from monomewb.session_switch import build_new_js
    js = build_new_js()
    assert "新建任务" in js
    assert ".click()" in js
    assert "[contenteditable=\"true\"]" in js
    assert ".focus()" in js
    assert "async" in js  # 需等待渲染后再聚焦


def test_build_voice_new_js_ensures_new_tab_active():
    # 新建区语音：录音中直接确认（不切换视图）；否则确保新建页签激活再点语音按钮
    from monomewb.session_switch import build_voice_new_js
    js = build_voice_new_js()
    assert "cr-voice-pill__confirm" in js   # 确认转写分支
    assert "confirmed" in js
    assert "新建任务" in js                  # 页签激活检测/切换
    assert "active" in js                    # 用页签 class 判断是否处于新建视图
    assert "cr-voice-trigger" in js          # 开启录音分支
    assert "started" in js
    assert ".focus()" in js


def test_build_send_new_js_ensures_new_tab_active():
    # 新建区发送：确保新建页签激活（草稿保留），再点发送按钮
    from monomewb.session_switch import build_send_new_js
    js = build_send_new_js()
    assert "新建任务" in js
    assert "active" in js
    assert "发送" in js
    assert "cr-send-button" in js
    assert "disabled" in js
    assert "sent" in js


def test_handle_voice_new_send_new_safe_degrade():
    # 无论 CDP 是否可用，都不抛异常；结果要么成功要么降级失败
    from monomewb.daemon import handle_voice_new, handle_send_new
    ok, msg = handle_voice_new()
    assert isinstance(ok, bool)
    assert isinstance(msg, str)
    ok, msg = handle_send_new()
    assert isinstance(ok, bool)
    assert isinstance(msg, str)


# ---------- CDP 熔断器（连接失败后冷却期内快速失败，不阻塞调用方） ----------

def test_circuit_breaker_blocks_after_failure(monkeypatch):
    import monomewb.session_switch as ss

    calls = {"n": 0}

    def boom():
        calls["n"] += 1
        raise ss.CdpError("down")

    monkeypatch.setattr(ss, "_page_ws_url", boom)
    monkeypatch.setattr(ss, "_cb_open_until", 0.0)  # 重置熔断状态

    # 第一次：真实尝试，失败 → 触发熔断
    with pytest.raises(ss.CdpError):
        ss._connect()
    assert calls["n"] == 1

    # 冷却期内：立即失败，不再发起连接（不阻塞）
    with pytest.raises(ss.CdpError, match="熔断"):
        ss._connect()
    assert calls["n"] == 1

    # 冷却结束：允许下一次真实尝试
    monkeypatch.setattr(ss, "_cb_open_until", 0.0)
    with pytest.raises(ss.CdpError):
        ss._connect()
    assert calls["n"] == 2
    monkeypatch.setattr(ss, "_cb_open_until", 0.0)  # 清理，避免影响其他测试


def test_circuit_breaker_closes_on_success(monkeypatch):
    import monomewb.session_switch as ss

    class _FakeWs:
        def close(self):
            pass

    monkeypatch.setattr(ss, "_page_ws_url", lambda: "ws://fake")
    monkeypatch.setattr(ss.websocket, "create_connection", lambda *a, **k: _FakeWs())
    monkeypatch.setattr(ss, "_cb_open_until", 10**18)  # 强制熔断中

    # 熔断中会直接失败；手动关闭后应能连上
    with pytest.raises(ss.CdpError, match="熔断"):
        ss._connect()
    monkeypatch.setattr(ss, "_cb_open_until", 0.0)
    ws = ss._connect()
    assert isinstance(ws, _FakeWs)
    assert ss._cb_open_until == 0.0  # 成功后熔断保持关闭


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
