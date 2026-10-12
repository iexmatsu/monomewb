"""子 agent transcript 解析测试（SPEC.md 14.7）。"""
from __future__ import annotations

import json

from monomewb.subagents import parse_subagents, get_subagent_statuses


def _fc(name, call_id, **args):
    return json.dumps({
        "type": "function_call", "name": name, "call_id": call_id,
        "arguments": json.dumps(args, ensure_ascii=False),
    })


def _fo(call_id, output):
    return json.dumps({
        "type": "function_call_output", "call_id": call_id, "output": output,
    })


def test_parse_responses_style_pairing():
    lines = [
        _fc("Agent", "c1", description="探索代码库", subagent_type="Explore"),
        _fc("Read", "c2", file_path="/tmp/x"),      # 非子 agent 工具，忽略
        _fo("c2", "file content"),
        _fo("c1", "探索完成，发现 3 个文件"),
        _fc("Agent", "c3", description="还在跑的子任务"),
    ]
    recs = parse_subagents(lines)
    assert len(recs) == 2
    assert recs[0].call_id == "c1"
    assert recs[0].status == "done"
    assert recs[0].summary == "探索代码库"
    assert recs[1].call_id == "c3"
    assert recs[1].status == "running"  # 未配对 = 仍在运行


def test_parse_responses_style_error_detection():
    lines = [
        _fc("Agent", "c1", prompt="做件事"),
        _fo("c1", "Error: 子代理执行失败"),
        _fc("Task", "c2", description="普通任务"),
        _fo("c2", "完成，no error"),
    ]
    recs = parse_subagents(lines)
    assert recs[0].status == "error"
    assert recs[1].status == "done"  # "no error" 不算失败


def test_parse_anthropic_style_tool_use():
    lines = [
        json.dumps({"type": "message", "role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "Agent",
             "input": {"description": "研究任务"}},
        ]}),
        json.dumps({"type": "message", "role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
        ]}),
        json.dumps({"type": "message", "role": "assistant", "content": [
            {"type": "tool_use", "id": "t2", "name": "Agent",
             "input": {"description": "会失败的任务"}},
        ]}),
        json.dumps({"type": "message", "role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t2",
             "content": "boom", "is_error": True},
        ]}),
    ]
    recs = parse_subagents(lines)
    assert [r.status for r in recs] == ["done", "error"]
    assert recs[0].summary == "研究任务"


def test_parse_ignores_garbage_and_duplicates():
    lines = [
        "not json at all",
        "",
        _fc("Agent", "c1", description="x"),
        _fc("Agent", "c1", description="dup"),  # 同 call_id 重复开始，忽略
        _fo("c1", "done"),
        _fo("c1", "done again"),                # 重复结束，状态不倒退
        _fo("c9", "orphan output"),             # 无配对的输出，忽略
    ]
    recs = parse_subagents(lines)
    assert len(recs) == 1
    assert recs[0].status == "done"


def test_get_subagent_statuses_io(tmp_path):
    proj = tmp_path / "proj-x"
    proj.mkdir()
    (proj / "s1.jsonl").write_text("\n".join([
        _fc("Agent", "c1", description="a"), _fo("c1", "ok"),
        _fc("Agent", "c2", description="b"),
    ]), encoding="utf-8")
    statuses = get_subagent_statuses("s1", projects_dir=str(tmp_path))
    assert statuses == ["done", "running"]
    # 不存在的会话 → 空列表（不抛异常）
    assert get_subagent_statuses("nope", projects_dir=str(tmp_path)) == []
