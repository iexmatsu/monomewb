"""MCP Server 入口（契约见 SPEC.md 第 6 章 + 第 7 章）。

把 TaskRegistry 的能力暴露为 WorkBuddy 可调用的 MCP 工具。
每次工具变更后，把状态原子写入共享文件，供 daemon 轮询推送到真机。

多工作空间合并：每个 MCP server 进程只持有自己 workspace 的任务；
写文件时采用读-改-写：保留其他 workspace 的任务，只替换本进程涉及 workspace 的任务。

运行（stdio）：
    python -m monomewb.mcp_server
"""
from __future__ import annotations

import os

from mcp.server.fastmcp import FastMCP

from .registry import TaskRegistry
from .state import StateFile
from . import mcp_tools

# 全局单例 registry（进程内共享，MCP server 生命周期内一致）
_registry = TaskRegistry()

# 共享状态文件路径（供 daemon 轮询）
STATE_PATH = os.environ.get(
    "MONOMEWB_STATE_PATH",
    os.path.expanduser("~/.workbuddy/monomewb-state.json"),
)

mcp = FastMCP("monomewb")


def _persist() -> None:
    """读-改-写合并：本进程任务替换所属 workspace，保留其他 workspace 任务。"""
    sf = StateFile(STATE_PATH)
    # 本进程涉及的 workspace 集合
    my_workspaces = {t.workspace for t in _registry.list_tasks()}
    # 现有文件中不属于本进程 workspace 的任务（保留）
    existing = sf.read()
    others = [t for t in existing if t.workspace not in my_workspaces]
    # 合并：其他 workspace 任务 + 本进程任务
    merged = others + _registry.list_tasks()
    sf.write(merged)


@mcp.tool()
def register_task(label: str, workspace: str = "default") -> str:
    """登记一个新的并行任务到 monome grid，返回任务 id 与所在行号。workspace 用于区分不同工作空间/项目。"""
    result = mcp_tools.register_task(_registry, label, workspace)
    _persist()
    return result


@mcp.tool()
def update_task_progress(
    id: str, progress: int, state: str | None = None
) -> str:
    """更新任务的进度（0-16），可选同时设置状态（queued/thinking/working/blocked/done/error）。"""
    result = mcp_tools.update_task_progress(_registry, id, progress, state)
    _persist()
    return result


@mcp.tool()
def list_tasks() -> str:
    """列出当前 grid 上所有任务的 id、名称、进度与状态。"""
    return mcp_tools.list_tasks(_registry)


@mcp.tool()
def approve_task(id: str) -> str:
    """审批通过一个处于 blocked（等待人工）状态的任务，使其恢复执行。"""
    result = mcp_tools.approve_task(_registry, id)
    _persist()
    return result


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
