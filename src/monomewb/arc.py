"""monome arc 接入：4 旋钮 × 64 LED 环（契约见 SPEC.md 第 14 章）。

硬件与协议（serialosc，与 grid 同源）：
- 设备枚举：/serialosc/list 每个设备一条回复（dev_type 如 "monome arc"）。
- 环渲染：/ring/map <n> <l0..l63>（n=旋钮 0-3，64 级亮度 0-15）；
  /ring/all <n> <l> 整环同亮度。
- 旋钮事件：<prefix>/enc/delta <n> <delta>（转动增量，正=顺时针）；
  按下事件：<prefix>/enc/key <n> <state>（1=按下 0=抬起）。

设计定位（与 grid 互补）：
- grid = 离散状态总览 + 点按；arc = 循环浏览 + 连续调节 + 环形进度。
- ring 0 = 会话巡航环：grid 的 16 列映射为 16 段（每段 4 颗 LED），
  段的 4 颗 LED 与 grid 该列状态区的 4 格动画**同源同相**（都基于
  `status_brightness`），亮度再经 `arc_level()` 换算（固件的 16 级低段
  不可靠，需要铺开，详见该函数）；亮游标 = 巡航焦点；
  转动旋钮 0 移动焦点，按下切入该会话（等价 grid 按列 select）。
- ring 1 = 回答滚轮：转动滚动当前会话的对话视图（.cr-message-list），
  按下跳到底部；环上亮窗 = 视口在全文中的位置与比例。
- ring 2 = 审批选择器：屏幕上出现审批卡片
  （.conversation-high-credit-approval__option）时点亮，转动在选项间移动
  游标，按下点击确认；无审批时熄灭。
- ring 3 = 子 agent 监视 + 横向窗口滚动：显示焦点会话的子 agent 状态
  （8 段，运行=追光、完成=呼吸、失败=慢闪）；转动 = 平移 grid 的 16 列
  显示窗口（任务超过 16 个时浏览全部，两端钳制不环绕），按下 = 回到
  第一页（WindowController）。
"""
from __future__ import annotations

import math
import os
import socket
import time

from pythonosc import udp_client, osc_message_builder, osc_message

from .grid import status_brightness, effective_state, SELECT_BRIGHT, SELECT_MARK_ROWS

from .model import Task, TaskState
from .serial import SERVER_PORT, DEFAULT_PREFIX

RING_COUNT = 4          # 旋钮数
RING_LEDS = 64          # 每环 LED 数
COLS = 16               # grid 列数 = 巡航段数
SEG_LEDS = RING_LEDS // COLS  # 每段 LED 数（4）

# 焦点游标亮度：盖在该段两端（k=0 / k=3）上常亮，表示旋钮 0 的当前指向。
# 中间两颗留给「选中列标记」，两者位置分开才不互相遮挡（见 SPEC 14.3）。
FOCUS_BRIGHT = 15

# 环亮度整表映射（v2.16）：
# monome 只有 16 级亮度，grid 的动画值直接发到环上时，低段差异在环形灯上偏弱。
# 这里做一次固定表重映射（低段斜率放大、高段压到 8..15）。
# 注意：**QUEUED / ERROR 的水波不走这张表**——它们有专门的 _wave_level()
# （固件低段不单调，需要单独铺开到中段），见下方 v2.17 说明。
#   THINKING 随机亮灭 0~8  → 0~10
#   WORKING 跑马灯 6~12    → 9~13（仍有 5 级对比）
#   DONE    呼吸  4~15     → 6~15（呼吸完整）
#   BLOCKED 闪烁  0/15     → 0/15（不变）
# 端点与单调性保持不变。
# 环境变量 MONOMEWB_RING_CURVE=linear 可整体关闭（水波映射一并关闭）。
_RING_CURVE = (0, 2, 3, 5, 6, 8, 9, 9, 10, 11, 12, 12, 13, 14, 15, 15)
_RING_CURVE_ON = os.environ.get("MONOMEWB_RING_CURVE", "boost").lower() != "linear"


def _clamp15(v: int) -> int:
    return 0 if v < 0 else (15 if v > 15 else v)


# 水波区间单独铺开（v2.17）：
# geekdynake 固件为 RGB LED 重写了驱动，实测 16 级亮度**低段不单调**
# （最暗的反而比次暗的亮）、高段又饱和，导致 monomewb 的 QUEUED 水波
# （原本只有 1~4 三级差）在环上几乎看不出流动。
# 把输入 1..4 线性铺到输出 3..9：避开 0~2 的乱区和 10~15 的饱和区，
# 对比度从 3 级提到 6 级。
# _WAVE_IN 必须与 grid.py 的 _ANIMATION[QUEUED] = ("noise", 1, 4, ...) 保持一致，
# 那边改了这里要跟着改（有测试守护：test_wave_level_spreads_low_range）。
_WAVE_IN = (1, 4)
_WAVE_OUT = (3, 9)


def _wave_level(raw: int) -> int:
    """把水波原始亮度（1~4）铺开到 _WAVE_OUT 区间。"""
    if not _RING_CURVE_ON:
        return _clamp15(raw)
    lo, hi = _WAVE_IN
    olo, ohi = _WAVE_OUT
    if raw <= lo:
        return olo
    if raw >= hi:
        return ohi
    return olo + round((raw - lo) * (ohi - olo) / (hi - lo))


def ring_level(v: int) -> int:
    """整表映射：grid 的 0–15 亮度 → 环上输出（水波不用这个，见 arc_level）。"""
    v = _clamp15(v)
    return _RING_CURVE[v] if _RING_CURVE_ON else v


def arc_level(state: TaskState, raw: int) -> int:
    """统一的换算入口：状态亮度 → 环上实际输出。

    把「哪个状态走哪条映射」集中在这里，渲染循环里不再散落 if/else。
    """
    if state in (TaskState.QUEUED, TaskState.ERROR):
        return _wave_level(raw)   # 水波：单独铺开，避开固件坏区
    return ring_level(raw)        # 其余状态：整表映射


def render_cruise_ring(
    col_tasks: list[Task | None],
    focus: int,
    t: float,
) -> list[int]:
    """渲染巡航环（ring 0）：16 段 × 4 LED，焦点段两端 2 颗作游标。

    col_tasks[i] = 第 i 列任务（None=空列，完全不点亮）。
    返回 64 级亮度列表。

    v2.5：段的 4 颗 LED **逐点镜像 grid 对应列的状态区 4 格**——
    段 seg 的第 k 颗 LED = grid.status_brightness(state, row=k, col=seg, t)，
    水波/随机亮灭/跑马灯/慢闪/呼吸与 grid 完全同步同相。

    v2.13 与 grid 严格同源：
    - 状态用 `effective_state(task)`（含暂停→QUEUED、空闲宽限期→THINKING），
      与 grid.render_frame 走同一个函数，避免两块硬件显示不同状态。
    - 选中列：段中间 2 颗（k=1,2）= SELECT_BRIGHT 恒亮，与 grid 3.6 的
      y=1/y=2 标记完全一致。
    - 焦点游标改到**两端**（k=0, k=3）：中间已被选中标记占用，
      同位置会无法区分"选中"和"旋钮指针"。

    v2.16/v2.17：亮度不再直接透传，统一经 `arc_level(state, raw)` 换算——
    水波单独铺开到中段，其余状态走整表曲线（原因见该函数上方注释）。
    """
    ring = [0] * RING_LEDS
    for seg in range(COLS):
        task = col_tasks[seg] if seg < len(col_tasks) else None
        start = seg * SEG_LEDS
        if task is None:
            continue  # 空段保持灭（ring 已初始化为 0）
        state = effective_state(task)
        for k in range(SEG_LEDS):
            # LED k ↔ grid 状态区第 k 行（y=k），列 = seg
            ring[start + k] = arc_level(state, status_brightness(state, k, seg, t))
        # 选中列标记：与 grid 的 y=1/y=2 恒亮保持一致
        if task.selected:
            for k in SELECT_MARK_ROWS:
                ring[start + k] = SELECT_BRIGHT
    # 焦点游标：两端 2 颗常亮（空列也可聚焦——等价 grid 空列新建）
    fstart = (focus % COLS) * SEG_LEDS
    ring[fstart] = FOCUS_BRIGHT
    ring[fstart + SEG_LEDS - 1] = FOCUS_BRIGHT
    return ring


class CruiseController:
    """会话巡航（旋钮 0）纯逻辑：转动移焦点，按下确认。

    增量累积制：arc 每格物理 detent 报若干 delta（实测通常 ±1~±4/格，
    与转速有关），累积满 _STEP 步进一格焦点，避免轻碰乱跳。
    _STEP 越大越"钝"（拧同样角度移动的格数越少）。
    """

    _STEP = 16  # 累积多少 delta 步进一格焦点（v1.9：8→16，用户反馈太敏感）

    def __init__(self, step: int | None = None) -> None:
        if step is not None:
            self._STEP = max(1, step)
        self.focus = 0
        self._acc = 0

    def apply_delta(self, delta: int) -> int:
        """累积转动增量，返回新的焦点列（0-15，环绕）。"""
        self._acc += delta
        while self._acc >= self._STEP:
            self._acc -= self._STEP
            self.focus = (self.focus + 1) % COLS
        while self._acc <= -self._STEP:
            self._acc += self._STEP
            self.focus = (self.focus - 1) % COLS
        return self.focus

    def confirm(self) -> int:
        """按下确认，返回当前焦点列（由调用方决定 select 还是 new）。"""
        return self.focus

    def sync_focus(self, col: int) -> None:
        """外部同步焦点（如 grid 按键切会话后，巡航焦点跟随）。"""
        self.focus = col % COLS
        self._acc = 0


# ---------- ring 1：回答滚轮 ----------

# 滚动指示亮度
_SCROLL_BASE = 1    # 整环底标
_SCROLL_WINDOW = 12  # 视口亮窗


class ScrollController:
    """回答滚轮（旋钮 1）纯逻辑：转动累积成滚动步进，维护视口位置。

    与巡航同为增量累积制。每次满 _STEP 产生一个滚动 tick（由调用方换算成
    像素发给 CDP）。fraction/span 由 CDP 轮询校正（真实 scrollTop），
    转动时本地先乐观更新（动画即时反馈，不等 CDP 往返）。
    _STEP 越大越"钝"。
    """

    _STEP = 16  # 累积多少 delta 产生一个滚动 tick（v1.9：8→16，用户反馈太敏感）

    def __init__(self, step: int | None = None) -> None:
        if step is not None:
            self._STEP = max(1, step)
        self.fraction = 1.0     # 视口位置 0=顶 1=底（默认在底部，会话常态）
        self.span = 0.1         # 视口占全文比例 0..1
        self.viewport_px = 800  # 视口像素高（CDP 轮询校正；用于 tick→像素换算）
        self._acc = 0

    def apply_delta(self, delta: int) -> int:
        """累积转动增量，返回本次产生的滚动 tick 数（正=向下/顺时针对应向下）。

        arc 顺时针 = delta 为正；对话视图"顺时针向下滚"符合直觉。
        """
        self._acc += delta
        ticks = 0
        while self._acc >= self._STEP:
            self._acc -= self._STEP
            ticks += 1
        while self._acc <= -self._STEP:
            self._acc += self._STEP
            ticks -= 1
        if ticks:
            # 乐观更新：一个 tick 约滚动半个视口（与 daemon 的像素换算一致）
            step_frac = 0.5 * self.span
            self.fraction = max(0.0, min(1.0, self.fraction + ticks * step_frac))
        return ticks

    def jump_bottom(self) -> None:
        """按下跳到底部（本地立即到底，CDP 随后校正）。"""
        self.fraction = 1.0
        self._acc = 0

    def sync(self, fraction: float, span: float) -> None:
        """CDP 轮询校正真实滚动位置。"""
        self.fraction = max(0.0, min(1.0, fraction))
        self.span = max(0.02, min(1.0, span))


def render_scroll_ring(fraction: float, span: float, t: float) -> list[int]:
    """渲染滚轮环（ring 1）：亮窗 = 视口位置与大小。

    亮窗宽度 ∝ span（视口/全文），位置 ∝ fraction；亮度带缓慢呼吸，
    提示"这个环是活的"。
    """
    ring = [_SCROLL_BASE] * RING_LEDS
    width = max(4, round(span * RING_LEDS))
    # fraction 是视口中心位置
    center = fraction * (RING_LEDS - 1)
    start = round(center - width / 2)
    breath = 0.75 + 0.25 * math.sin(2.0 * math.pi * t / 2.0)
    level = max(1, round(_SCROLL_WINDOW * breath))
    for k in range(width):
        ring[(start + k) % RING_LEDS] = level
    return ring


# ---------- ring 2：审批选择器 ----------

_APPROVAL_OPT_DIM = 3    # 未选中选项段
_APPROVAL_SEL_HI = 15    # 选中选项段峰值


class ApprovalController:
    """审批选择器（旋钮 2）纯逻辑：选项列表 + 游标。

    options 由 CDP 轮询填入（屏幕上审批卡片的选项文字列表）；
    转动移动游标（环绕），按下确认（由调用方发 CDP 点击）。
    """

    _STEP = 16  # 累积多少 delta 步进一个选项（v1.9：8→16，与其他环一致）

    def __init__(self, step: int | None = None) -> None:
        if step is not None:
            self._STEP = max(1, step)
        self.options: list[str] = []
        self.sel = 0
        self._acc = 0

    @property
    def active(self) -> bool:
        return bool(self.options)

    def set_options(self, options: list[str]) -> None:
        """CDP 轮询更新选项列表；数量变化时游标收进范围内。"""
        self.options = list(options)
        if not self.options:
            self.sel = 0
            self._acc = 0
        else:
            self.sel %= len(self.options)

    def apply_delta(self, delta: int) -> int:
        """累积转动增量移动游标，返回新游标（无选项时恒 0）。"""
        if not self.options:
            return 0
        self._acc += delta
        while self._acc >= self._STEP:
            self._acc -= self._STEP
            self.sel = (self.sel + 1) % len(self.options)
        while self._acc <= -self._STEP:
            self._acc += self._STEP
            self.sel = (self.sel - 1) % len(self.options)
        return self.sel

    def confirm(self) -> int | None:
        """按下确认，返回被选选项下标；无选项返回 None。"""
        if not self.options:
            return None
        return self.sel

    def clear(self) -> None:
        """确认后乐观清空（CDP 轮询会按真实状态再填）。"""
        self.options = []
        self.sel = 0
        self._acc = 0


def render_approval_ring(option_count: int, sel: int, t: float) -> list[int]:
    """渲染审批环（ring 2）：N 个选项均分圆环，选中段呼吸高亮。

    option_count=0（无审批）整环熄灭。
    """
    ring = [0] * RING_LEDS
    if option_count <= 0:
        return ring
    seg = RING_LEDS / option_count
    breath = (math.sin(2.0 * math.pi * t / 1.2) + 1.0) / 2.0
    sel_level = round(9 + (_APPROVAL_SEL_HI - 9) * breath)
    for i in range(option_count):
        start = round(i * seg)
        end = round((i + 1) * seg)
        level = sel_level if i == sel else _APPROVAL_OPT_DIM
        for k in range(start, end):
            ring[k % RING_LEDS] = level
    return ring


# ---------- ring 3：子 agent 监视 + 横向窗口滚动 ----------


class WindowController:
    """grid 横向滚动窗口（旋钮 3 转动）纯逻辑。

    任务列表可以超过 16 个，grid/巡航环一次只显示 16 列；
    offset 表示当前窗口左边缘在任务列表中的下标。
    转动满 step 偏移 1 列（不环绕），两端钳制；任务总数变化时自动收敛。
    """

    _STEP = 16  # 累积多少 delta 滚动 1 列（与巡航环灵敏度一致）

    def __init__(self, step: int | None = None, width: int = COLS) -> None:
        if step is not None:
            self._STEP = max(1, step)
        self.width = width
        self.offset = 0
        self._total = 0
        self._acc = 0

    def set_total(self, n: int) -> None:
        """任务总数变化时调用：钳制 offset 到合法范围。"""
        self._total = max(0, n)
        max_off = max(0, self._total - self.width)
        if self.offset > max_off:
            self.offset = max_off
            self._acc = 0

    def apply_delta(self, delta: int) -> int:
        """累积转动增量，返回新的 offset。顺时针（正）= 窗口右移。"""
        max_off = max(0, self._total - self.width)
        self._acc += delta
        while self._acc >= self._STEP:
            self._acc -= self._STEP
            if self.offset < max_off:
                self.offset += 1
        while self._acc <= -self._STEP:
            self._acc += self._STEP
            if self.offset > 0:
                self.offset -= 1
        return self.offset

    def reset(self) -> None:
        """按下：跳回第一页（offset=0）。"""
        self.offset = 0
        self._acc = 0


_SUBAGENT_SEGS = 8                 # 最多显示 8 个子 agent
_SUBAGENT_SEG_LEDS = RING_LEDS // _SUBAGENT_SEGS  # 每段 8 颗


def render_subagent_ring(statuses: list[str], t: float) -> list[int]:
    """渲染子 agent 监视环（ring 3）。

    statuses: "running" / "done" / "error" 列表（旧→新），最多取最后 8 个，
    每个占一段（8 颗 LED）：running=追光（6-12）、done=呼吸（4-10）、
    error=慢闪（0-12，1Hz）；空段与空列表熄灭。
    """
    ring = [0] * RING_LEDS
    shown = statuses[-_SUBAGENT_SEGS:]
    for seg_idx, status in enumerate(shown):
        start = seg_idx * _SUBAGENT_SEG_LEDS
        if status == "running":
            # 追光：亮点沿段流动（与巡航 WORKING 语义一致）
            phase = (t * 1.5 - seg_idx * 0.13) % 1.0
            v = max(0.0, math.sin(2.0 * math.pi * phase))
            level = 6 + round(6 * v)
        elif status == "done":
            v = (math.sin(2.0 * math.pi * t / 2.4) + 1.0) / 2.0
            level = 4 + round(6 * v)
        elif status == "error":
            level = 12 if (t % 1.0) < 0.5 else 0
        else:
            continue
        for k in range(_SUBAGENT_SEG_LEDS):
            ring[start + k] = level
    return ring


class ArcConnection:
    """管理与 monome arc 的连接（发现 + 发环帧 + 收旋钮事件）。

    与 MonomeConnection 同一套握手，但 dev_type 匹配 "arc"，
    事件地址为 <prefix>/enc/delta 与 <prefix>/enc/key。
    """

    def __init__(self, prefix: str = DEFAULT_PREFIX):
        self.prefix = prefix
        self.dev_id = ""
        self.dev_type = ""
        self.dev_port = 0
        self.listen_port = 0
        self._sock: socket.socket | None = None
        self._sender: udp_client.SimpleUDPClient | None = None

    @staticmethod
    def discover(timeout: float = 1.0) -> list[tuple[str, str, int]]:
        """枚举所有 monome 设备，返回 [(id, type, port), ...]。"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("127.0.0.1", 0))
            listen = sock.getsockname()[1]
            msg = osc_message_builder.OscMessageBuilder("/serialosc/list")
            msg.add_arg("127.0.0.1")
            msg.add_arg(listen)
            sock.sendto(msg.build().dgram, ("127.0.0.1", SERVER_PORT))
            sock.settimeout(timeout)
            devices: list[tuple[str, str, int]] = []
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    resp, _ = sock.recvfrom(65536)
                except socket.timeout:
                    break
                try:
                    m = osc_message.OscMessage(resp)
                except Exception:  # noqa: BLE001
                    continue
                if m.address == "/serialosc/device" and len(m.params) >= 3:
                    devices.append(
                        (str(m.params[0]), str(m.params[1]), int(m.params[2]))
                    )
            return devices
        finally:
            sock.close()

    def connect(self, dev_port: int | None = None, discover_timeout: float = 1.0) -> None:
        """连接 arc。dev_port 缺省时自行 discover 并挑 type 含 "arc" 的设备。

        discover_timeout 可调小以支持主循环里的热插拔重试（回环 UDP 通常 <10ms 就回）。
        """
        if dev_port is None:
            devices = self.discover(timeout=discover_timeout)
            arc = next((d for d in devices if "arc" in d[1].lower()), None)
            if arc is None:
                raise RuntimeError("未发现 monome arc（是否已插入？）")
            self.dev_id, self.dev_type, dev_port = arc
        self.dev_port = dev_port

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self.listen_port = self._sock.getsockname()[1]
        # v2.15：非阻塞（原 settimeout(0.005) 会让每帧排空循环固定白等 5ms）
        self._sock.setblocking(False)
        self._sender = udp_client.SimpleUDPClient("127.0.0.1", self.dev_port)
        self.reassert_port()

    def reassert_port(self) -> None:
        """重新声明事件端口与 prefix（v2.13 保活）。

        与 grid 同一机制：serialosc 的端口注册会被设备重枚举 / serialoscd 重启 /
        其他客户端后注册覆盖。失效后**环照常能画（发送不需要注册），
        但旋钮事件被静默丢弃**——症状是「有灯但拧了没反应」。
        实测重发只会被设备回显 `/sys/port`，不产生假事件。
        """
        assert self._sender is not None
        self._sender.send_message("/sys/port", [self.listen_port])
        self._sender.send_message("/sys/prefix", [self.prefix])

    def send_ring(self, n: int, levels: list[int]) -> None:
        """画第 n 环（64 级亮度）。"""
        assert self._sender is not None
        assert len(levels) == RING_LEDS
        self._sender.send_message(
            f"{self.prefix}/ring/map", [n] + [max(0, min(15, v)) for v in levels]
        )

    def clear(self) -> None:
        """四环全灭。"""
        assert self._sender is not None
        for n in range(RING_COUNT):
            self._sender.send_message(f"{self.prefix}/ring/all", [n, 0])

    def poll_enc(self) -> tuple[str, int, int] | None:
        """非阻塞取一条旋钮事件。

        返回 ("delta", n, delta) / ("key", n, state)，无则 None。
        """
        assert self._sock is not None
        try:
            data, _ = self._sock.recvfrom(65536)
        except (socket.timeout, BlockingIOError):
            return None
        try:
            m = osc_message.OscMessage(data)
        except Exception:  # noqa: BLE001
            return None
        if m.address == f"{self.prefix}/enc/delta":
            return ("delta", int(m.params[0]), int(m.params[1]))
        if m.address == f"{self.prefix}/enc/key":
            return ("key", int(m.params[0]), int(m.params[1]))
        return None

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
