"""16×8 帧缓冲与渲染器测试（竖条布局：4 点状态区，对应 SPEC.md 第 3 章）。"""
import pytest

from monomewb.model import Task, TaskState
from monomewb.grid import GridState, BASE_BRIGHT, ALERT_BRIGHT

# 状态区亮度常量
QUEUED_BRIGHT = 3
THINKING_BRIGHT = 6
WORKING_BRIGHT = 12
BLOCKED_BRIGHT = 15
DONE_BRIGHT = 15
ERROR_BRIGHT = 3  # 已停止：与 QUEUED 一致（v1.3 起回到空闲水波）


def test_frame_dimensions_are_8x16():
    grid = GridState()
    assert len(grid.levels) == 8
    assert all(len(row) == 16 for row in grid.levels)


def test_frame_initially_all_zero():
    grid = GridState()
    assert all(v == 0 for row in grid.levels for v in row)


def _assert_new_col_markers(grid, cols):
    """断言指定空列只有语音/发送底标（新建区可用），其余行全 0（朗读/停止禁用）。"""
    for x in cols:
        assert grid.levels[5][x] == 2   # voice（新建区可用）
        assert grid.levels[7][x] == 3   # send（新建区可用）
        for y in (0, 1, 2, 3, 4, 6):
            assert grid.levels[y][x] == 0


def test_empty_tasks_renders_all_zero():
    # 无任务时所有列都是「新建区」：只有语音/发送底标，其余行全 0
    grid = GridState()
    grid.render([])
    _assert_new_col_markers(grid, range(16))


def test_done_task_fills_status_rows():
    # DONE 任务：状态区 y=0~3 全亮，命令键 y=4~7 底标
    grid = GridState()
    task = Task(id="1", label="a", progress=3, state=TaskState.DONE)
    grid.render([task])
    # 状态区 4 点全亮（DONE=15）
    for row in range(4):
        assert grid.levels[row][0] == DONE_BRIGHT
    # 命令键底标（y=4 朗读、y=5 语音、y=6 停止、y=7 发送）
    assert grid.levels[4][0] == 8    # speak
    assert grid.levels[5][0] == 5    # voice
    assert grid.levels[6][0] == 6    # cancel
    assert grid.levels[7][0] == 7    # send
    # 其余列为空列：只有语音/发送底标
    _assert_new_col_markers(grid, range(1, 16))


def test_status_rows_brightness_per_state():
    # 各状态的状态区 4 点亮度（静态 render 时 4 点同亮度）
    cases = [
        (TaskState.QUEUED, QUEUED_BRIGHT),
        (TaskState.THINKING, THINKING_BRIGHT),
        (TaskState.WORKING, WORKING_BRIGHT),
        (TaskState.BLOCKED, BLOCKED_BRIGHT),
        (TaskState.DONE, DONE_BRIGHT),
        (TaskState.ERROR, ERROR_BRIGHT),
    ]
    for state, bright in cases:
        g = GridState()
        g.render([Task(id="1", label="a", progress=0, state=state)])
        for row in range(4):
            assert g.levels[row][0] == bright, f"{state} 状态区 row={row} 应为 {bright}"


def test_status_rows_independent_of_progress():
    # 状态区 y=0~3 固定显示状态，不随 progress 变化
    grid = GridState()
    task = Task(id="1", label="a", progress=3, state=TaskState.THINKING)
    grid.render([task])
    for row in range(4):
        assert grid.levels[row][0] == THINKING_BRIGHT


def test_multiple_tasks_map_to_cols_in_order():
    grid = GridState()
    tasks = [
        Task(id="1", label="a", progress=3, state=TaskState.DONE),
        Task(id="2", label="b", progress=0, state=TaskState.QUEUED),
        Task(id="3", label="c", progress=2, state=TaskState.WORKING),
    ]
    grid.render(tasks)
    # 第 0 列 DONE：4 点全 15
    assert [grid.levels[row][0] for row in range(4)] == [DONE_BRIGHT] * 4
    # 第 1 列 QUEUED：4 点全 3
    assert [grid.levels[row][1] for row in range(4)] == [QUEUED_BRIGHT] * 4
    # 第 2 列 WORKING：4 点全 12
    assert [grid.levels[row][2] for row in range(4)] == [WORKING_BRIGHT] * 4
    # 第 3+ 列为空列：只有语音/发送底标
    _assert_new_col_markers(grid, range(3, 16))


def test_sixteen_tasks_fill_all_columns():
    grid = GridState()
    tasks = [
        Task(id=str(i), label="x", progress=0, state=TaskState.QUEUED)
        for i in range(16)
    ]
    grid.render(tasks)  # 不应抛错
    for x in range(16):
        assert grid.levels[0][x] == QUEUED_BRIGHT


def test_more_than_sixteen_tasks_truncate():
    grid = GridState()
    tasks = [
        Task(id=str(i), label="x", progress=0, state=TaskState.QUEUED)
        for i in range(20)
    ]
    grid.render(tasks)  # 不应抛错
    assert grid.levels[0][15] == QUEUED_BRIGHT


def test_assign_cols_keeps_registration_order():
    # 不再按 priority 排序，按传入顺序（= WorkBuddy 会话顺序）
    from monomewb.grid import assign_cols
    tasks = [
        Task(id="a", label="first", progress=0, state=TaskState.QUEUED, priority=0),
        Task(id="b", label="second", progress=0, state=TaskState.QUEUED, priority=5),
    ]
    assigned = assign_cols(tasks)
    cols = {t.id: c for t, c in assigned}
    assert cols["a"] == 0  # 忽略 priority，保持注册顺序
    assert cols["b"] == 1


def test_assign_cols_orders_by_first_appearance_stable():
    from monomewb.grid import assign_cols
    tasks = [
        Task(id="a", label="a", progress=0, state=TaskState.QUEUED),
        Task(id="b", label="b", progress=0, state=TaskState.QUEUED),
    ]
    assigned = assign_cols(tasks)
    cols = {t.id: c for t, c in assigned}
    assert cols["a"] == 0
    assert cols["b"] == 1


def test_render_does_not_mutate_tasks():
    grid = GridState()
    task = Task(id="1", label="a", progress=2, state=TaskState.WORKING)
    before = (task.progress, task.state, task.id, task.label)
    grid.render([task])
    after = (task.progress, task.state, task.id, task.label)
    assert before == after


def test_render_is_repeatable_clears_previous():
    grid = GridState()
    grid.render([Task(id="1", label="a", progress=3, state=TaskState.DONE)])
    assert grid.levels[0][0] == DONE_BRIGHT
    grid.render([])
    # 原 DONE 状态区被清空；全空后每列只剩新建区底标
    _assert_new_col_markers(grid, range(16))


def test_command_row_markers_present_on_task_col():
    grid = GridState()
    grid.render([Task(id="1", label="a", progress=1, state=TaskState.WORKING)])
    assert grid.levels[4][0] == 8   # speak
    assert grid.levels[5][0] == 5   # voice
    assert grid.levels[6][0] == 6   # cancel
    assert grid.levels[7][0] == 7   # send


def test_command_row_markers_absent_on_empty_col():
    # 空列（新建区）：只亮语音/发送底标（低亮度），朗读/停止不亮（禁用）
    grid = GridState()
    grid.render([Task(id="1", label="a", progress=1, state=TaskState.WORKING)])
    _assert_new_col_markers(grid, [1])


# ---------- 空闲宽限期（Stop 迟到覆盖 THINKING 的竞态修复） ----------

def test_effective_state_basic():
    """无 idle_since 时，有效状态就是任务自身状态（不影响普通任务）。"""
    from monomewb.grid import effective_state

    assert effective_state(Task(id="1", label="a", progress=0,
                                state=TaskState.QUEUED)) is TaskState.QUEUED
    assert effective_state(Task(id="1", label="a", progress=1,
                                state=TaskState.WORKING)) is TaskState.WORKING
    # 终态不受宽限期影响
    assert effective_state(Task(id="1", label="a", progress=3,
                                state=TaskState.DONE, idle_since=1.0)) is TaskState.DONE


def test_effective_state_grace_period_shows_thinking():
    """刚被 Stop 置空闲的任务，宽限期内仍渲染为 THINKING（迟到的 Stop 竞态修复）。"""
    import time
    from monomewb.grid import effective_state, IDLE_GRACE

    task = Task(id="1", label="a", progress=0, state=TaskState.QUEUED,
                idle_since=time.time())
    # 宽限期内 -> thinking
    assert effective_state(task, now=task.idle_since + IDLE_GRACE / 2) is TaskState.THINKING
    # 超过宽限期 -> queued（真正空闲）
    assert effective_state(task, now=task.idle_since + IDLE_GRACE + 0.1) is TaskState.QUEUED


def test_render_frame_honors_idle_grace():
    """渲染帧在宽限期内输出 thinking 的随机亮灭图案，而非 queued 的水波。"""
    import time
    from monomewb.grid import status_brightness

    now = time.time()
    task = Task(id="1", label="a", progress=0, state=TaskState.QUEUED, idle_since=now)
    grid = GridState()
    grid.render_frame([task], 1000.0)
    # 有效状态是 THINKING：状态区取值应在 {0, 8}（随机亮灭），不是水波的 2~6
    vals = [grid.levels[y][0] for y in range(4)]
    assert all(v in (0, 8) for v in vals), f"期望 thinking 图案(0/8)，实际 {vals}"
