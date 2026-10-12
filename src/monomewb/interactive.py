"""真机交互集成：监听按键，实现"按 BLOCKED 行 = 审批恢复"的闭环。

用法：
    python -m monomewb.interactive

握手流程（关键）：
1. 向 serialosc(12002) 发 /serialosc/list，声明一个监听端口，收到设备 port。
2. 向设备 port 发 /sys/port <listen_port>，把按键事件目标设为本进程监听端口。
3. 渲染帧；持续监听按键，按键即反馈。

按 Ctrl+C 退出。
"""
from __future__ import annotations

import socket

from pythonosc import udp_client, osc_message_builder, osc_message

from .model import Task, TaskState
from .grid import GridState
from .serial import GridClient, SERVER_PORT, DEFAULT_PREFIX
from .keys import KeyEvent, InteractionMapper, to_cols


class MonomeConnection:
    """管理与一个 monome grid 的完整连接（发现 + 发帧 + 收按键）。"""

    def __init__(self, prefix: str = DEFAULT_PREFIX):
        self.prefix = prefix
        self.dev_id = ""
        self.dev_type = ""
        self.dev_port = 0
        self.listen_port = 0
        self._sock: socket.socket | None = None
        self._sender: udp_client.SimpleUDPClient | None = None
        self._client: GridClient | None = None

    def connect(self) -> None:
        # 1. 绑定一个监听端口（收 device 回复 + 后续按键事件）
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self.listen_port = self._sock.getsockname()[1]

        # 2. 用同一个 socket 发 /serialosc/list，声明回复端口 = 本监听端口。
        # 每个设备一条回复：grid + arc 同时插着时会收到多条，
        # 必须按 dev_type 挑 grid（排除 "arc"），否则可能错连到旋钮上。
        self._sock.settimeout(1.0)
        msg = osc_message_builder.OscMessageBuilder("/serialosc/list")
        msg.add_arg("127.0.0.1")
        msg.add_arg(self.listen_port)
        self._sock.sendto(msg.build().dgram, ("127.0.0.1", SERVER_PORT))
        import time as _time
        devices: list[tuple[str, str, int]] = []
        deadline = _time.time() + 1.0
        while _time.time() < deadline:
            try:
                resp, _ = self._sock.recvfrom(65536)
            except socket.timeout:
                break
            try:
                m = osc_message.OscMessage(resp)
            except Exception:  # noqa: BLE001
                continue
            if len(m.params) >= 3:
                devices.append(
                    (str(m.params[0]), str(m.params[1]), int(m.params[2]))
                )
        grid = next((d for d in devices if "arc" not in d[1].lower()), None)
        if grid is None:
            raise RuntimeError("未发现 monome grid（serialosc 是否运行？）")
        self.dev_id, self.dev_type, self.dev_port = grid

        # 3. 设置按键目标端口为本进程监听端口，然后恢复极短超时（近非阻塞）轮询。
        # 超时须远小于一帧，否则 poll_key 的 recvfrom 会阻塞动画渲染循环。
        self._sock.settimeout(0.005)
        self._sender = udp_client.SimpleUDPClient("127.0.0.1", self.dev_port)
        self._sender.send_message("/sys/port", [self.listen_port])
        # 持久的 GridClient：复用同一个 sender socket，避免每次 send_frame 新建
        # UDP socket（高频新建会触发 Windows WinError 10013）
        self._client = GridClient(
            sender=_UdpSender(self._sender), prefix=self.prefix
        )

    def send_frame(self, levels: list[list[int]]) -> None:
        assert self._client is not None
        self._client.send_frame(levels)

    def poll_key(self) -> tuple[int, int, int] | None:
        """非阻塞地取一条按键事件，无则返回 None。"""
        assert self._sock is not None
        try:
            data, _ = self._sock.recvfrom(65536)
        except socket.timeout:
            return None
        try:
            m = osc_message.OscMessage(data)
        except Exception:
            return None
        if m.address == f"{self.prefix}/grid/key":
            x, y, s = m.params
            return int(x), int(y), int(s)
        return None

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()


class _UdpSender:
    def __init__(self, client: udp_client.SimpleUDPClient):
        self._client = client

    def send(self, address: str, args) -> None:
        self._client.send_message(address, list(args))


def run() -> None:
    conn = MonomeConnection()
    print("连接设备...", flush=True)
    conn.connect()
    print(
        f"设备: {conn.dev_id} {conn.dev_type} "
        f"dev_port={conn.dev_port} listen={conn.listen_port}",
        flush=True,
    )

    tasks = [
        Task(id="1", label="VO整理", progress=3, state=TaskState.DONE),
        Task(id="2", label="Wiki导入", progress=1, state=TaskState.BLOCKED),
        Task(id="3", label="模组整理", progress=2, state=TaskState.WORKING),
    ]
    grid = GridState()
    mapper = InteractionMapper()

    def render_all():
        grid.render(tasks)
        conn.send_frame(grid.levels)

    render_all()
    print(
        "已就绪。第 2 列(Wiki导入)处于 BLOCKED(最亮)。\n"
        "按该列任意键触发审批恢复，Ctrl+C 退出。",
        flush=True,
    )

    try:
        while True:
            ev = conn.poll_key()
            if ev is None:
                continue
            x, y, s = ev
            if s != 1:  # 只处理按下
                continue
            key = KeyEvent(x=x, y=y, state=s)
            action = mapper.handle_key(to_cols(tasks), key)
            if action is None:
                continue
            if action.kind == "approve":
                task = tasks[action.col]
                task.transition(TaskState.THINKING)
                print(f"[审批] 列 {action.col} ({task.label}) 恢复 THINKING", flush=True)
            else:
                print(f"[选中] 列 {action.col} ({tasks[action.col].label})", flush=True)
            render_all()
    except KeyboardInterrupt:
        pass
    finally:
        grid.render([])
        conn.send_frame(grid.levels)
        conn.close()
        print("已退出，清屏。", flush=True)


if __name__ == "__main__":
    run()
