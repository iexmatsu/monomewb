"""serialosc 通信层（契约见 SPEC.md 第 4 章）。

职责：
- 把 8×16 亮度帧编码成 serialosc 的 level/map 消息（两个 8×8 quad）。
- 通过可注入的 OscSender 抽象发送，便于单元测试与真机复用。

第 1 步只做「发送帧」；设备发现与按键监听留待后续迭代接入。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

GRID_WIDTH = 16
GRID_HEIGHT = 8
QUAD_SIZE = 8
DEFAULT_PREFIX = "/monome"

# serialosc 服务端口
SERVER_PORT = 12002


class OscSender(Protocol):
    """OSC 消息发送抽象，便于测试注入 fake。"""

    def send(self, address: str, args) -> None: ...


@dataclass(frozen=True)
class DeviceInfo:
    id: str
    type: str
    port: int
    prefix: str = DEFAULT_PREFIX


def encode_frame(
    levels: list[list[int]],
) -> tuple[tuple[int, int, list[int]], tuple[int, int, list[int]]]:
    """把 8×16 亮度矩阵编码为两个 8×8 quad 的 (x_off, y_off, 64值) 元组。

    返回顺序：左半 (0,0)，右半 (8,0)。每个 64 值数组为行主序。
    """
    if len(levels) != GRID_HEIGHT:
        raise ValueError(
            f"levels must have {GRID_HEIGHT} rows, got {len(levels)}"
        )
    for y, row in enumerate(levels):
        if len(row) != GRID_WIDTH:
            raise ValueError(
                f"row {y} must have {GRID_WIDTH} cols, got {len(row)}"
            )
        for v in row:
            if not isinstance(v, int) or v < 0 or v > 15:
                raise ValueError(f"level must be int in [0,15], got {v!r}")

    def quad(x_off: int) -> list[int]:
        # 行主序：对每个 y(0..7)、x(0..7) 取 levels[y][x_off + x]
        return [levels[y][x_off + x] for y in range(GRID_HEIGHT) for x in range(QUAD_SIZE)]

    left = quad(0)
    right = quad(QUAD_SIZE)
    return (0, 0, left), (QUAD_SIZE, 0, right)


class GridClient:
    """把 GridState 的帧写到 monome grid 的客户端。"""

    def __init__(self, sender: OscSender, prefix: str = DEFAULT_PREFIX):
        self._sender = sender
        self.prefix = prefix

    def send_frame(self, levels: list[list[int]]) -> None:
        """发送一帧（8×16 亮度矩阵）。"""
        quads = encode_frame(levels)
        addr = f"{self.prefix}/grid/led/level/map"
        for x_off, y_off, data in quads:
            self._sender.send(addr, [x_off, y_off] + data)
