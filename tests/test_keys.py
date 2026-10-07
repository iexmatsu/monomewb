"""按键交互层测试（竖条布局，对应 SPEC.md 第 5 章）。"""
import pytest

from monomewb.model import Task, TaskState
from monomewb.keys import KeyEvent, Action, InteractionMapper


# ---------- KeyEvent 解析 ----------

def test_key_event_valid():
    ev = KeyEvent(x=3, y=2, state=1)
    assert (ev.x, ev.y, ev.state) == (3, 2, 1)


@pytest.mark.parametrize("x,y,state", [
    (-1, 0, 1),   # x 越界
    (16, 0, 1),   # x 越界
    (0, -1, 1),   # y 越界
    (0, 8, 1),    # y 越界
    (0, 0, 2),    # state 非法
    (0, 0, -1),   # state 非法
])
def test_key_event_invalid(x, y, state):
    with pytest.raises(ValueError):
        KeyEvent(x=x, y=y, state=state)


def test_key_event_from_osc_args():
    # 模拟 OSC 消息 /monome/grid/key x y s
    ev = KeyEvent.from_osc_args([5, 3, 1])
    assert (ev.x, ev.y, ev.state) == (5, 3, 1)


def test_key_event_from_osc_args_bad_count():
    with pytest.raises(ValueError):
        KeyEvent.from_osc_args([5, 3])  # 参数不足


# ---------- InteractionMapper ----------

def _tasks():
    return [
        Task(id="1", label="a", progress=3, state=TaskState.DONE),
        Task(id="2", label="b", progress=2, state=TaskState.BLOCKED),
        Task(id="3", label="c", progress=0, state=TaskState.QUEUED),
    ]


def _cols(tasks):
    """把任务列表映射为 16 列视图（与 daemon.to_cols 一致）。"""
    cols = [None] * 16
    for i, t in enumerate(tasks):
        cols[i] = t
    return cols


def test_release_returns_none():
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=1, state=0)
    assert mapper.handle_key(_cols(_tasks()), ev) is None


def test_empty_col_returns_new():
    # 空列按键 → 新建会话
    mapper = InteractionMapper()
    ev = KeyEvent(x=5, y=1, state=1)  # 只有 3 个任务，第 5 列空
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action is not None
    assert action.kind == "new"
    assert action.col == 5


def test_blocked_col_returns_select():
    # approve 已移除，BLOCKED 任务按列主体也返回 select（切会话）
    mapper = InteractionMapper()
    ev = KeyEvent(x=1, y=3, state=1)  # 第 1 列 BLOCKED，y=3 非命令行
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action is not None
    assert action.kind == "select"
    assert action.col == 1


def test_normal_col_returns_select():
    mapper = InteractionMapper()
    ev = KeyEvent(x=2, y=0, state=1)  # 第 2 列 QUEUED
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action is not None
    assert action.kind == "select"
    assert action.col == 2


def test_done_col_returns_select():
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=0, state=1)  # 第 0 列 DONE
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action.kind == "select"
    assert action.col == 0


def test_handle_key_does_not_mutate_tasks():
    mapper = InteractionMapper()
    tasks = _tasks()
    before = [(t.progress, t.state) for t in tasks]
    mapper.handle_key(_cols(tasks), KeyEvent(x=1, y=3, state=1))
    after = [(t.progress, t.state) for t in tasks]
    assert before == after  # 纯查询，不修改状态


# ---------- Action 结构 ----------

def test_action_fields():
    a = Action(kind="select", col=1)
    assert a.kind == "select"
    assert a.col == 1


# ---------- 命令行映射（SPEC 5.5 竖条版） ----------

def test_command_cancel_row():
    mapper = InteractionMapper()
    ev = KeyEvent(x=2, y=6, state=1)  # 第 2 列 QUEUED，y=6 停止
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action.kind == "cancel"
    assert action.col == 2


def test_command_row_ignored_for_done_task():
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=6, state=1)  # 第 0 列 DONE（终态），y=6 停止
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action.kind == "select"  # 终态忽略停止键，退回 select


# ---------- 朗读键（SPEC 12.3） ----------

def test_speak_row_returns_speak():
    mapper = InteractionMapper()
    ev = KeyEvent(x=2, y=4, state=1)  # y=4 朗读
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action.kind == "speak"
    assert action.col == 2


def test_speak_row_works_for_terminal_task():
    # 朗读键对终态任务（DONE）也有效（可朗读其最终回答）
    mapper = InteractionMapper()
    ev = KeyEvent(x=0, y=4, state=1)  # 第 0 列 DONE + y=4
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action.kind == "speak"


def test_speak_row_returns_new_on_empty_col():
    # 空列按朗读键（y=4）：任务尚未创建，无回答可朗读 → 禁用（忽略按键）
    mapper = InteractionMapper()
    ev = KeyEvent(x=5, y=4, state=1)  # 第 5 列空
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action is None


# ---------- 空列 = 新建任务输入区（SPEC 5.6） ----------

def test_empty_col_voice_row_returns_voice():
    # 空列按语音键（y=5）→ voice（作用于新建任务输入区）
    mapper = InteractionMapper()
    ev = KeyEvent(x=5, y=5, state=1)  # 第 5 列空
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action is not None
    assert action.kind == "voice"
    assert action.col == 5


def test_empty_col_send_row_returns_send():
    # 空列按发送键（y=7）→ send（发送新建区消息，创建新任务）
    mapper = InteractionMapper()
    ev = KeyEvent(x=5, y=7, state=1)
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action is not None
    assert action.kind == "send"
    assert action.col == 5


def test_empty_col_cancel_row_disabled():
    # 空列按停止键（y=6）：任务尚未创建，无 agent 可停止 → 禁用（忽略按键）
    mapper = InteractionMapper()
    ev = KeyEvent(x=5, y=6, state=1)
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action is None


@pytest.mark.parametrize("y", [0, 1, 2, 3])
def test_empty_col_status_rows_return_new(y):
    # 空列状态区（y=0~3）→ new（打开/聚焦新建输入框）
    mapper = InteractionMapper()
    ev = KeyEvent(x=5, y=y, state=1)
    action = mapper.handle_key(_cols(_tasks()), ev)
    assert action is not None
    assert action.kind == "new"
    assert action.col == 5
