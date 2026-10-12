"""动画渲染测试（对应 SPEC.md 第 3.5 章）。"""
import pytest

from monomewb.model import Task, TaskState
from monomewb.grid import GridState, status_brightness, ALERT_BRIGHT


# ---------- status_brightness ----------

def test_done_breath_range_and_smoothness():
    # DONE 呼吸灯（v1.4）：亮度在 4~15 之间正弦起伏，且相邻小时间步变化不超过 1 级
    # （顺畅、无一卡一卡的顿挫感）
    prev = {}
    for row in range(4):
        for i in range(240):
            t = i * 0.01  # 10ms 步进（比 30fps 更密）
            b = status_brightness(TaskState.DONE, row, 0, t)
            assert 4 <= b <= ALERT_BRIGHT
            if row in prev:
                assert abs(b - prev[row]) <= 1, f"呼吸不顺畅: row={row} t={t} {prev[row]}->{b}"
            prev[row] = b


def test_done_breath_is_synchronized_and_periodic():
    # 4 点同步（row 无关），周期 2.4s
    p = 2.4
    for t in [0.0, 0.3, 0.6, 1.1, 2.0]:
        vals = {status_brightness(TaskState.DONE, row, 0, t) for row in range(4)}
        assert len(vals) == 1, f"呼吸应 4 点同步, t={t}: {vals}"
        # 浮点边界允许 ±1 级量化误差
        assert abs(status_brightness(TaskState.DONE, 0, 0, t)
                   - status_brightness(TaskState.DONE, 0, 0, t + p)) <= 1


def test_noise_stays_within_range():
    # QUEUED 水波亮度在 1~4 之间（次要状态，刻意压低于 THINKING(8)/WORKING(12)）
    for row in range(4):
        for t in [i * 0.05 for i in range(80)]:
            b = status_brightness(TaskState.QUEUED, row, 0, t)
            assert 1 <= b <= 4, f"QUEUED row={row} at t={t}: {b} out of [1,4]"


def test_noise_varies_over_time():
    # 水波亮度应随时间平滑变化（非恒定）
    vals = {status_brightness(TaskState.QUEUED, 0, 0, t) for t in [0.0, 1.0, 2.0, 3.0, 4.0]}
    assert len(vals) > 1, "QUEUED 水波亮度应随时间变化"


def test_noise_actually_flows_at_real_frame_rate():
    """水波在真实帧率下必须明显流动。

    回归：旧参数 p=0.25 时，1 秒只走 1/4 个 noise 格，20fps 下连续 10 帧
    亮度完全不变（视觉上凝固），已改为正弦行波 + 更快波速。
    """
    fps = 20
    frames = [
        tuple(status_brightness(TaskState.QUEUED, r, 0, i / fps) for r in range(4))
        for i in range(fps)  # 1 秒
    ]
    changes = sum(1 for a, b in zip(frames, frames[1:]) if a != b)
    assert changes >= 8, f"1 秒内仅变化 {changes} 帧，水波看起来会像静止"


def test_noise_is_dim_than_other_states():
    """水波峰值应明显低于 THINKING/WORKING，避免次要状态抢视觉焦点。"""
    peak = max(
        status_brightness(TaskState.QUEUED, r, 0, i * 0.07)
        for i in range(40)
        for r in range(4)
    )
    think_peak = max(
        status_brightness(TaskState.THINKING, r, 0, i * 0.07)
        for i in range(40)
        for r in range(4)
    )
    assert peak < think_peak, f"水波峰值 {peak} 应低于 THINKING 峰值 {think_peak}"


def test_noise_has_spatial_phase_shift():
    """相邻列应有相位差（波在横向流动），否则整片 grid 会同步闪、不像水。"""
    t = 3.0
    col_patterns = [
        tuple(status_brightness(TaskState.QUEUED, r, c, t) for r in range(4))
        for c in range(8)
    ]
    assert len(set(col_patterns)) >= 4, "各列图案过于一致，缺少横向流动感"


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
    # BLOCKED 闪 0~15；4 点同步（row 不影响）
    for state, hi in [(TaskState.BLOCKED, ALERT_BRIGHT)]:
        for row in range(4):
            for t in [i * 0.05 for i in range(60)]:
                b = status_brightness(state, row, 0, t)
                assert b in (0, hi), f"{state} row={row} at t={t}: {b} not in {{0,{hi}}}"


def test_error_renders_as_idle_wave():
    # ERROR（用户主动停止）不再是 3Hz 快闪：回到空闲水波，与 QUEUED 完全一致（v1.3）
    for row in range(4):
        for t in [0.0, 0.13, 0.37, 0.9, 1.1, 2.7]:
            assert status_brightness(TaskState.ERROR, row, 0, t) == \
                   status_brightness(TaskState.QUEUED, row, 0, t)
    # 且确实是流动的水波（非常量、亮度在 1~4 区间）
    vals = {status_brightness(TaskState.ERROR, row, 0, t)
            for row in range(4) for t in [i * 0.1 for i in range(20)]}
    assert len(vals) > 1, "ERROR 水波应随时间流动（非常量）"
    assert all(1 <= v <= 4 for v in vals), f"ERROR 水波亮度应在 1~4，实际 {vals}"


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

def test_render_frame_done_breath_mid_brightness():
    # DONE 呼吸中值附近：render_frame 状态区亮度在呼吸范围内
    task = Task(id="1", label="w", progress=3, state=TaskState.DONE)
    g = GridState()
    g.render_frame([task], 0.6)  # t=0.6s = 1/4 周期，正弦峰值
    for row in range(4):
        assert 4 <= g.levels[row][0] <= 15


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
    # 上一帧的任务渲染被清空；全空后每列只剩新建区底标（语音/发送）
    for x in range(16):
        assert grid.levels[5][x] == 2
        assert grid.levels[7][x] == 3
        for y in (0, 1, 2, 3, 4, 6):
            assert grid.levels[y][x] == 0
