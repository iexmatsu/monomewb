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
  段动画复刻列状态（跑马灯/呼吸/慢闪/水波），亮游标 = 巡航焦点；
  转动旋钮 0 移动焦点，按下切入该会话（等价 grid 按列 select）。
- ring 1~3 预留给滚轮/审批/子 agent 监视（后续迭代）。
"""
from __future__ import annotations

import math
import socket
import time

from pythonosc import udp_client, osc_message_builder, osc_message

from .model import Task, TaskState
from .serial import SERVER_PORT, DEFAULT_PREFIX

RING_COUNT = 4          # 旋钮数
RING_LEDS = 64          # 每环 LED 数
COLS = 16               # grid 列数 = 巡航段数
SEG_LEDS = RING_LEDS // COLS  # 每段 LED 数（4）

# 巡航环各状态的段内动画参数（与 grid 的状态语义对齐，但适配环形小段）
# QUEUED/ERROR=微光水波、THINKING=随机亮灭、WORKING=追光、BLOCKED=慢闪、DONE=呼吸
_CRUISE_BASE: dict[TaskState, tuple[int, int]] = {
    TaskState.QUEUED: (1, 3),
    TaskState.THINKING: (0, 8),
    TaskState.WORKING: (6, 12),
    TaskState.BLOCKED: (0, 15),
    TaskState.DONE: (4, 15),
    TaskState.ERROR: (1, 3),
}

# 焦点游标亮度（叠加在段动画之上）
FOCUS_BRIGHT = 15


def _hash_noise(seed: int, t_bucket: int) -> int:
    """确定性伪随机（THINKING 段用），同 grid 的电子管矩阵思路。"""
    x = (seed * 2654435761 + t_bucket * 40503) & 0xFFFFFFFF
    x ^= x >> 13
    x = (x * 1274126177) & 0xFFFFFFFF
    x ^= x >> 16
    return x


def segment_brightness(state: TaskState, seg: int, t: float) -> int:
    """巡航环第 seg 段（4 颗 LED）在 t 时刻的基准亮度（不含焦点游标）。"""
    lo, hi = _CRUISE_BASE[state]
    if state is TaskState.DONE:
        # 呼吸：整段同步正弦（2.4s 周期，与 grid 一致）
        v = (math.sin(2.0 * math.pi * t / 2.4) + 1.0) / 2.0
        return lo + round((hi - lo) * v)
    if state is TaskState.BLOCKED:
        return hi if (t % 1.0) < 0.5 else lo
    if state is TaskState.WORKING:
        # 追光：亮点沿环流动（每段相位错开）
        phase = (t * 1.5 - seg * 0.06) % 1.0
        v = max(0.0, math.sin(2.0 * math.pi * phase))
        return lo + round((hi - lo) * v)
    if state is TaskState.THINKING:
        bucket = int(t * 8)
        return hi if _hash_noise(seg, bucket) % 3 == 0 else lo
    # QUEUED / ERROR：微光 + 缓慢波动
    v = (math.sin(2.0 * math.pi * (t * 0.35 - seg * 0.05)) + 1.0) / 2.0
    return lo + round((hi - lo) * v)


def render_cruise_ring(
    col_states: list[TaskState | None],
    focus: int,
    t: float,
) -> list[int]:
    """渲染巡航环（ring 0）：16 段 × 4 LED，焦点段叠加亮游标。

    col_states[i] = 第 i 列任务状态（None=空列，画 0/1 微光占位）。
    返回 64 级亮度列表。
    """
    ring = [0] * RING_LEDS
    for seg in range(COLS):
        state = col_states[seg]
        if state is None:
            base = 1  # 空列占位微光
        else:
            base = segment_brightness(state, seg, t)
        start = seg * SEG_LEDS
        for k in range(SEG_LEDS):
            ring[start + k] = base
    # 焦点游标：焦点段的 4 颗全亮（空列也可聚焦——等价 grid 空列新建）
    fstart = (focus % COLS) * SEG_LEDS
    for k in range(SEG_LEDS):
        ring[fstart + k] = FOCUS_BRIGHT
    return ring


class CruiseController:
    """会话巡航（旋钮 0）纯逻辑：转动移焦点，按下确认。

    增量累积制：arc 每格物理 detent 报若干 delta（实测通常 ±1~±4/格，
    与转速有关），累积满 _STEP 步进一格焦点，避免轻碰乱跳。
    """

    _STEP = 8  # 累积多少 delta 步进一格焦点

    def __init__(self) -> None:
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

    def connect(self, dev_port: int | None = None) -> None:
        """连接 arc。dev_port 缺省时自行 discover 并挑 type 含 "arc" 的设备。"""
        if dev_port is None:
            devices = self.discover()
            arc = next((d for d in devices if "arc" in d[1].lower()), None)
            if arc is None:
                raise RuntimeError("未发现 monome arc（是否已插入？）")
            self.dev_id, self.dev_type, dev_port = arc
        self.dev_port = dev_port

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self.listen_port = self._sock.getsockname()[1]
        self._sock.settimeout(0.005)  # 近非阻塞，同 grid
        self._sender = udp_client.SimpleUDPClient("127.0.0.1", self.dev_port)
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
        except socket.timeout:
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
