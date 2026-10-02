"""Task 状态机与领域模型测试（对应 SPEC.md 第 2 章）。"""
import pytest

from monomewb.model import (
    Task,
    TaskState,
    InvalidTransitionError,
)


# ---------- TaskState 枚举 ----------

def test_task_state_members_complete():
    assert {s.value for s in TaskState} == {
        "queued", "thinking", "working", "blocked", "done", "error"
    }


def test_terminal_states():
    assert TaskState.is_terminal(TaskState.DONE)
    assert TaskState.is_terminal(TaskState.ERROR)
    assert not TaskState.is_terminal(TaskState.QUEUED)
    assert not TaskState.is_terminal(TaskState.THINKING)
    assert not TaskState.is_terminal(TaskState.WORKING)
    assert not TaskState.is_terminal(TaskState.BLOCKED)


# ---------- 合法状态迁移 ----------

@pytest.mark.parametrize("src,dst", [
    (TaskState.QUEUED, TaskState.THINKING),
    (TaskState.QUEUED, TaskState.ERROR),
    (TaskState.THINKING, TaskState.WORKING),
    (TaskState.THINKING, TaskState.BLOCKED),
    (TaskState.THINKING, TaskState.DONE),
    (TaskState.THINKING, TaskState.ERROR),
    (TaskState.THINKING, TaskState.QUEUED),
    (TaskState.WORKING, TaskState.THINKING),
    (TaskState.WORKING, TaskState.BLOCKED),
    (TaskState.WORKING, TaskState.DONE),
    (TaskState.WORKING, TaskState.ERROR),
    (TaskState.WORKING, TaskState.QUEUED),  # 回答结束 → 空闲
    (TaskState.BLOCKED, TaskState.THINKING),
    (TaskState.BLOCKED, TaskState.WORKING),
    (TaskState.BLOCKED, TaskState.ERROR),
])
def test_valid_transitions(src, dst):
    task = Task(id="t", label="l", progress=0, state=src)
    task.transition(dst)
    assert task.state is dst


# ---------- 非法状态迁移 ----------

@pytest.mark.parametrize("src,dst", [
    (TaskState.DONE, TaskState.THINKING),
    (TaskState.DONE, TaskState.ERROR),
    (TaskState.ERROR, TaskState.THINKING),
    (TaskState.ERROR, TaskState.QUEUED),
    (TaskState.QUEUED, TaskState.WORKING),   # 跳过 thinking
    (TaskState.QUEUED, TaskState.BLOCKED),
    (TaskState.QUEUED, TaskState.DONE),
    (TaskState.BLOCKED, TaskState.QUEUED),  # 恢复不能回排队
])
def test_invalid_transitions(src, dst):
    task = Task(id="t", label="l", progress=0, state=src)
    with pytest.raises(InvalidTransitionError):
        task.transition(dst)
    assert task.state is src  # 状态未被污染


def test_transition_to_self_is_noop():
    task = Task(id="t", label="l", progress=0, state=TaskState.WORKING)
    task.transition(TaskState.WORKING)
    assert task.state is TaskState.WORKING


# ---------- progress 边界 ----------

def test_progress_bounds():
    Task(id="t", label="l", progress=0, state=TaskState.QUEUED)
    Task(id="t", label="l", progress=3, state=TaskState.DONE)


@pytest.mark.parametrize("bad", [-1, 4, 100])
def test_progress_out_of_range_raises(bad):
    with pytest.raises(ValueError):
        Task(id="t", label="l", progress=bad, state=TaskState.QUEUED)


def test_task_immutable_id():
    task = Task(id="abc", label="l", progress=0, state=TaskState.QUEUED)
    assert task.id == "abc"
