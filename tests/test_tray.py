"""托盘设备状态显示（v2.19）：daemon 写状态文件，托盘读取。"""
from __future__ import annotations

import json
import time

import monomewb.tray as tray


def test_device_label_without_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tray, "DEVICES_PATH", str(tmp_path / "none.json"))
    assert "daemon 未运行" in tray._device_label("grid")
    assert "daemon 未运行" in tray._device_label("arc")


def test_device_label_shows_connected_and_disconnected(tmp_path, monkeypatch):
    p = tmp_path / "devices.json"
    monkeypatch.setattr(tray, "DEVICES_PATH", str(p))
    p.write_text(
        json.dumps(
            {
                "updated": time.time(),
                "pid": 123,
                "grid": {"id": "m1000513", "type": "monome 128", "port": 14381},
                "arc": None,
            }
        ),
        encoding="utf-8",
    )
    grid = tray._device_label("grid")
    arc = tray._device_label("arc")
    assert "monome 128" in grid and "✓" in grid
    assert "14381" in grid
    assert "未连接" in arc and "✗" in arc


def test_device_state_expires_when_daemon_stops(tmp_path, monkeypatch):
    """daemon 挂了之后状态文件不再更新，托盘必须当作「未运行」而不是一直显示已连接。"""
    p = tmp_path / "devices.json"
    monkeypatch.setattr(tray, "DEVICES_PATH", str(p))
    p.write_text(
        json.dumps(
            {
                "updated": time.time() - tray.DEVICES_STALE_SEC - 1,
                "grid": {"id": "x", "type": "monome 128", "port": 1},
                "arc": {"id": "y", "type": "monome arc G", "port": 2},
            }
        ),
        encoding="utf-8",
    )
    assert tray._read_devices() is None
    assert "daemon 未运行" in tray._device_label("grid")


def test_degraded_flag(tmp_path, monkeypatch):
    p = tmp_path / "devices.json"
    monkeypatch.setattr(tray, "DEVICES_PATH", str(p))

    def write(grid, arc):
        p.write_text(
            json.dumps(
                {"updated": time.time(), "grid": grid, "arc": arc},
            ),
            encoding="utf-8",
        )

    write({"id": "a"}, {"id": "b"})
    assert tray._is_degraded() is False
    write({"id": "a"}, None)
    assert tray._is_degraded() is True
    write(None, None)
    assert tray._is_degraded() is True


def test_broken_json_is_tolerated(tmp_path, monkeypatch):
    """读到半截 JSON（写入过程中）不能抛异常，按无状态处理。"""
    p = tmp_path / "devices.json"
    monkeypatch.setattr(tray, "DEVICES_PATH", str(p))
    p.write_text('{"updated": 1, "grid":', encoding="utf-8")
    assert tray._read_devices() is None
    assert "daemon 未运行" in tray._device_label("grid")
