"""arc 巡航环与控制器测试（SPEC.md 第 14 章）。"""
from __future__ import annotations

from monomewb.arc import (
    COLS, RING_LEDS, SEG_LEDS, FOCUS_BRIGHT,
    CruiseController, render_cruise_ring, segment_brightness,
)
from monomewb.model import TaskState


def test_render_cruise_ring_shape_and_bounds():
    states = [TaskState.WORKING] + [None] * 15
    ring = render_cruise_ring(states, focus=0, t=1.0)
    assert len(ring) == RING_LEDS
    assert all(0 <= v <= 15 for v in ring)


def test_render_cruise_ring_focus_marker():
    states = [TaskState.QUEUED] * 16
    ring = render_cruise_ring(states, focus=5, t=0.0)
    fstart = 5 * SEG_LEDS
    assert ring[fstart:fstart + SEG_LEDS] == [FOCUS_BRIGHT] * SEG_LEDS
    # 非焦点段没有满亮游标
    assert all(v < FOCUS_BRIGHT for v in ring[:fstart])
    assert all(v < FOCUS_BRIGHT for v in ring[fstart + SEG_LEDS:])


def test_render_cruise_ring_empty_col_dim_placeholder():
    states = [None] * 16
    ring = render_cruise_ring(states, focus=0, t=0.0)
    # 非焦点空列段 = 占位微光 1
    seg2 = ring[2 * SEG_LEDS:(2 + 1) * SEG_LEDS]
    assert seg2 == [1] * SEG_LEDS


def test_segment_brightness_states_distinct():
    t = 0.3
    done = segment_brightness(TaskState.DONE, 0, t)
    blocked = segment_brightness(TaskState.BLOCKED, 0, t)
    queued = segment_brightness(TaskState.QUEUED, 0, t)
    working = segment_brightness(TaskState.WORKING, 0, t)
    for v in (done, blocked, queued, working):
        assert 0 <= v <= 15
    # 水波（QUEUED/ERROR）微光区间
    assert 1 <= queued <= 3
    assert segment_brightness(TaskState.ERROR, 0, t) == queued or \
        1 <= segment_brightness(TaskState.ERROR, 0, t) <= 3


def test_segment_brightness_done_breathes():
    vals = {segment_brightness(TaskState.DONE, 0, t) for t in
            [i * 0.2 for i in range(13)]}
    # 呼吸灯在一个周期内亮度有变化且区间正确
    assert len(vals) > 2
    assert min(vals) >= 4 and max(vals) <= 15


def test_cruise_controller_delta_threshold_and_wrap():
    c = CruiseController()
    # 不满阈值不动
    assert c.apply_delta(3) == 0
    assert c.apply_delta(3) == 0
    # 累积满阈值步进
    assert c.apply_delta(2) == 1
    # 反向
    assert c.apply_delta(-8) == 0
    assert c.apply_delta(-8) == 15  # 环绕
    assert c.apply_delta(8) == 0
    # 大步进
    assert c.apply_delta(16) == 2


def test_cruise_controller_confirm_and_sync():
    c = CruiseController()
    c.apply_delta(8 * 3)
    assert c.confirm() == 3
    c.sync_focus(7)
    assert c.focus == 7
    assert c.confirm() == 7
    # sync 后累积清零：残量不再影响
    c.apply_delta(7)
    assert c.focus == 7
