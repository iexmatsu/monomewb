"""arc 巡航环与控制器测试（SPEC.md 第 14 章）。"""
from __future__ import annotations

from monomewb.arc import (
    COLS, RING_LEDS, SEG_LEDS, FOCUS_BRIGHT, ring_level, _wave_level, arc_level,
    CruiseController, render_cruise_ring,
    ScrollController, ApprovalController,
    render_scroll_ring, render_approval_ring, render_subagent_ring,
)
from monomewb.grid import status_brightness, GridState, SELECT_BRIGHT, effective_state
from monomewb.model import Task, TaskState


def _tasks(states):
    """把 TaskState / None 列表转成 Task / None 列表（v2.13 起 arc 接任务）。"""
    return [
        None if s is None else Task(id=str(i), label="t", progress=0, state=s)
        for i, s in enumerate(states)
    ]


def test_render_cruise_ring_shape_and_bounds():
    ring = render_cruise_ring(_tasks([TaskState.WORKING] + [None] * 15), focus=0, t=1.0)
    assert len(ring) == RING_LEDS
    assert all(0 <= v <= 15 for v in ring)


def test_render_cruise_ring_mirrors_grid_frame_exactly():
    """v2.13：整块 ring 0 与 grid 同一时刻的帧逐格相等（同源 = 真同步）。"""
    states = [
        TaskState.QUEUED, TaskState.THINKING, TaskState.WORKING,
        TaskState.BLOCKED, TaskState.DONE, TaskState.ERROR,
    ] + [None] * 10
    tasks = _tasks(states)
    g = GridState()
    focus = 15  # 焦点游标会盖掉焦点段两端，比对时按游标规则替换
    for t in (0.0, 0.37, 1.25):
        g.render_frame([x for x in tasks if x is not None], t)
        ring = render_cruise_ring(tasks, focus=focus, t=t)
        for seg in range(COLS):
            task = tasks[seg]
            st = effective_state(task) if task is not None else None
            for k in range(SEG_LEDS):
                gv = g.levels[k][seg]
                expect = arc_level(st, gv) if st is not None else 0
                if seg == focus and k in (0, SEG_LEDS - 1):
                    expect = FOCUS_BRIGHT
                assert ring[seg * SEG_LEDS + k] == expect, (t, seg, k)


def test_render_cruise_ring_animation_varies_over_time():
    """与 grid 一致 = 真动画：同一状态不同时刻亮度应有变化（呼吸/追光等）。"""
    tasks = _tasks([TaskState.WORKING, TaskState.DONE] + [None] * 14)
    snapshots = {
        tuple(render_cruise_ring(tasks, focus=15, t=i * 0.3)[:2 * SEG_LEDS])
        for i in range(8)
    }
    assert len(snapshots) > 1


def test_render_cruise_ring_focus_marker_on_both_ends():
    """焦点游标在段两端（v2.13 移出中间，避免与选中标记抢位置）。"""
    t = 0.0
    ring = render_cruise_ring(_tasks([TaskState.QUEUED] * 16), focus=5, t=t)
    fstart = 5 * SEG_LEDS
    assert ring[fstart] == FOCUS_BRIGHT
    assert ring[fstart + SEG_LEDS - 1] == FOCUS_BRIGHT
    # 中间 2 颗仍是 QUEUED 水波（1~4），未被游标盖住
    assert ring[fstart + 1] == _wave_level(status_brightness(TaskState.QUEUED, 1, 5, t))
    assert ring[fstart + 2] == _wave_level(status_brightness(TaskState.QUEUED, 2, 5, t))
    assert ring[fstart + 1] < FOCUS_BRIGHT
    # 非焦点段没有满亮游标
    assert all(v < FOCUS_BRIGHT for v in ring[:fstart])
    assert all(v < FOCUS_BRIGHT for v in ring[fstart + SEG_LEDS:])


def test_render_cruise_ring_selected_segment_matches_grid_mark():
    """选中列：段中间 2 颗满亮，与 grid 3.6 的 y=1/y=2 一致。"""
    tasks = _tasks([TaskState.QUEUED, TaskState.WORKING] + [None] * 14)
    tasks[1].selected = True
    for t in (0.0, 0.9, 2.1):
        ring = render_cruise_ring(tasks, focus=15, t=t)
        start = 1 * SEG_LEDS
        assert ring[start + 1] == SELECT_BRIGHT, t
        assert ring[start + 2] == SELECT_BRIGHT, t
    # 未选中列不会被点亮标记
    ring = render_cruise_ring(tasks, focus=15, t=0.4)
    assert ring[1] != SELECT_BRIGHT


def test_render_cruise_ring_paused_task_matches_grid_idle():
    """暂停任务：arc 也要显示 QUEUED 弱静态（此前直接用 task.state，与 grid 不一致）。"""
    task = Task(id="1", label="t", progress=0, state=TaskState.WORKING, paused=True)
    ring = render_cruise_ring([task] + [None] * 15, focus=15, t=0.5)
    for k in range(SEG_LEDS):
        assert ring[k] == _wave_level(status_brightness(TaskState.QUEUED, k, 0, 0.5))


def test_render_cruise_ring_empty_segment_dark():
    ring = render_cruise_ring([None] * 16, focus=0, t=0.0)
    seg2 = ring[2 * SEG_LEDS:(2 + 1) * SEG_LEDS]
    assert seg2 == [0] * SEG_LEDS


def test_cruise_controller_delta_threshold_and_wrap():
    c = CruiseController(step=8)  # 显式小阈值验证累积逻辑（默认 16 偏钝）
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
    c = CruiseController(step=8)
    c.apply_delta(8 * 3)
    assert c.confirm() == 3
    c.sync_focus(7)
    assert c.focus == 7
    assert c.confirm() == 7
    # sync 后累积清零：残量不再影响
    c.apply_delta(7)
    assert c.focus == 7


# ---------- ring 1：回答滚轮 ----------

def test_scroll_controller_ticks_and_clamp():
    s = ScrollController(step=8)
    s.sync(1.0, 0.2)  # 在底部，视口占 20%
    # 不满阈值无 tick
    assert s.apply_delta(3) == 0
    assert s.apply_delta(5) == 1  # 累积满 8 → 1 tick 向下
    # 在底部继续向下被钳到 1.0
    assert s.fraction == 1.0
    # 反向滚动：fraction 减小（一个 tick ≈ 半个视口 = 0.1）
    assert s.apply_delta(-8) == -1
    assert abs(s.fraction - 0.9) < 1e-9
    # 一直向上滚会被钳到 0
    for _ in range(20):
        s.apply_delta(-8)
    assert s.fraction == 0.0


def test_scroll_controller_jump_bottom_and_sync():
    s = ScrollController(step=8)
    s.sync(0.3, 0.5)
    s.jump_bottom()
    assert s.fraction == 1.0
    s.apply_delta(7)              # jump 清零残量后重新累积
    assert s.apply_delta(1) == 1  # 满 8 → 1 tick（底部钳住 fraction=1.0）
    s.sync(2.0, 0.0)  # 越界输入被钳
    assert s.fraction == 1.0
    assert s.span >= 0.02


def test_render_scroll_ring_shape_and_window():
    ring = render_scroll_ring(1.0, 0.2, t=0.5)
    assert len(ring) == RING_LEDS
    assert all(0 <= v <= 15 for v in ring)
    # 亮窗存在（有高于底标的 LED）
    assert max(ring) > 1
    # span=1（全文一屏）→ 几乎整环亮
    full = render_scroll_ring(0.5, 1.0, t=0.5)
    assert sum(1 for v in full if v > 1) >= RING_LEDS - 2


# ---------- ring 2：审批选择器 ----------

def test_approval_controller_lifecycle():
    a = ApprovalController(step=8)
    assert not a.active
    assert a.confirm() is None
    assert a.apply_delta(16) == 0  # 无选项时游标恒 0

    a.set_options(["允许", "本次会话始终允许", "拒绝"])
    assert a.active
    # 不满阈值不动
    assert a.apply_delta(7) == 0
    assert a.apply_delta(1) == 1  # 满 8 → 下一项
    assert a.apply_delta(8) == 2
    assert a.apply_delta(8) == 0  # 环绕
    assert a.apply_delta(-8) == 2  # 反向环绕
    assert a.confirm() == 2

    # 选项数量变化时游标收回范围
    a.set_options(["允许", "拒绝"])
    assert a.sel == 0
    # 清空
    a.set_options([])
    assert not a.active
    assert a.confirm() is None


def test_render_approval_ring():
    # 无审批 → 整环熄灭
    assert render_approval_ring(0, 0, t=0.3) == [0] * RING_LEDS
    ring = render_approval_ring(3, 1, t=0.3)
    assert len(ring) == RING_LEDS
    assert all(0 <= v <= 15 for v in ring)
    seg = RING_LEDS // 3
    # 选中段比未选段亮
    sel_avg = sum(ring[seg:2 * seg]) / seg
    dim_avg = sum(ring[2 * seg:3 * seg]) / seg
    assert sel_avg > dim_avg


# ---------- ring 3：子 agent 监视 ----------

def test_render_subagent_ring():
    assert render_subagent_ring([], t=0.5) == [0] * RING_LEDS
    ring = render_subagent_ring(["running", "done", "error"], t=0.25)
    assert len(ring) == RING_LEDS
    assert all(0 <= v <= 15 for v in ring)
    seg = RING_LEDS // 8
    # running 段（追光）与 done 段（呼吸）有亮度
    assert max(ring[0:seg]) >= 6
    assert max(ring[seg:2 * seg]) >= 4
    # t=0.25 时 error 段在慢闪的亮半周期
    assert max(ring[2 * seg:3 * seg]) == 12
    # 未用段熄灭
    assert ring[3 * seg:] == [0] * (RING_LEDS - 3 * seg)
    # error 段在暗半周期熄灭
    dark = render_subagent_ring(["error"], t=0.75)
    assert dark[0:seg] == [0] * seg


def test_render_subagent_ring_caps_at_eight():
    ring = render_subagent_ring(["done"] * 12, t=0.6)
    assert len(ring) == RING_LEDS  # 只取最后 8 个，整环画满不越界


# ---------- ring 3：横向滚动窗口（v2.2）----------

from monomewb.arc import WindowController
from monomewb.keys import windowed
from monomewb.model import Task


def _mk_tasks(n: int) -> list[Task]:
    return [
        Task(id=f"t{i}", label=f"task{i}", progress=0, state=TaskState.QUEUED)
        for i in range(n)
    ]


def test_window_controller_threshold_and_clamp():
    w = WindowController(step=8)
    w.set_total(20)  # 最多 offset = 20-16 = 4
    assert w.apply_delta(7) == 0   # 未满阈值不动
    assert w.apply_delta(1) == 1   # 满 8 → 右移 1 列
    assert w.apply_delta(8 * 10) == 4  # 连续右移，钳制在上界 4
    assert w.apply_delta(8) == 4       # 到顶后不再越界
    assert w.apply_delta(-8) == 3      # 逆时针左移
    assert w.apply_delta(-8 * 10) == 0  # 钳制在下界 0
    assert w.apply_delta(-8) == 0


def test_window_controller_no_scroll_when_fits():
    w = WindowController(step=8)
    w.set_total(10)  # 不足一屏，不可滚动
    assert w.apply_delta(8 * 5) == 0
    w.set_total(16)  # 刚好一屏也不可滚动
    assert w.apply_delta(8 * 5) == 0


def test_window_controller_total_shrink_converges():
    w = WindowController(step=8)
    w.set_total(30)
    w.apply_delta(8 * 20)
    assert w.offset == 14
    w.set_total(18)  # 任务变少 → offset 自动收敛
    assert w.offset == 2


def test_window_controller_reset():
    w = WindowController(step=8)
    w.set_total(30)
    w.apply_delta(8 * 5)
    assert w.offset == 5
    w.reset()  # 按下回第一页
    assert w.offset == 0
    assert w.apply_delta(7) == 0  # 残量已清零


def test_windowed_view():
    tasks = _mk_tasks(20)
    assert [t.id for t in windowed(tasks, 0)] == [f"t{i}" for i in range(16)]
    assert [t.id for t in windowed(tasks, 4)] == [f"t{i}" for i in range(4, 20)]
    assert len(windowed(tasks, 4)) == 16
    # 尾部不足 16 个时按实际数量返回（空列由 to_cols 补 None）
    assert [t.id for t in windowed(tasks, 18)] == ["t18", "t19"]
    assert windowed(tasks, 0) == tasks[:16]


# ---------- 环亮度曲线（v2.16）----------

def test_ring_level_lifts_low_end():
    """低段（水波所在区间）必须被拉开，否则 arc 上看不出起伏。"""
    assert ring_level(0) == 0
    # 水波区间 1~4 至少要有 4 级跨度（原先是 1..4 共 3 级且偏暗）
    low = [ring_level(v) for v in range(1, 5)]
    assert low[0] >= 2, low
    assert low[-1] >= 6, low
    assert low == sorted(low), "必须单调不减"
    assert len(set(low)) == len(low), "水波这几级要互不相同"


def test_ring_level_keeps_endpoints_and_range():
    assert ring_level(0) == 0
    assert ring_level(15) == 15
    assert all(0 <= ring_level(v) <= 15 for v in range(16))
    # 单调不减，保证动画不会忽明忽暗地反转
    vals = [ring_level(v) for v in range(16)]
    assert vals == sorted(vals)


def test_wave_level_spreads_low_range():
    """水波必须铺开到 _WAVE_OUT，且四级互不相同（否则环上看不出流动）。"""
    from monomewb.arc import _WAVE_IN, _WAVE_OUT
    lo, hi = _WAVE_IN
    vals = [_wave_level(v) for v in range(lo, hi + 1)]
    assert vals[0] == _WAVE_OUT[0]
    assert vals[-1] == _WAVE_OUT[1]
    assert len(set(vals)) == len(vals), vals          # 四级各不相同
    assert vals == sorted(vals)                       # 单调
    # 对比度至少 5 级（原来 1~4 只有 3 级差）
    assert vals[-1] - vals[0] >= 5


def test_linear_switch_disables_all_remap(monkeypatch):
    """MONOMEWB_RING_CURVE=linear 必须把水波映射也一起关掉（否则设置形同虚设）。"""
    import monomewb.arc as arc
    monkeypatch.setattr(arc, "_RING_CURVE_ON", False)
    # 水波：不再铺开，原样透传
    assert arc.arc_level(TaskState.QUEUED, 3) == 3
    # 其余状态：整表关闭，原样透传
    assert arc.arc_level(TaskState.WORKING, 9) == 9
    # 越界仍要钳制
    assert arc.arc_level(TaskState.WORKING, 99) == 15
