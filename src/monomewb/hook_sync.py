"""Hook 同步器核心逻辑（契约见 SPEC.md 第 10 章）。

把 WorkBuddy 会话生命周期事件翻译成 monomewb 状态文件更新。
纯函数（可测）与 IO 分离：`apply_event` 是纯逻辑，入口 `main()` 负责 stdin/文件 IO。

来源隔离：本模块只管理 id 以 "hook:" 前缀的任务，读写合并时保留其他来源任务。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .model import Task, TaskState
from .state import StateFile

HOOK_PREFIX = "hook:"
STATE_PATH_DEFAULT = os.path.expanduser("~/.workbuddy/monomewb-state.json")
CONFIG_PATH_DEFAULT = os.path.expanduser("~/.workbuddy/monomewb-hooks.json")

# 事件 → 目标状态映射（SPEC 10.2）
# 用户心智模型：空闲(QUEUED/perlin noise) → 提问 → 思考(THINKING/随机亮灭)
#   → 干活(WORKING/跑马灯) → 回答结束 → 回到空闲(QUEUED)。
_EVENT_STATE: dict[str, TaskState] = {
    "SessionStart": TaskState.QUEUED,       # 会话开始，空闲待命
    "UserPromptSubmit": TaskState.THINKING, # 用户提问，开始思考
    "PreToolUse": TaskState.WORKING,        # 开始干活
    "PostToolUse": TaskState.WORKING,       # 继续干活
    "Stop": TaskState.QUEUED,               # 回答结束，回到空闲
}

# 会把任务置为空闲（QUEUED）的事件。
_IDLE_EVENTS = frozenset({"Stop", "SessionStart"})

# 「活跃」状态：agent 正在思考/干活/等待审批。
_ACTIVE_STATES = frozenset(
    {TaskState.THINKING, TaskState.WORKING, TaskState.BLOCKED}
)


def load_config(path: str = CONFIG_PATH_DEFAULT) -> dict:
    """加载目录→workspace 映射配置；不存在返回空配置。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _basename_any(path: str) -> str:
    """取路径最后一段，同时兼容 Windows(\\) 与 POSIX(/) 分隔符。

    macOS 上 Path("C:\\a\\b").name 不会按 \\ 分段（整串作为文件名），
    因此不能直接用 pathlib，需手动按两种分隔符切分。
    """
    import re

    parts = [p for p in re.split(r"[\\/]", path.rstrip("\\/")) if p]
    return parts[-1] if parts else ""


def _workspace_from_cwd(cwd: str, workspace_map: dict[str, str]) -> str:
    """从会话 cwd 推导 workspace 名：目录最后一段，命中映射则用映射值。"""
    if not cwd:
        return "default"
    name = _basename_any(cwd) or "default"
    return workspace_map.get(name, name)


def _extract_label(prompt: str, max_chars: int) -> str:
    """从用户 prompt 提取任务 label（取前 max_chars 字，去空白）。"""
    if not prompt:
        return ""
    cleaned = " ".join(str(prompt).split())
    return cleaned[:max_chars]


def _extract_session_id(event: dict) -> str | None:
    """从事件 payload 提取 session_id（可能缺失，如 Notification）。"""
    return event.get("session_id") or None


def _extract_cwd(event: dict) -> str:
    """提取 cwd：优先 event.cwd，其次从 transcript_path 反推，最后环境变量。"""
    cwd = event.get("cwd")
    if cwd:
        return str(cwd)
    tp = event.get("transcript_path")
    if tp:
        # transcript_path 形如 ~/.workbuddy/projects/c-Users-...-<dir>/xxx.jsonl
        # 直接取父目录最后一段不可靠，改用 cwd 环境变量兜底（由入口传入）
        pass
    return ""


def _is_timestamp_dir(name: str) -> bool:
    """判断目录名是否为 WorkBuddy 生成的临时时间戳目录（如 2026-10-01-14-06-35）。

    用户在「未绑定项目」的默认工作区开对话时，WorkBuddy 会创建这种时间戳目录。
    这些不应被当作真实 workspace，应归到 default。
    """
    import re

    return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}", name))


def _resolve_workspace(
    cwd: str, env_cwd: str, workspace_map: dict[str, str]
) -> str:
    """解析 workspace：优先真实项目目录（env_cwd），过滤时间戳临时目录。

    优先级：env_cwd（CODEBUDDY_PROJECT_DIR，真实项目）> event.cwd。
    两者若都是时间戳目录（未绑定项目），归到 "default"。
    """
    for candidate in (env_cwd, cwd):
        if not candidate:
            continue
        name = _basename_any(candidate)
        if not name or _is_timestamp_dir(name):
            continue
        return workspace_map.get(name, name)
    return "default"


def apply_event(
    event: dict,
    tasks: list[Task],
    env_cwd: str = "",
    config: dict | None = None,
) -> tuple[list[Task], Task | None]:
    """把一个 hook 事件应用到任务列表，返回 (新任务列表, 受影响的任务或 None)。

    纯函数：不读写文件，便于测试。event 是 hook 传入的 JSON dict（已解析）。
    """
    config = config or {}
    workspace_map = config.get("workspace_map", {})
    label_max = int(config.get("label_max_chars", 8))

    event_name = event.get("hook_event_name") or ""
    # 未映射的事件（Notification 等）忽略，返回原列表
    if event_name not in _EVENT_STATE:
        return tasks, None

    session_id = _extract_session_id(event)
    if not session_id:
        return tasks, None

    task_id = HOOK_PREFIX + session_id
    cwd = _extract_cwd(event)
    workspace = _resolve_workspace(cwd, env_cwd, workspace_map)

    # 找到或创建会话任务
    existing = next((t for t in tasks if t.id == task_id), None)
    if existing is None:
        existing = Task(
            id=task_id,
            label=workspace,  # 初始 label = workspace，后续 UserPromptSubmit 更新
            progress=0,
            state=TaskState.QUEUED,  # 新会话初始为空闲（perlin noise）
            workspace=workspace,
        )
        tasks = tasks + [existing]

    # label 更新（UserPromptSubmit 时用 prompt 覆盖）
    if event_name == "UserPromptSubmit":
        prompt = event.get("prompt", "")
        label = _extract_label(prompt, label_max)
        if label:
            existing.label = label
        else:
            existing.label = workspace

    # 终态任务（DONE/ERROR）在新一轮（SessionStart/UserPromptSubmit）时"复活"：
    # 直接重置为目标事件的状态、progress 归零（绕过 transition，因为终态是不可迁出的）。
    # 否则任务一旦 ERROR（如被 cancel 或异常终止）就永远卡死，无法通过新事件恢复。
    if existing.state in (TaskState.DONE, TaskState.ERROR) and event_name in (
        "SessionStart",
        "UserPromptSubmit",
    ):
        existing.state = _EVENT_STATE[event_name]  # SessionStart→QUEUED, UserPromptSubmit→THINKING
        existing.progress = 0

    # SessionStart 不降级活跃状态（「thinking 阶段显示水波」的真根因修复）：
    # WorkBuddy 在用户每次发消息时会「同时」触发 SessionStart + UserPromptSubmit
    # （实测 01:46:27.758 UserPromptSubmit→thinking，0.6 秒后 01:46:28.361
    # SessionStart→queued，把刚写入的 THINKING 覆盖了）。两者是并发短进程，
    # 完成顺序不保证，于是「任务明明在思考/运行，状态灯却是水波」。
    # 语义上 SessionStart 只表示「会话被激活」，不代表任务结束——真正表示
    # 一轮结束的是 Stop。故活跃状态（思考/干活/阻塞）一律不受 SessionStart 影响。
    if event_name == "SessionStart" and existing.state in _ACTIVE_STATES:
        existing.idle_since = None
        return tasks, existing

    # 记录迁移前是否处于「活跃」（思考/干活/阻塞），供空闲宽限期判定
    was_active = existing.state in _ACTIVE_STATES

    # 状态迁移：目标状态由事件决定
    target = _EVENT_STATE[event_name]
    if target is TaskState.WORKING:
        # PreToolUse/PostToolUse → agent 正在执行工具（小菊花在转）。
        # WorkBuddy 的 Stop 在「每一轮」响应结束就触发（并非整个 request 结束）；
        # 多轮 request 里前一轮 Stop 已把状态置为 QUEUED，但 request 未结束，
        # 新一轮工具调用必须恢复 WORKING。而 QUEUED→WORKING 在迁移表里是非法的
        # （QUEUED 只允许 →THINKING/ERROR），故这里直接置位，绕过迁移表。
        # 终态（DONE/ERROR）不倒退。
        if existing.state not in (TaskState.DONE, TaskState.ERROR):
            existing.state = TaskState.WORKING
    else:
        try:
            existing.transition(target)
        except Exception:  # noqa: BLE001 - 非法迁移忽略，保持原状态
            pass

    # 空闲宽限期（idle_since）：
    # WorkBuddy 的 Stop 在「每一轮响应结束」就触发，且 hook 是并发短进程，
    # 上一轮的 Stop 可能迟到、覆盖掉本轮 UserPromptSubmit 刚写入的 THINKING，
    # 于是出现「任务还在跑（小菊花在转）但状态灯已是水波」。这里在把活跃状态
    # 改为空闲时记下时刻，渲染层据此在宽限期内仍按 THINKING 显示；活跃类事件
    # （提问/工具调用）到达时清除，恢复正常流转。
    if event_name in _IDLE_EVENTS:
        # 已是空闲时保持原 idle_since（不刷新），避免宽限期被无限延长
        if was_active:
            existing.idle_since = time.time()
    else:
        existing.idle_since = None

    # 进度启发式：WORKING 时至少亮一点（进度条有可视反馈）
    if existing.state is TaskState.WORKING and existing.progress == 0:
        existing.progress = 1

    return tasks, existing


def merge_hook_tasks(existing: list[Task], updated: list[Task]) -> list[Task]:
    """读-改-写合并：保留非 hook 来源任务，替换 hook 来源任务。

    注意：apply_event 返回的 updated 是全量列表（含非 hook 任务），
    因此必须按 id 去重——已在 updated 里的任务不能再从 existing 里拼一次，
    否则每来一次 hook 事件（PreToolUse/PostToolUse 每次工具调用都触发），
    所有非 hook 任务就翻倍一次，任务数指数爆炸，状态文件膨胀到 GB 级。
    """
    updated_ids = {t.id for t in updated}
    others = [
        t for t in existing
        if not t.id.startswith(HOOK_PREFIX) and t.id not in updated_ids
    ]
    return others + updated


def main() -> None:
    """入口：读 stdin 的 hook JSON，应用事件，原子写回状态文件。

    stdin 是 hook 框架传入的 JSON 文本。环境变量 CODEBUDDY_PROJECT_DIR 作为 cwd 兜底。
    """
    state_path = os.environ.get("MONOMEWB_STATE_PATH", STATE_PATH_DEFAULT)
    config = load_config()
    env_cwd = os.environ.get("CODEBUDDY_PROJECT_DIR", "")

    # 显式按 UTF-8 读取 stdin 字节，避免 Windows 下 sys.stdin 默认 GBK 编码
    # 误读 hook 框架传入的 UTF-8 JSON（导致 label 中文乱码）。
    #
    # 注意：必须用 read1() 而非 read()。read() 会阻塞直到 stdin 关闭（EOF），
    # 而 WorkBuddy hook 框架传入 JSON 后保持 stdin 打开，导致 hook 脚本
    # 卡 60 秒超时（"Hook timed out after 60000ms"），状态永远不更新。
    # read1() 只做一次底层读，立即返回管道里已有的数据，不等待 EOF。
    raw = ""
    try:
        import sys as _sys

        raw = _sys.stdin.buffer.read1(1 << 20).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        raw = ""

    if not raw.strip():
        return

    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        return

    sf = StateFile(state_path)
    existing = sf.read()
    updated, _ = apply_event(event, existing, env_cwd=env_cwd, config=config)
    merged = merge_hook_tasks(existing, updated)
    sf.write(merged)

    # 事件时序日志：诊断「状态被哪个事件覆盖」的唯一实证来源。
    # 每次 hook 事件一行：时间 / 事件名 / 会话短 id / 应用后该任务的状态。
    # 路径 ~/.workbuddy/logs/hook-events.log，可用 MONOMEWB_STATE_PATH 迁移。
    try:
        import time as _time

        _sid = str(event.get("session_id") or "")
        _tid = HOOK_PREFIX + _sid
        _st = next((t.state.value for t in merged if t.id == _tid), "-")
        _idle = next((getattr(t, "idle_since", None) for t in merged if t.id == _tid), None)
        _log_dir = os.path.join(os.path.dirname(state_path), "logs")
        os.makedirs(_log_dir, exist_ok=True)
        _mark = "" if _idle is None else f" idle_since={_idle:.2f}"
        with open(os.path.join(_log_dir, "hook-events.log"), "a", encoding="utf-8") as _f:
            _f.write(
                f"{_time.strftime('%H:%M:%S')}.{int(_time.time() * 1000) % 1000:03d} "
                f"{event.get('hook_event_name', ''):<18} sess={_sid[-8:] or '-'} "
                f"-> {_st}{_mark}\n"
            )
    except Exception:  # noqa: BLE001 - 日志失败绝不能影响主流程
        pass


if __name__ == "__main__":
    main()
