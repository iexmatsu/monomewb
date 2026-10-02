"""serialosc 通信层测试（对应 SPEC.md 第 4 章）。"""
import pytest

from monomewb.serial import (
    encode_frame,
    GridClient,
    OscSender,
    DeviceInfo,
)


# ---------- encode_frame：帧编码纯函数 ----------

def test_encode_frame_returns_two_quads():
    # 空帧
    levels = [[0] * 16 for _ in range(8)]
    quads = encode_frame(levels)
    assert len(quads) == 2
    (x_off0, y_off0, left64), (x_off1, y_off1, right64) = quads
    assert (x_off0, y_off0) == (0, 0)
    assert (x_off1, y_off1) == (8, 0)
    assert len(left64) == 64
    assert len(right64) == 64


def test_encode_frame_rejects_wrong_shape():
    with pytest.raises(ValueError):
        encode_frame([[0] * 16 for _ in range(7)])  # 7 行
    with pytest.raises(ValueError):
        encode_frame([[0] * 15 for _ in range(8)])  # 15 列
    with pytest.raises(ValueError):
        encode_frame([])  # 空


def test_encode_frame_rejects_out_of_range_levels():
    bad = [[0] * 16 for _ in range(8)]
    bad[0][0] = 16
    with pytest.raises(ValueError):
        encode_frame(bad)
    bad2 = [[0] * 16 for _ in range(8)]
    bad2[3][5] = -1
    with pytest.raises(ValueError):
        encode_frame(bad2)


def test_encode_frame_row_major_layout():
    # 只在 (x=0, y=0) 点亮，左 quad 第 0 个元素应为该亮度
    levels = [[0] * 16 for _ in range(8)]
    levels[0][0] = 15
    (_, _, left64), (_, _, right64) = encode_frame(levels)
    assert left64[0] == 15
    assert all(v == 0 for v in left64[1:])
    assert all(v == 0 for v in right64)


def test_encode_frame_splits_left_right_correctly():
    # (x=8, y=0) 是右 quad 的 (x=0, y=0)
    levels = [[0] * 16 for _ in range(8)]
    levels[0][8] = 7
    (_, _, left64), (_, _, right64) = encode_frame(levels)
    assert all(v == 0 for v in left64)
    assert right64[0] == 7


def test_encode_frame_row_major_index_mapping():
    # 行主序：index = y*8 + x（quad 内）
    levels = [[0] * 16 for _ in range(8)]
    levels[3][5] = 11  # 左 quad，x=5,y=3 -> index 3*8+5 = 29
    levels[6][12] = 9  # 右 quad，x=12-8=4,y=6 -> index 6*8+4 = 52
    (_, _, left64), (_, _, right64) = encode_frame(levels)
    assert left64[29] == 11
    assert right64[52] == 9


# ---------- GridClient ----------

class FakeSender(OscSender):
    def __init__(self):
        self.messages = []

    def send(self, address: str, args) -> None:
        self.messages.append((address, tuple(args)))


def test_client_send_frame_emits_two_map_messages():
    sender = FakeSender()
    client = GridClient(sender=sender, prefix="/monome")
    levels = [[0] * 16 for _ in range(8)]
    levels[0][0] = 15
    client.send_frame(levels)

    assert len(sender.messages) == 2
    addrs = [m[0] for m in sender.messages]
    assert addrs == [
        "/monome/grid/led/level/map",
        "/monome/grid/led/level/map",
    ]
    # 第一条：x_off=0,y_off=0 + 64 值；第二条：x_off=8,y_off=0 + 64 值
    first = sender.messages[0][1]
    second = sender.messages[1][1]
    assert first[0] == 0 and first[1] == 0 and len(first) == 66
    assert second[0] == 8 and second[1] == 0 and len(second) == 66


def test_client_default_prefix():
    sender = FakeSender()
    client = GridClient(sender=sender)
    client.send_frame([[0] * 16 for _ in range(8)])
    assert sender.messages[0][0].startswith("/monome/grid/led/level/map")


def test_client_send_frame_validates_shape():
    client = GridClient(sender=FakeSender())
    with pytest.raises(ValueError):
        client.send_frame([[0] * 16 for _ in range(7)])


def test_device_info_fields():
    info = DeviceInfo(id="m0001234", type="grid", port=14202, prefix="/monome")
    assert info.id == "m0001234"
    assert info.type == "grid"
    assert info.port == 14202
