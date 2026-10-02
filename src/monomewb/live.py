"""真机集成：发现 serialosc 设备并点亮 monome grid。

用法：
    python -m monomewb.live

默认跑一个演示：把 5 个任务渲染到 grid，然后播放进度动画。
"""
from __future__ import annotations

import socket
import time

from pythonosc import udp_client, osc_message_builder

from .model import Task, TaskState
from .grid import GridState
from .serial import GridClient, SERVER_PORT, DEFAULT_PREFIX


class UdpOscSender:
    """把 OSC 消息通过 UDP 发给指定 host:port。"""

    def __init__(self, host: str, port: int):
        self._client = udp_client.SimpleUDPClient(host, port)

    def send(self, address: str, args) -> None:
        self._client.send_message(address, list(args))


def discover_device(server_host: str = "127.0.0.1", timeout: float = 2.0):
    """向 serialosc 发 /serialosc/list，返回 (id, type, port)。

    用原始 UDP socket 实现，避免 python-osc 服务器线程的阻塞问题。
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(timeout)
    local_port = sock.getsockname()[1]

    msg = osc_message_builder.OscMessageBuilder("/serialosc/list")
    msg.add_arg("127.0.0.1")
    msg.add_arg(local_port)
    sock.sendto(msg.build().dgram, (server_host, SERVER_PORT))

    try:
        resp, _ = sock.recvfrom(65536)
    except socket.timeout:
        raise RuntimeError("未发现 monome 设备（serialosc 是否运行？）")
    finally:
        sock.close()

    from pythonosc import osc_message

    m = osc_message.OscMessage(resp)
    if m.address != "/serialosc/device":
        raise RuntimeError(f"意外回复: {m.address}")
    dev_id, dev_type, dev_port = m.params
    return str(dev_id), str(dev_type), int(dev_port)


def demo() -> None:
    print("正在发现 monome 设备...", flush=True)
    dev_id, dev_type, dev_port = discover_device()
    print(f"发现设备: id={dev_id} type={dev_type} port={dev_port}", flush=True)

    sender = UdpOscSender("127.0.0.1", dev_port)
    client = GridClient(sender=sender, prefix=DEFAULT_PREFIX)

    tasks = [
        Task(id="1", label="VO整理", progress=3, state=TaskState.DONE),
        Task(id="2", label="Wiki导入", progress=2, state=TaskState.WORKING),
        Task(id="3", label="模组整理", progress=1, state=TaskState.BLOCKED),
        Task(id="4", label="角色配音", progress=1, state=TaskState.THINKING),
        Task(id="5", label="待办清单", progress=0, state=TaskState.QUEUED),
    ]
    grid = GridState()
    grid.render(tasks)
    client.send_frame(grid.levels)
    print("已发送演示帧。检查 grid 上的进度条。", flush=True)

    # 进度爬行动画：Wiki导入 走满，然后清屏
    task2 = tasks[1]
    time.sleep(1.0)
    for step in range(2, 4):
        task2.progress = step
        if step >= 3:
            task2.state = TaskState.DONE
        grid.render(tasks)
        client.send_frame(grid.levels)
        time.sleep(0.25)

    time.sleep(2.0)
    # 清屏
    grid.render([])
    client.send_frame(grid.levels)
    print("演示结束，已清屏。", flush=True)


if __name__ == "__main__":
    demo()
