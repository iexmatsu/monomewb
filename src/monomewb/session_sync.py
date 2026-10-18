"""CDP 会话同步（契约见 SPEC.md 第 11.5 章）。

把 WorkBuddy 侧边栏的全部会话（通过 CDP 读取）登记为 monome 任务，
与 hook 事件驱动的任务合并，让 monome 显示「所有会话」而非仅「活跃会话」。

核心原则：
- 会话任务 id = "hook:<session_id>"（与 hook_sync 一致，避免重复登记）。
- 只读合并：保留非 hook 来源任务（MCP 的 t* 任务），更新/新增会话任务。
- 会话任务的 state 用「已存在则保留、新增则 QUEUED」的启发式（不覆盖 hook 已推进的状态）。
- 纯函数与 IO 分离：`merge_sessions` 是可测纯逻辑，`sync_from_cdp` 是 IO 封装。
"""
from __future__ import annotations

from .model import Task, TaskState
from .session_switch import list_conversations, CdpError


def _hook_id(session_id: str) -> str:
    return "hook:" + session_id


def merge_sessions(
    existing: list[Task],
    sessions: list[dict],
) -> tuple[list[Task], bool]:
    """把会话列表合并进任务列表，返回 (新任务列表, 是否有变化)。

    sessions 是 [{id, title, selected, running, tag, unread}]（来自 CDP list_conversations）。
    规则：
    - 会话 id -> "hook:<id>" 任务；title -> label（截断由调用方决定，这里原样）。
    - 已存在的会话任务：保留其 state/progress/priority/paused（不覆盖 hook 推进的状态），
      仅当 label 为空时用 title 填充。
    - 新增会话任务：state=QUEUED, progress=0（占位，等待 hook 事件更新真实状态）。
    - 非 hook 任务（MCP t* 等）原样保留。
    - **CDP 状态纠偏**（hook 事件竞态的兜底，见下）：侧边栏是 WorkBuddy 自己渲染的
      真实状态，可信度高于 hook 事件流（hook 是并发短进程，Stop/PostToolUse 会乱序，
      曾出现「用户结束后任务永远卡 WORKING 跑马灯」）。每 5s 纠一次：
      - running=True（旋转菊花）且任务非活跃 → 不动作（等 hook 推进，避免抖动）
      - running=False 但任务是 WORKING/THINKING → 卡死，纠为 QUEUED（水波）
      - unread=True（未读小绿点）→ DONE（呼吸灯）：WorkBuddy 自维护的「完成未读」
        标记，是「任务正常跑完」最可靠的信号（前端反编译确认 _unreadDot_）
      - 任务 DONE 但 unread=False 且未运行 → 用户已查看，回 QUEUED（水波）
      - tag 含「待确认」→ BLOCKED（慢闪，等待审批）
    """
    others = [t for t in existing if not t.id.startswith("hook:")]
    existing_hook = [t for t in existing if t.id.startswith("hook:")]

    # 空会话列表：视为 CDP 暂时不可用/无数据，保留现有会话任务（不误删）
    if not sessions:
        return existing, False

    # 现有会话任务按 id 建索引
    by_id = {t.id: t for t in existing_hook}

    new_tasks: list[Task] = []
    changed = False

    for s in sessions:
        sid = str(s.get("id", ""))
        if not sid:
            continue
        tid = _hook_id(sid)
        title = str(s.get("title", "")).strip()
        if tid in by_id:
            t = by_id[tid]
            # 保留已推进的状态；label 为空时用 title 填充
            if not t.label and title:
                t.label = title
                changed = True
            # CDP 状态纠偏（hook 竞态兜底）
            tag = str(s.get("tag", ""))
            running = bool(s.get("running"))
            unread = bool(s.get("unread"))
            # 选中标记（SPEC 3.6）：跟随侧边栏高亮项，用于 grid 上的列定位
            sel = bool(s.get("selected"))
            if t.selected != sel:
                t.selected = sel
                changed = True
            if running:
                # 正在运行：不动作（等 hook 推进，避免抖动）
                pass
            elif unread and t.state is not TaskState.DONE:
                # 未读小绿点 = 任务完成且用户未查看 → 呼吸灯
                t.state = TaskState.DONE
                t.idle_since = None
                changed = True
            elif not unread and t.state is TaskState.DONE:
                # 绿点消失（用户已查看）→ 回到水波
                t.state = TaskState.QUEUED
                changed = True
            elif "待确认" in tag and t.state is not TaskState.BLOCKED:
                t.state = TaskState.BLOCKED
                t.idle_since = None
                changed = True
            elif t.state in (TaskState.WORKING, TaskState.THINKING):
                # 侧边栏已无运行标记但状态卡在活跃态 = hook 事件乱序导致卡死
                # （如 Stop 后迟到的 PostToolUse 又置回 WORKING）。纠为空闲。
                t.state = TaskState.QUEUED
                changed = True
            new_tasks.append(t)
        else:
            # 新增会话任务（占位，空闲待命）
            new_tasks.append(
                Task(
                    id=tid,
                    label=title or "会话",
                    progress=0,
                    state=TaskState.QUEUED,
                    workspace="default",
                    selected=bool(s.get("selected")),
                )
            )
            changed = True

    merged = others + new_tasks
    # 顺序变化也算变化（列顺序会影响显示）
    if [t.id for t in merged] != [t.id for t in existing]:
        changed = True
    return merged, changed


def mark_selected(tasks: list[Task], task_id: str) -> bool:
    """乐观标记：把 task_id 设为唯一选中项，其余取消。返回是否有变化。

    用于 grid 上按列切换会话的即时反馈（SPEC 3.6）——CDP 往返有延迟，
    等同步回来才亮会有明显滞后。真实值随后由 `merge_sessions` 纠偏。
    """
    changed = False
    for t in tasks:
        want = t.id == task_id
        if t.selected != want:
            t.selected = want
            changed = True
    return changed


def sync_from_cdp(existing: list[Task]) -> tuple[list[Task], bool]:
    """从 CDP 读会话列表并合并。返回 (新任务列表, 是否有变化)。

    CDP 不可用时返回 (existing, False)，不抛异常（安全降级）。
    """
    try:
        sessions = list_conversations()
    except CdpError:
        return existing, False
    if not sessions:
        return existing, False
    return merge_sessions(existing, sessions)
