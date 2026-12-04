"""文本提取 + 朗读测试（对应 SPEC.md 第 12 章）。"""
from __future__ import annotations

import json

import pytest

from monomewb.tts import (
    extract_latest_answer,
    get_latest_answer,
    _find_transcript,
    clean_for_speech,
    speak,
    stop,
    is_speaking,
)


# ---------- extract_latest_answer（纯函数） ----------

def _mk_line(role, *texts):
    content = [{"type": "output_text", "text": t} for t in texts]
    return json.dumps({"type": "message", "role": role, "content": content})


def test_extract_latest_answer_single_turn():
    lines = [
        _mk_line("user", "你好"),
        _mk_line("assistant", "你好呀，有什么可以帮你？"),
    ]
    assert extract_latest_answer(lines) == "你好呀，有什么可以帮你？"


def test_extract_latest_answer_multi_part_assistant():
    # 多轮工具调用间的 assistant 输出，只取最后一条（最终回答），
    # 不拼接中间进展说明（否则朗读时是碎碎念+markdown 乱码）
    lines = [
        _mk_line("user", "帮我查天气"),
        _mk_line("assistant", "我来查一下"),
        _mk_line("assistant", "查到了，今天晴天"),
    ]
    assert extract_latest_answer(lines) == "查到了，今天晴天"


def test_extract_latest_answer_uses_last_user_boundary():
    # 有两条 user 消息时，只取最后一条 user 之后的 assistant 文本
    lines = [
        _mk_line("user", "第一个问题"),
        _mk_line("assistant", "第一个回答"),
        _mk_line("user", "第二个问题"),
        _mk_line("assistant", "第二个回答"),
    ]
    assert extract_latest_answer(lines) == "第二个回答"


def test_extract_latest_answer_skips_non_message_lines():
    meta = json.dumps({"type": "session-meta", "sessionId": "x"})
    lines = [
        meta,
        _mk_line("user", "hi"),
        _mk_line("assistant", "hello"),
    ]
    assert extract_latest_answer(lines) == "hello"


def test_extract_latest_answer_no_user_returns_last_assistant():
    # 没有 user 消息时，退化为最后一条 assistant
    lines = [_mk_line("assistant", "只有一条回复")]
    assert extract_latest_answer(lines) == "只有一条回复"


def test_extract_latest_answer_empty():
    assert extract_latest_answer([]) == ""
    assert extract_latest_answer(["not json", ""]) == ""
    assert extract_latest_answer([_mk_line("user", "只有问题")]) == ""


def test_extract_latest_answer_handles_text_type_too():
    # content 块也可能用 "text" 类型（兼容）
    line = json.dumps({
        "type": "message", "role": "assistant",
        "content": [{"type": "text", "text": "兼容文本"}],
    })
    assert extract_latest_answer([_mk_line("user", "q"), line]) == "兼容文本"


# ---------- clean_for_speech（纯函数） ----------

def test_clean_for_speech_strips_bold():
    assert clean_for_speech("这是**加粗**文本") == "这是加粗文本"


def test_clean_for_speech_strips_inline_code():
    assert clean_for_speech("用 `sys.stdin.read()` 读取") == "用 sys.stdin.read() 读取"


def test_clean_for_speech_strips_heading_and_list():
    text = "# 标题\n- 项目一\n- 项目二"
    assert clean_for_speech(text) == "标题 项目一 项目二"


def test_clean_for_speech_strips_link():
    assert clean_for_speech("看[文档](http://x.com)了解") == "看文档了解"


def test_clean_for_speech_strips_code_block():
    # 代码块（含内容）整体去掉，代码不适合语音朗读
    text = "示例：\n```\ncode here\n```\n结束"
    result = clean_for_speech(text)
    assert "code here" not in result
    assert "```" not in result
    assert "示例" in result
    assert "结束" in result


def test_clean_for_speech_preserves_plain_text():
    assert clean_for_speech("这是普通的文本，没有特殊符号。") == "这是普通的文本，没有特殊符号。"


# ---------- _find_transcript（IO，用临时目录） ----------

def test_find_transcript_locates_by_session_id(tmp_path):
    # 构造 projects/<dir>/<session_id>.jsonl 结构
    proj = tmp_path / "projA"
    proj.mkdir()
    (proj / "abc-123.jsonl").write_text("x", encoding="utf-8")
    assert _find_transcript("abc-123", str(tmp_path)) == str(proj / "abc-123.jsonl")


def test_find_transcript_missing_returns_none(tmp_path):
    assert _find_transcript("nope", str(tmp_path)) is None


def test_find_transcript_nonexistent_dir(tmp_path):
    assert _find_transcript("abc", str(tmp_path / "missing")) is None


# ---------- get_latest_answer（IO 集成） ----------

def test_get_latest_answer_end_to_end(tmp_path):
    proj = tmp_path / "projA"
    proj.mkdir()
    sid = "sess-1"
    lines = [
        _mk_line("user", "问题"),
        _mk_line("assistant", "完整回答"),
    ]
    (proj / f"{sid}.jsonl").write_text("\n".join(lines), encoding="utf-8")
    assert get_latest_answer(sid, str(tmp_path)) == "完整回答"


def test_get_latest_answer_missing_session(tmp_path):
    assert get_latest_answer("nope", str(tmp_path)) == ""


# ---------- speak / stop / is_speaking ----------

def test_speak_empty_returns_false():
    # 空文本不应触发朗读，返回 False（且不抛异常）
    assert speak("") is False
    assert speak("   ") is False


def test_is_speaking_false_initially():
    import monomewb.tts as t
    t._current_proc = None
    assert is_speaking() is False


def test_stop_when_not_speaking_returns_false():
    import monomewb.tts as t
    t._current_proc = None
    assert stop() is False


def test_speak_starts_subprocess(monkeypatch):
    # speak 启动独立子进程朗读，返回 True
    class _FakeStdin:
        def write(self, data):
            pass
        def close(self):
            pass
    class _FakeProc:
        def __init__(self):
            self.stdin = _FakeStdin()
        def poll(self):
            return None  # 仍在运行

    import monomewb.tts as t
    t._current_proc = None
    monkeypatch.setattr(t, "_TTS_AVAILABLE", True)
    # 语音探测会调用 subprocess.run（内部也用 Popen），这里预置探测结果，
    # 让本用例专注验证 speak 的启动行为，不依赖本机装没装中文语音。
    monkeypatch.setattr(t, "_voice_cache", "Meijia")
    monkeypatch.setattr(t.subprocess, "Popen", lambda *a, **k: _FakeProc())
    assert speak("你好") is True


def test_resolve_voice_prefers_env(monkeypatch):
    # 显式指定 MONOMEWB_SAY_VOICE 时直接采用，不做任何探测
    import monomewb.tts as t
    monkeypatch.setattr(t, "_voice_cache", None)
    monkeypatch.setenv("MONOMEWB_SAY_VOICE", "Tingting")
    monkeypatch.setattr(
        t, "_say_voice_works", lambda name: (_ for _ in ()).throw(AssertionError)
    )
    assert t._resolve_voice() == "Tingting"


def test_resolve_voice_falls_back_in_order(monkeypatch):
    # 美嘉不可用时回退婷婷；全都不可用则返回空串（交给 say 用系统默认）
    import monomewb.tts as t
    monkeypatch.delenv("MONOMEWB_SAY_VOICE", raising=False)

    monkeypatch.setattr(t, "_voice_cache", None)
    monkeypatch.setattr(t, "_say_voice_works", lambda n: n == "Tingting")
    assert t._resolve_voice() == "Tingting"

    monkeypatch.setattr(t, "_voice_cache", None)
    monkeypatch.setattr(t, "_say_voice_works", lambda n: False)
    assert t._resolve_voice() == ""


def test_speak_refuses_when_already_speaking(monkeypatch):
    # 已有朗读在跑时，speak 不重复启动，返回 False
    class _FakeProc:
        def poll(self):
            return None  # 仍在运行

    import monomewb.tts as t
    t._current_proc = _FakeProc()
    monkeypatch.setattr(t, "_TTS_AVAILABLE", True)
    assert speak("你好") is False


def test_stop_kills_running_proc(monkeypatch):
    # 有朗读在跑时，stop 应 kill 进程并返回 True
    killed = []
    class _FakeProc:
        def poll(self):
            return None
        def kill(self):
            killed.append(True)

    import monomewb.tts as t
    t._current_proc = _FakeProc()
    assert stop() is True
    assert killed == [True]


# ---------- v2.20：完整回答 + 尖括号截断 ----------

def test_extract_latest_answer_joins_multiple_body_parts():
    """回答被拆成多条 assistant 消息时，正文必须全部读出，不能只读最后一段。"""
    lines = [
        _mk_line("user", "解释一下"),
        _mk_line("assistant", "我先看看代码："),
        _mk_line("assistant", "第一段正文，讲的是原理。"),
        _mk_line("assistant", "第二段正文，讲的是用法。"),
    ]
    got = extract_latest_answer(lines)
    assert "第一段正文" in got
    assert "第二段正文" in got
    assert "我先看看代码" not in got


def test_extract_latest_answer_drops_colon_lead_ins():
    lines = [
        _mk_line("user", "q"),
        _mk_line("assistant", "接下来检查 macOS 的 say 调用方式："),
        _mk_line("assistant", "结论是 say 会吞掉尖括号里的内容。"),
    ]
    assert extract_latest_answer(lines) == "结论是 say 会吞掉尖括号里的内容。"


def test_extract_latest_answer_falls_back_when_only_lead_ins():
    """整轮只有引子（回答还没生成完）时，至少返回最后一条，不能返回空。"""
    lines = [
        _mk_line("user", "q"),
        _mk_line("assistant", "让我先检查一下："),
    ]
    assert extract_latest_answer(lines) == "让我先检查一下："


def test_clean_for_speech_strips_angle_brackets():
    """say 会把 <...> 当语音标记吞掉（实测 3.6s→1.4s），必须删括号、保留内容。"""
    out = clean_for_speech("目录 ~/services/<服务名>/ 下的脚本")
    assert "<" not in out and ">" not in out
    assert "服务名" in out


def test_clean_for_speech_unescapes_html_entities():
    out = clean_for_speech("路径 &lt;服务名&gt; 以及 a &amp; b")
    assert "&lt;" not in out and "&amp;" not in out
    assert "服务名" in out
