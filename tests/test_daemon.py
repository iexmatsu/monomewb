"""daemon 的按键动作回写逻辑测试（竖条布局，契约见 SPEC.md 第 7.4 章 + 5.5 命令映射）。"""
from __future__ import annotations

from monomewb.model import Task, TaskState
from monomewb.keys import KeyEvent, InteractionMapper, to_cols
from monomewb.daemon import apply_key_action


def _blocked_task():
    return Task(id="t0", label="a", progress=2, state=TaskState.BLOCKED)


# ---------- select（approve 已移除） ----------

def test_apply_key_select_on_blocked_col():
    # BLOCKED 任务按列主体现在返回 select（切会话），不再 approve，状态不变
    tasks = [_blocked_task()]
    cols = to_cols(tasks)
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=0, state=1)
    task, action = apply_key_action(cols, ev, mapper)
    assert task is tasks[0]
    assert action == "select"
    assert task.state is TaskState.BLOCKED  # 状态不变（select 不迁移状态）


def test_apply_key_release_ignored():
    tasks = [_blocked_task()]
    cols = to_cols(tasks)
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=0, state=0)
    task, action = apply_key_action(cols, ev, mapper)
    assert task is None
    assert action == ""
    assert tasks[0].state is TaskState.BLOCKED


def test_apply_key_non_blocked_col_is_select_no_state_change():
    t = Task(id="t0", label="a", progress=2, state=TaskState.WORKING)
    cols = to_cols([t])
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=2, state=1)
    task, action = apply_key_action(cols, ev, mapper)
    # select 返回任务与动作（用于触发会话切换），但不改变任务状态
    assert task is t
    assert action == "select"
    assert t.state is TaskState.WORKING


def test_apply_key_empty_col_returns_new():
    tasks = [_blocked_task()]
    cols = to_cols(tasks)
    mapper = InteractionMapper()
    ev = KeyEvent(x=5, y=0, state=1)
    task, action = apply_key_action(cols, ev, mapper)
    assert task is None
    assert action == "new"


def test_apply_key_empty_col_voice_returns_voice_new():
    # 空列语音键（y=5）→ voice_new（作用于新建任务输入区，无任务对象）
    tasks = [_blocked_task()]
    cols = to_cols(tasks)
    mapper = InteractionMapper()
    ev = KeyEvent(x=5, y=5, state=1)
    task, action = apply_key_action(cols, ev, mapper)
    assert task is None
    assert action == "voice_new"


def test_apply_key_empty_col_send_returns_send_new():
    # 空列发送键（y=7）→ send_new（发送新建区内容，无任务对象）
    tasks = [_blocked_task()]
    cols = to_cols(tasks)
    mapper = InteractionMapper()
    ev = KeyEvent(x=5, y=7, state=1)
    task, action = apply_key_action(cols, ev, mapper)
    assert task is None
    assert action == "send_new"


def test_apply_key_empty_col_speak_cancel_ignored():
    # 空列朗读（y=4）/停止（y=6）：新建区禁用，忽略按键
    tasks = [_blocked_task()]
    cols = to_cols(tasks)
    mapper = InteractionMapper()
    for y in (4, 6):
        task, action = apply_key_action(cols, KeyEvent(x=5, y=y, state=1), mapper)
        assert task is None
        assert action == ""


# ---------- 命令行（SPEC 5.5 竖条版） ----------

def test_cancel_command_moves_to_error():
    t = Task(id="t0", label="a", progress=2, state=TaskState.WORKING)
    cols = to_cols([t])
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=6, state=1)  # y=6 停止
    task, action = apply_key_action(cols, ev, mapper)
    assert task is t
    assert action == "cancel"
    assert t.state is TaskState.ERROR


def test_command_row_ignored_for_terminal_task():
    t = Task(id="t0", label="a", progress=3, state=TaskState.DONE)
    cols = to_cols([t])
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=6, state=1)  # 停止命令行
    task, action = apply_key_action(cols, ev, mapper)
    # 终态任务忽略命令行，落到 select（切会话）
    assert action == "select"
    assert t.state is TaskState.DONE  # 状态未被改变


# ---------- 朗读（SPEC 12.3） ----------

def test_speak_command_returns_task_and_no_state_change():
    t = Task(id="hook:abc", label="a", progress=2, state=TaskState.WORKING)
    cols = to_cols([t])
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=4, state=1)  # y=4 朗读
    task, action = apply_key_action(cols, ev, mapper)
    assert task is t
    assert action == "speak"
    assert t.state is TaskState.WORKING  # 朗读不改变状态


def test_speak_command_on_terminal_task():
    # DONE 任务也可朗读（最终回答）
    t = Task(id="hook:abc", label="a", progress=3, state=TaskState.DONE)
    cols = to_cols([t])
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=4, state=1)
    task, action = apply_key_action(cols, ev, mapper)
    assert action == "speak"
    assert t.state is TaskState.DONE


# ---------- voice（y=5）/ send（y=7）命令键 ----------

def test_voice_command_returns_task_and_no_state_change():
    t = Task(id="hook:abc", label="a", progress=2, state=TaskState.WORKING)
    cols = to_cols([t])
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=5, state=1)  # y=5 语音输入
    task, action = apply_key_action(cols, ev, mapper)
    assert task is t
    assert action == "voice"
    assert t.state is TaskState.WORKING  # 语音输入不改变状态


def test_send_command_returns_task_and_no_state_change():
    """y=7 发送：必须返回 (task, "send")，否则主循环会因 task is None 丢弃动作。

    回归：apply_key_action 曾缺少 send 分支，导致按 y=7 完全无反应。
    """
    t = Task(id="hook:abc", label="a", progress=2, state=TaskState.WORKING)
    cols = to_cols([t])
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=7, state=1)  # y=7 发送
    task, action = apply_key_action(cols, ev, mapper)
    assert task is t
    assert action == "send"
    assert t.state is TaskState.WORKING  # 发送不改 monome 状态（由 hook 驱动）


def test_send_command_on_terminal_task():
    # 终态会话也可发送（切换过去继续对话）
    t = Task(id="hook:abc", label="a", progress=3, state=TaskState.DONE)
    cols = to_cols([t])
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=7, state=1)
    task, action = apply_key_action(cols, ev, mapper)
    assert action == "send"


def test_send_command_on_idle_task():
    t = Task(id="hook:abc", label="a", progress=0, state=TaskState.QUEUED)
    cols = to_cols([t])
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=7, state=1)
    task, action = apply_key_action(cols, ev, mapper)
    assert action == "send"


# ---------- to_cols / 排序 ----------

def test_to_cols_maps_tasks_to_columns():
    tasks = [
        Task(id="a0", label="a0", progress=2, state=TaskState.BLOCKED),
        Task(id="b0", label="b0", progress=0, state=TaskState.QUEUED),
    ]
    cols = to_cols(tasks)
    assert cols[0] is tasks[0]
    assert cols[1] is tasks[1]
    assert cols[2] is None


def test_to_cols_keeps_registration_order():
    # 不再按 priority 排序，按传入顺序（= WorkBuddy 会话顺序）
    tasks = [
        Task(id="a0", label="first", progress=0, state=TaskState.QUEUED, priority=0),
        Task(id="a1", label="second", progress=0, state=TaskState.QUEUED, priority=5),
    ]
    cols = to_cols(tasks)
    assert cols[0] is tasks[0]  # 保持注册顺序，忽略 priority
    assert cols[1] is tasks[1]


def test_key_select_in_second_column():
    tasks = [
        Task(id="a0", label="a0", progress=0, state=TaskState.QUEUED),
        Task(id="b0", label="b0", progress=2, state=TaskState.BLOCKED),
    ]
    cols = to_cols(tasks)
    mapper = InteractionMapper()
    ev = KeyEvent(x=1, y=0, state=1)
    task, action = apply_key_action(cols, ev, mapper)
    assert task is tasks[1]
    assert action == "select"
    assert tasks[1].state is TaskState.BLOCKED  # select 不迁移状态
