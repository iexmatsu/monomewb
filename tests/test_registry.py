"""TaskRegistry 测试（对应 SPEC.md 第 6.2 章）。"""
import pytest

from monomewb.model import Task, TaskState
from monomewb.registry import TaskRegistry


def test_register_creates_task_with_auto_id():
    reg = TaskRegistry()
    t0 = reg.register("VO整理")
    t1 = reg.register("Wiki导入")
    assert t0.id == "t0"
    assert t1.id == "t1"
    assert reg.list_tasks() == [t0, t1]


def test_register_default_state_queued():
    reg = TaskRegistry()
    t = reg.register("a")
    assert t.state is TaskState.QUEUED
    assert t.progress == 0


def test_register_can_specify_initial():
    reg = TaskRegistry()
    t = reg.register("a", progress=2, state=TaskState.WORKING)
    assert t.progress == 2
    assert t.state is TaskState.WORKING


def test_register_empty_label_rejected():
    reg = TaskRegistry()
    with pytest.raises(ValueError):
        reg.register("")
    with pytest.raises(ValueError):
        reg.register("   ")


def test_register_more_than_sixteen_tasks_raises():
    reg = TaskRegistry()
    for i in range(16):
        reg.register(f"t{i}")  # 全局 16 个上限
    with pytest.raises(ValueError):
        reg.register("overflow")


def test_register_sixteen_tasks_ok():
    reg = TaskRegistry()
    for i in range(16):
        reg.register(f"t{i}")
    assert len(reg.list_tasks()) == 16


def test_register_workspace_field_set():
    reg = TaskRegistry()
    t = reg.register("a", workspace="vo库")
    assert t.workspace == "vo库"


def test_register_empty_workspace_rejected():
    reg = TaskRegistry()
    with pytest.raises(ValueError):
        reg.register("a", workspace="")
    with pytest.raises(ValueError):
        reg.register("a", workspace="   ")


def test_get_returns_task():
    reg = TaskRegistry()
    t = reg.register("a")
    assert reg.get("t0") is t


def test_get_missing_raises_keyerror():
    reg = TaskRegistry()
    with pytest.raises(KeyError):
        reg.get("nonexistent")


def test_update_progress():
    reg = TaskRegistry()
    t = reg.register("a")
    reg.update_progress("t0", 3)
    assert t.progress == 3


def test_update_progress_with_state():
    reg = TaskRegistry()
    t = reg.register("a")
    # queued -> thinking 是合法迁移
    reg.update_progress("t0", 3, TaskState.THINKING)
    assert t.progress == 3
    assert t.state is TaskState.THINKING


def test_update_progress_out_of_range_raises():
    reg = TaskRegistry()
    reg.register("a")
    with pytest.raises(ValueError):
        reg.update_progress("t0", 20)


def test_update_progress_missing_raises_keyerror():
    reg = TaskRegistry()
    with pytest.raises(KeyError):
        reg.update_progress("nope", 3)


def test_update_progress_invalid_transition_raises():
    reg = TaskRegistry()
    t = reg.register("a", state=TaskState.DONE)
    # DONE 是终态，不能迁到 WORKING
    with pytest.raises(Exception):
        reg.update_progress("t0", 3, TaskState.WORKING)


def test_snapshot_returns_8x16_matrix():
    reg = TaskRegistry()
    reg.register("a", progress=3, state=TaskState.DONE)
    snap = reg.snapshot()
    assert len(snap) == 8
    assert all(len(row) == 16 for row in snap)
    # 第 0 列：状态区 y=0~3 全 15（DONE），命令键 y=4 朗读、y=5 语音、y=6 停止、y=7 发送
    assert [snap[y][0] for y in range(4)] == [15] * 4
    assert snap[4][0] == 8   # speak
    assert snap[5][0] == 5   # voice
    assert snap[6][0] == 6   # cancel
    assert snap[7][0] == 7   # send


def test_snapshot_reflects_registry_state():
    reg = TaskRegistry()
    reg.register("a", progress=2, state=TaskState.BLOCKED)
    snap = reg.snapshot()
    # 状态区 y=0~3 BLOCKED 全 15
    assert [snap[y][0] for y in range(4)] == [15] * 4
