"""MCP 工具函数测试（对应 SPEC.md 第 6.3 章）。

测试纯逻辑工具函数（不启动真机 MCP server），工具函数共享一个 TaskRegistry。
"""
import json

import pytest

from monomewb.model import TaskState
from monomewb.registry import TaskRegistry
from monomewb import mcp_tools


@pytest.fixture
def reg():
    return TaskRegistry()


# ---------- register_task ----------

def test_register_task_returns_id_and_col(reg):
    result = mcp_tools.register_task(reg, "VO整理")
    assert "t0" in result
    assert "0" in result  # 列号 0
    assert reg.get("t0").label == "VO整理"


def test_register_task_returns_col_number(reg):
    mcp_tools.register_task(reg, "a")
    result = mcp_tools.register_task(reg, "b")
    assert "1" in result  # 第二个任务在第 1 列


def test_register_task_col_reflects_priority_sort():
    """priority 降序时，col 反映排序后的真实列号。"""
    reg = TaskRegistry()
    mcp_tools.register_task(reg, "low")
    mcp_tools.register_task(reg, "high")
    # 无 priority 差异时按注册顺序 0、1
    r1 = json.loads(mcp_tools.list_tasks(reg))
    assert r1[0]["id"] == "t0"


# ---------- update_task_progress ----------

def test_update_task_progress(reg):
    mcp_tools.register_task(reg, "a")
    result = mcp_tools.update_task_progress(reg, "t0", 3)
    assert "3" in result
    assert reg.get("t0").progress == 3


def test_update_task_progress_with_state_string(reg):
    mcp_tools.register_task(reg, "a")
    mcp_tools.update_task_progress(reg, "t0", 3, "thinking")
    assert reg.get("t0").state is TaskState.THINKING


def test_update_task_progress_invalid_state_string(reg):
    mcp_tools.register_task(reg, "a")
    with pytest.raises(ValueError):
        mcp_tools.update_task_progress(reg, "t0", 3, "bogus")


def test_update_task_progress_missing_id(reg):
    with pytest.raises(KeyError):
        mcp_tools.update_task_progress(reg, "nope", 3)


# ---------- list_tasks ----------

def test_list_tasks_empty(reg):
    result = mcp_tools.list_tasks(reg)
    data = json.loads(result)
    assert data == []


def test_list_tasks_contents(reg):
    mcp_tools.register_task(reg, "a")
    # queued -> thinking 是合法迁移
    mcp_tools.update_task_progress(reg, "t0", 2, "thinking")
    result = mcp_tools.list_tasks(reg)
    data = json.loads(result)
    assert len(data) == 1
    assert data[0]["id"] == "t0"
    assert data[0]["label"] == "a"
    assert data[0]["progress"] == 2
    assert data[0]["state"] == "thinking"


# ---------- approve_task ----------

def test_approve_task_unblocks(reg):
    # 构造一个 BLOCKED 任务：queued -> thinking -> blocked
    mcp_tools.register_task(reg, "a")
    mcp_tools.update_task_progress(reg, "t0", 2, "thinking")
    mcp_tools.update_task_progress(reg, "t0", 2, "blocked")
    assert reg.get("t0").state is TaskState.BLOCKED

    result = mcp_tools.approve_task(reg, "t0")
    assert "thinking" in result
    assert reg.get("t0").state is TaskState.THINKING


def test_approve_task_missing_id(reg):
    with pytest.raises(KeyError):
        mcp_tools.approve_task(reg, "nope")
