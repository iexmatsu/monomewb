"""动画渲染测试（对应 SPEC.md 第 3.5 章）。"""
import pytest

from monomewb.model import Task, TaskState
from monomewb.grid import GridState, status_brightness, ALERT_BRIGHT


# ---------- status_brightness ----------

def test_static_states_constant_brightness():
    # DONE 是静态态，任意时刻、任意 row/col 亮度恒为 15
    for row in range(4):
        for col in range(3):
            assert status_brightness(TaskState.DONE, row, col, 0.0) == ALERT_BRIGHT
            assert status_brightness(TaskState.DONE, row, col, 999.0) == ALERT_BRIGHT


def test_noise_stays_within_range():
    # QUEUED 水波（value noise）亮度在 2~6 之间
    for row in range(4):
        for t in [i * 0.05 for i in range(80)]:
            b = status_brightness(TaskState.QUEUED, row, 0, t)
            assert 2 <= b <= 6, f"QUEUED row={row} at t={t}: {b} out of [2,6]"


def test_noise_varies_over_time():
    # 水波亮度应随时间平滑变化（非恒定）
    vals = {status_brightness(TaskState.QUEUED, 0, 0, t) for t in [0.0, 1.0, 2.0, 3.0, 4.0]}
    assert len(vals) > 1, "QUEUED 水波亮度应随时间变化"


def test_random_only_two_levels():
    # THINKING 随机亮灭：只取 0 或 8
    for row in range(4):
        for t in [i * 0.05 for i in range(40)]:
            b = status_brightness(TaskState.THINKING, row, 0, t)
            assert b in (0, 8), f"THINKING row={row} at t={t}: {b} not in {{0,8}}"


def test_random_varies_over_time():
    # 随机亮灭应随时间切换
    vals = {status_brightness(TaskState.THINKING, 0, 0, t) for t in [0.0, 0.2, 0.4, 0.6, 0.8]}
    assert len(vals) > 1, "THINKING 随机亮灭应随时间切换"


def test_marquee_stays_within_range():
    # WORKING 跑马灯亮度在 6~12 之间
    for row in range(4):
        for t in [i * 0.05 for i in range(40)]:
            b = status_brightness(TaskState.WORKING, row, 0, t)
            assert 6 <= b <= 12, f"WORKING row={row} at t={t}: {b} out of [6,12]"


def test_marquee_moves_across_rows():
    # 跑马灯：同一时刻 4 点亮度不全相同（亮格在 4 点间移动）
    for t in [0.0, 0.15, 0.3, 0.45]:
        vals = {status_brightness(TaskState.WORKING, row, 0, t) for row in range(4)}
        assert len(vals) > 1, f"t={t} 时跑马灯应形成亮格移动（不全相同）"


def test_blink_only_two_levels():
    # BLOCKED 闪 0~15，ERROR 闪 0~8；4 点同步（row 不影响）
    for state, hi in [(TaskState.BLOCKED, ALERT_BRIGHT), (TaskState.ERROR, 8)]:
        for row in range(4):
            for t in [i * 0.05 for i in range(60)]:
                b = status_brightness(state, row, 0, t)
                assert b in (0, hi), f"{state} row={row} at t={t}: {b} not in {{0,{hi}}}"


def test_blink_toggles_over_time():
    vals = {status_brightness(TaskState.BLOCKED, 0, 0, t) for t in [0.0, 0.25, 0.5, 0.75, 1.0]}
    assert vals == {0, ALERT_BRIGHT}, "blocked 方波应在 0 与 15 间切换"


def test_brightness_always_int_in_range():
    for state in TaskState:
        for row in range(4):
            for t in [0.0, 0.13, 0.37, 0.9, 1.1, 2.7]:
                b = status_brightness(state, row, 2, t)
                assert isinstance(b, int)
                assert 0 <= b <= 15


# ---------- render_frame ----------

def test_render_frame_matches_render_for_static_state():
    # DONE 态是静态的，render_frame 在任意时刻应等于 render
    task = Task(id="1", label="w", progress=3, state=TaskState.DONE)
    g1, g2 = GridState(), GridState()
    g1.render([task])
    g2.render_frame([task], 0.0)
    assert g1.levels == g2.levels


def test_render_frame_fills_status_rows():
    # 状态区 y=0~3 都应点亮，命令键 y=4（朗读）和 y=7（取消）底标
    task = Task(id="1", label="t", progress=0, state=TaskState.BLOCKED)
    grid = GridState()
    grid.render_frame([task], 0.0)  # sin(0)=0 -> 亮
    for row in range(4):
        assert grid.levels[row][0] == ALERT_BRIGHT
    assert grid.levels[4][0] == 8   # speak
    assert grid.levels[5][0] == 5   # voice
    assert grid.levels[6][0] == 6   # cancel
    assert grid.levels[7][0] == 7   # send


def test_render_frame_clears_previous_frame():
    grid = GridState()
    grid.render_frame([Task(id="1", label="a", progress=1, state=TaskState.THINKING)], 0.0)
    grid.render_frame([], 1.0)
    assert all(v == 0 for row in grid.levels for v in row)
