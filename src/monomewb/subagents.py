"""子 agent 监视：从 transcript 解析子 agent 调用配对（契约见 SPEC.md 14.7）。

数据源：~/.workbuddy/projects/<dir>/<session_id>.jsonl（与 tts.py 同一文件）。
子 agent = 主 agent 通过 Agent/Task 工具派生的子任务，transcript 里表现为
一次工具调用 + 一次结果回填，按 callId 配对：

- WorkBuddy 真实格式（v2.6 实测）：
  {"type":"function_call","name":"Agent","callId":"call_...","arguments":"{...}"}
  {"type":"function_call_result","callId":"call_...","status":"completed",
   "output":{"type":"text","text":"..."}}
- 兼容旧 Responses 风格字段（call_id / function_call_output）与
  Anthropic 风格 content block（tool_use / tool_result）。

解析是纯函数（传 jsonl 行列表）；IO 封装与 tts 共用 _find_transcript。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .tts import _find_transcript, PROJECTS_DIR_DEFAULT

# 子 agent 工具名（v2.6：精确匹配）。WorkBuddy 派生子 agent 的工具叫 Agent
# （兼容 Claude Code 风格的 Task）。**必须精确匹配**——子串匹配会把
# TaskCreate/TaskUpdate/TaskOutput（任务清单管理工具，与子 agent 无关）
# 误判成子 agent（v2.5 前实测：一个会话误判 57 个，ring 3 全亮）。
_SUBAGENT_NAMES = frozenset({"agent", "task"})


def _is_subagent_tool(name: str) -> bool:
    return (name or "").lower() in _SUBAGENT_NAMES


@dataclass
class SubagentRecord:
    """一次子 agent 调用的配对记录。"""

    call_id: str
    name: str = ""
    summary: str = ""            # 从 arguments 里提取的简述（description/prompt 头部）
    status: str = "running"      # running / done / error
    order: int = 0               # 出现顺序（渲染段序）


def _extract_summary(arguments: str) -> str:
    """从工具调用 arguments JSON 里提取简述（description/subagent_type/prompt 头）。"""
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else arguments
    except (json.JSONDecodeError, ValueError):
        return ""
    if not isinstance(args, dict):
        return ""
    for key in ("description", "subagent_type", "name", "prompt"):
        v = args.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()[:60]
    return ""


def _output_is_error(output: object) -> bool:
    """粗判工具输出是否代表失败（output 里的错误关键词）。"""
    text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
    low = text.lower()
    return ("error" in low and "no error" not in low) or "failed" in low or "失败" in text


def parse_subagents(transcript_lines: list[str]) -> list[SubagentRecord]:
    """从 transcript 的 jsonl 行解析子 agent 调用记录（旧→新）。

    纯函数，便于测试。只关心 Agent/Task 类工具调用的 开始→结束 配对；
    未配对的按 running 计（agent 正在跑或 transcript 被截断）。
    """
    records: list[SubagentRecord] = []
    by_id: dict[str, SubagentRecord] = {}

    def _start(call_id: str, name: str, arguments: object) -> None:
        if not call_id or call_id in by_id:
            return
        rec = SubagentRecord(
            call_id=call_id,
            name=name,
            summary=_extract_summary(arguments) if arguments else "",
            status="running",
            order=len(records),
        )
        records.append(rec)
        by_id[call_id] = rec

    def _finish(call_id: str, output: object, is_error: bool | None) -> None:
        rec = by_id.get(call_id)
        if rec is None or rec.status != "running":
            return
        if is_error is None:
            is_error = _output_is_error(output)
        rec.status = "error" if is_error else "done"

    for line in transcript_lines:
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        rtype = d.get("type")

        # Responses 风格：顶层 function_call / function_call_result。
        # 真实格式（v2.6 实测 transcript）：
        #   {"type":"function_call","name":"Agent","callId":"call_...","arguments":...}
        #   {"type":"function_call_result","callId":"call_...","status":"completed",
        #    "output":{"type":"text","text":...}}
        # 配对字段是驼峰 callId（v2.5 前按 call_id 读 → 永远配不上对）；
        # 结束类型是 function_call_result（不是 function_call_output，后者仅作兼容）。
        if rtype == "function_call":
            name = str(d.get("name") or "")
            if _is_subagent_tool(name):
                _start(
                    str(d.get("callId") or d.get("call_id") or d.get("id") or ""),
                    name,
                    d.get("arguments"),
                )
            continue
        if rtype in ("function_call_result", "function_call_output"):
            status = str(d.get("status") or "").lower()
            is_err = (
                True if status in ("error", "failed", "cancelled", "canceled")
                else None
            )
            _finish(
                str(d.get("callId") or d.get("call_id") or ""),
                d.get("output"),
                is_err,
            )
            continue

        # Anthropic 风格：message content blocks 里的 tool_use / tool_result
        if rtype == "message":
            for c in d.get("content", []):
                if not isinstance(c, dict):
                    continue
                ctype = c.get("type")
                if ctype == "tool_use":
                    name = str(c.get("name") or "")
                    if _is_subagent_tool(name):
                        _start(str(c.get("id") or ""), name, c.get("input"))
                elif ctype == "tool_result":
                    is_err = c.get("is_error")
                    _finish(
                        str(c.get("tool_use_id") or ""),
                        c.get("content"),
                        bool(is_err) if is_err is not None else None,
                    )

    return records


def get_subagent_statuses(
    session_id: str,
    projects_dir: str = PROJECTS_DIR_DEFAULT,
    limit: int = 8,
) -> list[str]:
    """按 session_id 读 transcript，返回**当前正在运行**的子 agent 状态列表（IO）。

    v2.6：只返回 running（最近 limit 个）。已结束（done/error）的子 agent
    不再占段——用户预期"没有在跑的子 agent = 整环灭"，
    历史完成记录铺满环只会造成"为什么全亮"的困惑。
    找不到文件 / 读取失败 / 无运行中的子 agent 时返回空列表（不抛异常）。
    """
    path = _find_transcript(session_id, projects_dir)
    if path is None:
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    records = parse_subagents(lines)
    running = [r.status for r in records if r.status == "running"]
    return running[-limit:]


if __name__ == "__main__":
    # 调试入口：python -m monomewb.subagents <session_id>
    # 打印该会话 transcript 解析出的全部子 agent 记录（真机验证用）
    import sys

    if len(sys.argv) < 2:
        print("用法: python -m monomewb.subagents <session_id>")
        sys.exit(1)
    sid = sys.argv[1]
    p = _find_transcript(sid)
    if p is None:
        print(f"未找到 transcript: {sid}")
        sys.exit(1)
    print(f"transcript: {p}")
    with open(p, "r", encoding="utf-8") as fh:
        recs = parse_subagents(fh.readlines())
    print(f"共 {len(recs)} 个子 agent 调用：")
    for r in recs:
        print(f"  [{r.status:7s}] {r.name}  {r.summary}")
