"""常驻守护进程 run loop（契约见 SPEC.md 第 7 章）。

职责：
- 发现 monome grid（复用 MonomeConnection 握手）。
- 轮询共享状态文件，变更时渲染并推送到真机 LED。
- 监听按键，BLOCKED 行按键 -> 审批恢复 -> 回写状态文件。

用法：
    python -m monomewb.daemon

环境变量：
    MONOMEWB_STATE_PATH   状态文件路径（默认 ~/.workbuddy/monomewb-state.json）
    MONOMEWB_POLL_INTERVAL  轮询间隔秒（默认 0.1）

按 Ctrl+C 退出并清屏。
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time

from .model import Task, TaskState
from .grid import GridState
from .keys import KeyEvent, InteractionMapper, KeyGate, to_cols, windowed
from .state import StateFile, StateStore
from .interactive import MonomeConnection
from .arc import (
    ArcConnection, CruiseController, render_cruise_ring,
    ScrollController, ApprovalController, WindowController,
    render_scroll_ring, render_approval_ring, render_subagent_ring,
)
from .session_switch import (
    switch_to, new_conversation, extract_session_id, CdpError, list_conversations,
    stop_current, voice_input, send_message,
    voice_input_new, send_message_new,
    scroll_chat, scroll_chat_bottom, read_view_state, click_approval,
)
from .session_sync import sync_from_cdp, merge_sessions, mark_selected
from .subagents import get_subagent_statuses
from .tts import speak, stop, is_speaking, get_latest_answer

STATE_PATH = os.environ.get(
    "MONOMEWB_STATE_PATH",
    os.path.expanduser("~/.workbuddy/monomewb-state.json"),
)
# 设备连接状态（供托盘读取，见 _publish_devices）
DEVICES_PATH = os.environ.get(
    "MONOMEWB_DEVICES_PATH",
    os.path.expanduser("~/.workbuddy/monomewb-devices.json"),
)
POLL_INTERVAL = float(os.environ.get("MONOMEWB_POLL_INTERVAL", "0.1"))
# 推帧帧率：动画（尤其水波流动、ERROR 快闪、THINKING 随机亮灭）的平滑度由它决定。
# 30fps 下每帧 33ms，serialosc OSC 流量约 60 msg/s（每帧 2 个 quad map），实测无压力。
# 若设备卡顿可下调：set MONOMEWB_FPS=20
FPS = float(os.environ.get("MONOMEWB_FPS", "30"))
# CDP 会话同步间隔（秒）：太低频看不到新会话，太高频增加 CDP 开销。
# v2.12 起从 5s 收到 2s——这个周期同时决定「选中列标记」跟随侧边栏切换的速度，
# 5s 会让用户在 UI 里切了会话后 grid 标记明显滞后（读一次约几十毫秒，后台 worker 无压力）。
SESSION_SYNC_INTERVAL = float(os.environ.get("MONOMEWB_SESSION_SYNC_INTERVAL", "2.0"))
# arc ring 1/2/3 视图状态轮询间隔（秒）：滚动位置/审批卡片/子 agent
VIEW_SYNC_INTERVAL = float(os.environ.get("MONOMEWB_VIEW_SYNC_INTERVAL", "2.0"))
# arc 热插拔重试间隔（秒）：启动时没插 arc 也能后来接上（v2.13）。
# 发现超时取短值：本地回环 UDP 通常 <10ms 应答，超时太长会拖慢渲染主循环。
ARC_RETRY_INTERVAL = float(os.environ.get("MONOMEWB_ARC_RETRY_INTERVAL", "5.0"))
ARC_DISCOVER_TIMEOUT = float(os.environ.get("MONOMEWB_ARC_DISCOVER_TIMEOUT", "0.35"))
# 设备连接状态的发布间隔（秒）：托盘靠它显示 grid/arc 是否在线，
# 也用 updated 时间戳判断 daemon 是否还活着（v2.19）
DEVICE_PUBLISH_INTERVAL = float(os.environ.get("MONOMEWB_DEVICE_PUBLISH", "5.0"))
# /sys/port 重声明间隔（秒）：serialosc 的按键端口注册会被设备重枚举、
# serialoscd 重启或其他客户端抢占而失效（LED 仍正常 → 症状是「灯亮但按键全无反应」）。
# 定期重发，几秒内自愈。
PORT_ASSERT_INTERVAL = float(
    os.environ.get("MONOMEWB_PORT_ASSERT_INTERVAL", "10.0")
)
# /sys/port 重发后的输入静默窗（v2.11）：端口注册会触发 serialosc 重放积压事件，
# 窗口内到达的事件一律丢弃（否则会变成"幽灵按键"——自动新建任务、自动开语音）。
PORT_ASSERT_SILENCE_SEC = float(
    os.environ.get("MONOMEWB_PORT_ASSERT_SILENCE_SEC", "0.3")
)
# 被丢弃的异常按键记到单独文件，方便下次取证（正常按键不写，保持安静）。
KEY_LOG_PATH = os.environ.get(
    "MONOMEWB_KEY_LOG", os.path.expanduser("~/.workbuddy/logs/monomewb-keys.log")
)

# 日志文件路径：daemon 自己接管 stdout 写文件，不依赖外部重定向。
# 这样无论前台/后台/脱离式启动，日志句柄都由 daemon 进程持有，稳定不失效。
# 默认放 ~/.workbuddy/logs：不能用 __file__ 相对定位——非 editable 安装时
# __file__ 在 .venv/lib/site-packages 里，日志会散落到 venv 内部不可见。
LOG_PATH = os.environ.get(
    "MONOMEWB_LOG",
    os.path.expanduser("~/.workbuddy/logs/monomewb-daemon.log"),
)


def _install_file_logging() -> None:
    """让 print 输出同时写日志文件与原始 stdout（若可用）。

    脱离式启动时，外部 `>> daemon.log` 的文件句柄会随父进程退出而失效，
    导致后续 print 抛 OSError 打断主循环。这里由 daemon 自己持有一个文件句柄，
    并让 print 优先写文件、原始 stdout 失败时静默，从根本上免疫该问题。
    """
    try:
        log_dir = os.path.dirname(LOG_PATH)
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
        log_fh = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    except OSError:
        return  # 日志文件不可写则放弃接管，保持默认行为

    orig_out = sys.stdout
    orig_err = sys.stderr

    class _Tee:
        def write(self, s):
            try:
                log_fh.write(s)
            except Exception:  # noqa: BLE001 - 日志写失败不影响主循环
                pass
            try:
                return orig_out.write(s)
            except Exception:  # noqa: BLE001 - 原始 stdout 失效时静默
                return 0

        def flush(self):
            try:
                log_fh.flush()
            except Exception:  # noqa: BLE001
                pass
            try:
                orig_out.flush()
            except Exception:  # noqa: BLE001
                pass

    sys.stdout = _Tee()
    sys.stderr = _Tee()
    # 保留引用，防止被 GC 回收
    global _log_fh
    _log_fh = log_fh



def _log_dropped_keys(dropped: list[tuple[KeyEvent, str]]) -> None:
    """把被过滤掉的异常按键写进取证日志（best-effort，失败不影响主循环）。"""
    if not dropped:
        return
    try:
        os.makedirs(os.path.dirname(KEY_LOG_PATH), exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(KEY_LOG_PATH, "a", encoding="utf-8") as fh:
            for ev, reason in dropped:
                fh.write(f"{stamp} x={ev.x} y={ev.y} s={ev.state} drop={reason}\n")
    except OSError:
        pass


def apply_key_action(
    cols: list[Task | None], event: KeyEvent, mapper: InteractionMapper
) -> tuple[Task | None, str]:
    """处理按键，返回 (被修改的任务, 动作说明)。

    纯逻辑，便于测试。动作说明用于日志，无动作时返回 (None, "")。
    new（空列新建）返回 (None, "new")（无任务）。
    """
    action = mapper.handle_key(cols, event)
    if action is None:
        return None, ""
    if action.kind == "new":
        return None, "new"
    task = cols[action.col]
    if task is None:
        # 空列的语音/发送：作用于「新建任务输入区」（无任务对象）
        if action.kind == "voice":
            return None, "voice_new"
        if action.kind == "send":
            return None, "send_new"
        return None, ""
    if action.kind == "cancel":
        task.transition(TaskState.ERROR)
        return task, "cancel"
    if action.kind == "speak":
        return task, "speak"
    if action.kind == "voice":
        return task, "voice"
    if action.kind == "send":
        return task, "send"
    # select：若任务绑定真实会话（hook 来源），切换 WorkBuddy 焦点
    if action.kind == "select":
        return task, "select"
    return None, ""


def handle_speak(task: Task) -> tuple[bool, str]:
    """处理 speak 动作：toggle 朗读该任务对应会话的最新回答。

    正在朗读 → 停止；否则提取文本并开始朗读。
    返回 (是否成功, 说明)。无 session_id / 无文本 / 朗读后端不可用时安全降级。
    """
    session_id = extract_session_id(task.id)
    if session_id is None:
        return False, "非会话任务，无法朗读"
    if is_speaking():
        stop()
        return True, "已停止朗读"
    text = get_latest_answer(session_id)
    if not text:
        return False, "无回答文本可朗读"
    if not speak(text):
        return False, "朗读启动失败"
    return True, f"开始朗读 {len(text)} 字"


def handle_select(task: Task) -> tuple[bool, str]:
    """处理 select 动作：切换 WorkBuddy 会话焦点（仅 hook 来源任务）。

    返回 (是否成功, 说明)。CDP 不可用/找不到会话时安全降级，不抛异常。
    """
    session_id = extract_session_id(task.id)
    if session_id is None:
        return False, "非会话任务，无法切换"
    try:
        switch_to(session_id)
        return True, "切换会话"
    except CdpError as e:
        return False, f"切换会话失败: {e}"


def handle_new() -> tuple[bool, str]:
    """处理 new 动作：点击 WorkBuddy「新建任务」，打开新建输入框。

    返回 (是否成功, 说明)。CDP 不可用/找不到按钮时安全降级，不抛异常。
    """
    try:
        new_conversation()
        return True, "已打开新建输入框"
    except CdpError as e:
        return False, f"新建失败: {e}"


def handle_cancel(task: Task) -> tuple[bool, str]:
    """处理 cancel 动作：真正停止 WorkBuddy 任务。

    切到任务对应会话，点击对话框右下角「停止」按钮中断 agent 执行。
    （此前 cancel 只把 monome 状态标记为 ERROR 快闪，不真正停止任务——
    这就是"任务没停但状态灯反复闪烁"的根因。）

    返回 (是否成功, 说明)。非会话任务/CDP 不可用/任务未在执行时安全降级。
    """
    session_id = extract_session_id(task.id)
    if session_id is None:
        return False, "非会话任务"
    try:
        switch_to(session_id)  # 切到该会话，才能点到它的停止按钮
    except CdpError as e:
        return False, f"切换会话失败: {e}"
    time.sleep(0.4)  # 等 WorkBuddy 渲染该会话的对话框（停止按钮出现）
    try:
        ok = stop_current()
    except CdpError as e:
        return False, f"停止失败: {e}"
    return (True, "已停止任务") if ok else (False, "任务未在执行")


def handle_voice(task: Task) -> tuple[bool, str]:
    """处理 voice 动作：切到任务会话，点「语音输入」按钮（等价 Ctrl+D）。

    用 CDP 点击而非模拟按键，更可靠（不依赖 WorkBuddy 快捷键绑定）。
    返回 (是否成功, 说明)。非会话任务/CDP 不可用时安全降级。
    """
    session_id = extract_session_id(task.id)
    if session_id is None:
        return False, "非会话任务"
    try:
        switch_to(session_id)  # 切到该会话，语音按钮在其对话框上
    except CdpError as e:
        return False, f"切换会话失败: {e}"
    time.sleep(0.3)  # 等 WorkBuddy 渲染该会话
    try:
        result = voice_input()
    except CdpError as e:
        return False, f"语音输入失败: {e}"
    if result == "started":
        return True, "已开启语音（再按一次确认转写）"
    if result == "confirmed":
        return True, "已确认，开始转写"
    return False, "未找到语音按钮"


def handle_send(task: Task) -> tuple[bool, str]:
    """处理 send 动作：切到任务会话，点击「发送」按钮发送输入框内容。

    使用场景：语音输入（y=5）转写完成后，按 y=7 直接发送消息，
    无需回到鼠标/键盘。
    返回 (是否成功, 说明)。非会话任务/CDP 不可用/无发送按钮时安全降级。
    """
    session_id = extract_session_id(task.id)
    if session_id is None:
        return False, "非会话任务"
    try:
        switch_to(session_id)  # 切到该会话，才能点到它的发送按钮
    except CdpError as e:
        return False, f"切换会话失败: {e}"
    time.sleep(0.3)  # 等 WorkBuddy 渲染该会话的对话框
    try:
        result = send_message()
    except CdpError as e:
        return False, f"发送失败: {e}"
    if result == "sent":
        return True, "已发送"
    if result == "no_send":
        return False, "无发送按钮（agent 执行中或输入框为空）"
    if result == "disabled":
        return False, "发送按钮不可用（输入框为空）"
    return False, f"发送失败({result})"


def handle_voice_new() -> tuple[bool, str]:
    """处理空列 voice 动作：在「新建任务输入区」开启/确认语音输入。

    与 handle_voice 的差别：无需切换到某会话——先确保新建页签激活
    （未激活则点击「新建任务」并聚焦输入框），再点语音按钮。
    返回 (是否成功, 说明)。CDP 不可用时安全降级。
    """
    try:
        result = voice_input_new()
    except CdpError as e:
        return False, f"语音输入失败: {e}"
    if result == "started":
        return True, "已开启语音（再按一次确认转写）"
    if result == "confirmed":
        return True, "已确认，开始转写"
    if result == "no_new_btn":
        return False, "未找到新建任务按钮"
    return False, "未找到语音按钮"


def handle_send_new() -> tuple[bool, str]:
    """处理空列 send 动作：发送「新建任务输入区」的内容（创建新任务）。

    先确保新建页签激活（切回时草稿保留），再点发送按钮。
    返回 (是否成功, 说明)。CDP 不可用/输入框为空时安全降级。
    """
    try:
        result = send_message_new()
    except CdpError as e:
        return False, f"发送失败: {e}"
    if result == "sent":
        return True, "已发送"
    if result == "no_send":
        return False, "无发送按钮"
    if result == "disabled":
        return False, "发送按钮不可用（输入框为空）"
    if result == "no_new_btn":
        return False, "未找到新建任务按钮"
    return False, f"发送失败({result})"


def play_done_sound() -> None:
    """任务完成（working→queued，即回答结束）时播放提示音。

    用 winsound 播放系统提示音，SND_ASYNC 异步播放，不阻塞 daemon 主循环。
    任何失败（无声卡/非 Windows）都静默降级。
    """
    try:
        import winsound

        winsound.PlaySound("SystemAsterisk", winsound.SND_ALIAS | winsound.SND_ASYNC)
    except Exception:  # noqa: BLE001
        pass


def _check_done_sound(tasks: list[Task], last_states: dict[str, TaskState]) -> None:
    """检测任务从 working→queued（回答结束），是则播放提示音。

    每次状态文件变化时调用；随后把 last_states 更新为当前快照，
    供下一次变化对比。只对「working→queued」这一迁移触发（即 agent 回答结束）。
    """
    for t in tasks:
        prev = last_states.get(t.id)
        if prev is TaskState.WORKING and t.state is TaskState.QUEUED:
            play_done_sound()
    last_states.clear()
    for t in tasks:
        last_states[t.id] = t.state


def _prevent_app_nap() -> None:
    """macOS：抑制 App Nap（v2.15）。

    launchd 启动的后台 Python 进程符合 App Nap 条件，系统会把 `time.sleep`
    合并到 ~100ms 级的定时器精度——实测 30fps 目标只跑出 10.9fps，
    水波纹看起来一卡一卡的（Windows 上没这个机制，所以 PC 体验更顺）。
    用 NSProcessInfo 声明一个 latency-critical 的用户活动即可保持高精度计时。
    非 macOS / 无 pyobjc 时静默跳过。
    """
    try:
        from Foundation import (  # type: ignore
            NSProcessInfo,
            NSActivityUserInitiated,
            NSActivityLatencyCritical,
        )
    except Exception:  # noqa: BLE001 - 非 macOS 或无 pyobjc
        return
    try:
        info = NSProcessInfo.processInfo()
        # token 必须被持有，否则活动会随对象回收而结束
        globals()["_NAP_ACTIVITY"] = info.beginActivityWithOptions_reason_(
            NSActivityUserInitiated | NSActivityLatencyCritical,
            "monomewb: 30fps LED animation",
        )
        print("[daemon] 已抑制 App Nap（保持 30fps 定时精度）", flush=True)
    except Exception as e:  # noqa: BLE001 - 失败不影响主功能
        print(f"[daemon] App Nap 抑制失败（忽略）: {e}", flush=True)


def _raise_thread_qos() -> None:
    """macOS：把主线程 QoS 提到 USER_INTERACTIVE（v2.15）。

    launchd 启动的后台进程默认 QoS 较低，内核会对它的定时器做 **timer
    coalescing**（把多次唤醒合并到同一个时间点）。实测：daemon 里
    `time.sleep(17.8ms)` 实际睡了 ~76ms → 30fps 目标只跑出 10.9fps，
    水波纹明显一卡一卡；而同一份代码在终端里跑，sleep 只超出 3~4ms。
    App Nap 抑制（NSProcessInfo.beginActivity）不足以解决，必须提 QoS。

    非 macOS 或调用失败时静默跳过（Windows 无此机制，本来就不受影响）。
    """
    if sys.platform != "darwin":
        return  # Windows / Linux 没有这个机制，直接跳过，不打印噪音
    try:
        import ctypes

        libc = ctypes.CDLL("/usr/lib/libSystem.dylib", use_errno=True)
        QOS_CLASS_USER_INTERACTIVE = 0x21
        fn = libc.pthread_set_qos_class_self_np
        fn.argtypes = [ctypes.c_int, ctypes.c_int]
        fn.restype = ctypes.c_int
        rc = fn(QOS_CLASS_USER_INTERACTIVE, 0)
        if rc == 0:
            print("[daemon] 已将线程 QoS 提到 USER_INTERACTIVE", flush=True)
        else:
            print(f"[daemon] QoS 提升返回 {rc}（忽略）", flush=True)
    except Exception as e:  # noqa: BLE001 - 非 macOS / 调用失败都不影响主功能
        print(f"[daemon] QoS 提升失败（忽略）: {e}", flush=True)


def _publish_devices(conn, arc) -> None:
    """把 grid / arc 的连接状态写到小文件，供托盘显示（v2.19）。

    托盘和 daemon 是两个进程，拿不到对方的对象，所以用一个 JSON 文件传递：
    daemon 写、托盘每秒读。`updated` 让托盘能判断 daemon 是否还活着
    （超过一定时间没更新 = daemon 卡死或已退出）。

    写入走「临时文件 + os.replace」的原子替换，避免托盘读到半截 JSON。
    """
    data = {
        "updated": time.time(),
        "pid": os.getpid(),
        "grid": None,
        "arc": None,
    }
    if conn is not None:
        data["grid"] = {
            "id": conn.dev_id,
            "type": conn.dev_type,
            "port": conn.dev_port,
        }
    if arc is not None:
        data["arc"] = {
            "id": arc.dev_id,
            "type": arc.dev_type,
            "port": arc.dev_port,
        }
    try:
        tmp = DEVICES_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, DEVICES_PATH)
    except Exception:  # noqa: BLE001 - 状态发布失败不影响主链路
        pass


def run() -> None:
    _install_file_logging()
    _prevent_app_nap()
    _raise_thread_qos()
    store = StateStore(STATE_PATH)
    grid = GridState()
    mapper = InteractionMapper()
    # 幽灵按键过滤（v2.11）：成串噪声 / 注册后重放 / 同键抖动
    gate = KeyGate()
    conn: MonomeConnection | None = None

    # CDP 后台 worker：所有 CDP 操作（会话同步、切会话/语音/发送/停止/新建）
    # 都在这个独立线程里串行执行。CDP 不可用或缓慢时（urlopen 要等数秒超时），
    # 若直接在主循环调用会冻结渲染，LED 动画（水波）肉眼可见地卡顿。
    # 单 worker 保证按键动作按提交顺序执行（如先语音后发送）。
    cdp_q: queue.Queue = queue.Queue()

    def _cdp_worker() -> None:
        while True:
            job = cdp_q.get()
            if job is None:
                return
            label, fn = job
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - worker 异常不应杀死线程
                print(f"[daemon] [{label}] 执行异常: {e}", flush=True)

    threading.Thread(target=_cdp_worker, daemon=True, name="cdp-worker").start()

    def submit_cdp(label: str, fn) -> None:
        """把 CDP 操作提交给后台 worker（主循环零阻塞）。"""
        cdp_q.put((label, fn))

    # 尝试连接设备；失败则降级为仅轮询（不崩溃）
    try:
        conn = MonomeConnection()
        conn.connect()
        print(
            f"[daemon] 设备已连接: {conn.dev_id} {conn.dev_type} "
            f"dev_port={conn.dev_port} listen_port={conn.listen_port}",
            flush=True,
        )
    except Exception as e:  # noqa: BLE001 - 设备缺失不应终止 daemon
        print(f"[daemon] 未发现设备，进入仅轮询模式: {e}", flush=True)

    # monome arc（可选设备）：ring 0 = 会话巡航环（转动选会话、按下切入）、
    # ring 1 = 回答滚轮、ring 2 = 审批选择器、ring 3 = 子 agent 监视。
    # 没有插 arc 时静默跳过，不影响 grid 主链路。
    arc: ArcConnection | None = None
    # 灵敏度可用环境变量微调（数值越大越钝，默认 16）：
    #   set MONOMEWB_ARC_CRUISE_STEP=24 / set MONOMEWB_ARC_SCROLL_STEP=24
    cruise = CruiseController(
        step=int(os.environ.get("MONOMEWB_ARC_CRUISE_STEP", "16"))
    )
    scroller = ScrollController(
        step=int(os.environ.get("MONOMEWB_ARC_SCROLL_STEP", "16"))
    )
    approval = ApprovalController()
    # 横向滚动窗口（v2.2）：任务超过 16 个时，ring 3 转动平移显示窗口。
    window = WindowController(
        step=int(os.environ.get("MONOMEWB_ARC_WINDOW_STEP", "16"))
    )
    subagent_statuses: list[str] = []  # ring 3：焦点会话的子 agent 状态（worker 线程填）
    arc_retry_logged = False  # 首次失败打印一行即可，之后静默重试

    def try_connect_arc() -> None:
        """连接 arc（可重复调用，供启动与热插拔重试共用）。

        v2.13：原来只在启动时试一次——启动时没插 arc 就永远跳过，
        之后插上也不接管（表现为「arc 没跟 grid 同步」甚至全灭）。
        发现用短超时，避免拖慢 30fps 渲染主循环。
        """
        nonlocal arc, arc_retry_logged
        try:
            a = ArcConnection()
            a.connect(discover_timeout=ARC_DISCOVER_TIMEOUT)
            a.clear()  # 清掉上一段会话的残留亮度
            while a.poll_enc() is not None:  # 丢弃积压旋钮事件
                pass
            arc = a
            arc_retry_logged = False
            print(
                f"[daemon] arc 已连接: {a.dev_id} {a.dev_type} dev_port={a.dev_port}",
                flush=True,
            )
            _publish_devices(conn, arc)
        except Exception as e:  # noqa: BLE001 - arc 是可选设备
            arc = None
            _publish_devices(conn, arc)
            if not arc_retry_logged:
                arc_retry_logged = True
                print(
                    f"[daemon] 未发现 arc（每 {ARC_RETRY_INTERVAL:.0f}s 重试）: {e}\n"
                    f"         如果 arc 切到了 iii 模式，这是正常的——iii 模式下"
                    f" serialosc 看不到设备；切回 arc 模式后会自动接上。",
                    flush=True,
                )

    try_connect_arc()

    # 连接后清空 serialosc 积压的旧按键事件（这些是上一个 daemon 期间按的键，
    # 会转发给新注册的端口，若不清空会在启动时重放、污染状态）
    if conn is not None:
        drained = len(conn.poll_keys(max_n=512))
        if drained:
            print(f"[daemon] 丢弃 {drained} 条积压按键事件", flush=True)

    # 启动宽限期（v2.1）：上面的瞬时清空有竞态——serialosc 的重放流是在
    # 注册后几十~几百毫秒才**陆续**到达的，清空跑完重放才到，会被当成新按下
    # （实测：重启后立刻爆发一串"巡航确认 空列"→ 自动新建任务、y=5 → 自动语音）。
    # 宽限期内到达的所有 grid/arc 事件一律丢弃（渲染正常开始，不阻塞启动）。
    INPUT_GRACE_SEC = float(os.environ.get("MONOMEWB_INPUT_GRACE_SEC", "1.0"))
    input_ignore_until = time.monotonic() + INPUT_GRACE_SEC
    grace_dropped = 0
    # arc 按下确认防抖（v2.1）：免疫旋钮开关机械抖动/拧动扭矩误触。
    ARC_CONFIRM_DEBOUNCE_SEC = float(
        os.environ.get("MONOMEWB_ARC_CONFIRM_DEBOUNCE_SEC", "0.4")
    )
    last_arc_confirm = 0.0

    def render_and_send(t: float | None = None) -> None:
        # 横向滚动窗口：任务数变化先收敛 offset，再取 16 列窗口视图。
        # grid、巡航环、按键映射、ring 3 全部用同一个 view，保证亮灭一致。
        window.set_total(len(store.tasks))
        view = windowed(store.tasks, window.offset)
        if t is None:
            grid.render(view)
        else:
            grid.render_frame(view, t)
        if conn is not None:
            try:
                conn.send_frame(grid.levels)
            except Exception as e:  # noqa: BLE001 - 发送失败不崩溃（如设备拔除）
                print(f"[daemon] 发送帧失败（忽略，继续轮询）: {e}", flush=True)
        if arc is not None:
            # ring 0 巡航环：16 列状态映射到 16 段，亮游标 = 巡航焦点
            # ring 1 滚轮：亮窗 = 视口位置；ring 2 审批：选项游标；
            # ring 3 子 agent 监视：焦点会话的子 agent 状态段
            try:
                rt = t if t is not None else time.monotonic()
                # v2.13：直接传任务（而非 TaskState），让 arc 用同一个
                # effective_state + 选中标记，与 grid 渲染严格同源。
                arc.send_ring(0, render_cruise_ring(to_cols(view), cruise.focus, rt))
                arc.send_ring(
                    1, render_scroll_ring(scroller.fraction, scroller.span, rt)
                )
                arc.send_ring(
                    2, render_approval_ring(len(approval.options), approval.sel, rt)
                )
                arc.send_ring(3, render_subagent_ring(subagent_statuses, rt))
            except Exception:  # noqa: BLE001 - arc 发送失败不崩溃（如拔除）
                pass

    cdp_diag_at = 0.0  # CDP 失败诊断日志限流（30s 一条，避免刷屏）

    def refresh_sessions() -> None:
        """从 CDP 读全部会话并合并进状态文件（显示所有会话）。

        合并前先重读状态文件（拿到 hook/MCP 的最新写入），避免覆盖并发更新。
        合并保留非 hook 任务 + 现有会话任务的状态；新增会话占位为 QUEUED。

        v2.14：不再用 sync_from_cdp（它把 CdpError 吞成"无变化"，
        导致 CDP 挂掉时日志里一条线索都没有，只能靠猜）。这里直接调用
        list_conversations，失败时按 30s 限流打印真实原因。
        """
        nonlocal cdp_diag_at
        latest = StateFile(STATE_PATH).read()
        try:
            sessions = list_conversations()
        except CdpError as e:
            now = time.monotonic()
            if now - cdp_diag_at > 30.0:
                cdp_diag_at = now
                print(f"[daemon] CDP 会话同步失败（按键/同步暂停）: {e}", flush=True)
            return
        merged, changed = merge_sessions(latest, sessions)
        if changed:
            StateFile(STATE_PATH).write(merged)
            store.last_hash = None  # 强制下一轮重新读取
            store.tasks = merged
            print(
                f"[daemon] CDP 同步：共 {len(merged)} 个任务（含全部会话）",
                flush=True,
            )

    def refresh_view_state() -> None:
        """arc ring 1/2/3 的慢速校正源：滚动位置 + 审批卡片 + 子 agent（v1.8）。

        - ring 1：.cr-message-list 的真实 scrollTop → 校正 scroller 的
          fraction/span（转动时是本地乐观值，这里纠偏）。
        - ring 2：屏幕上的审批卡片选项列表 → approval.set_options。
        - ring 3：巡航焦点会话 transcript 的子 agent 配对状态（本地文件，
          不走 CDP；同一个后台 job 里做，保持主循环零 IO）。
        """
        try:
            vs = read_view_state()
        except CdpError:
            vs = None  # CDP 挂了：不碰 scroller/approval（避免误清空），ring 3 照读
        if vs is not None:
            scroll = vs.get("scroll")
            if scroll:
                sh, ch, st = scroll["sh"], scroll["ch"], scroll["st"]
                rng = max(1.0, sh - ch)
                scroller.sync(st / rng, ch / max(1.0, sh))
                scroller.viewport_px = ch
            approval.set_options(vs.get("approval") or [])

        # ring 3：巡航焦点列 → 会话 → transcript 子 agent 状态
        sid = None
        cols = to_cols(windowed(store.tasks, window.offset))
        if 0 <= cruise.focus < len(cols):
            task = cols[cruise.focus]
            if task is not None:
                sid = extract_session_id(task.id)
        statuses = get_subagent_statuses(sid) if sid else []
        subagent_statuses[:] = statuses

    print(f"[daemon] 状态文件: {STATE_PATH}", flush=True)
    print("[daemon] 运行中，Ctrl+C 退出。", flush=True)

    frame_interval = 1.0 / FPS
    last_log_n = None
    last_sync = 0.0
    last_view_sync = 0.0
    last_port_assert = 0.0
    last_arc_retry = 0.0
    last_dev_publish = 0.0
    last_drop_log = 0.0  # 异常按键日志限流（避免噪声持续时刷屏）
    last_states: dict[str, TaskState] = {}  # 任务状态快照，检测 working→queued
    # 帧率诊断（v2.15）：实测 fps 与每帧耗时，用于判断「水波纹不流畅」是
    # 目标帧率太低，还是主循环里某段（渲染/OSC 发送/IO）把时间吃掉了。
    stat_start = time.monotonic()
    stat_frames = 0
    stat_cost = 0.0
    stat_send = 0.0
    stat_sleep_over = 0.0
    # 帧间隔等待策略（v2.15）：终端/前台进程 sleep 精度正常（超出 1~5ms），
    # 但 launchd 启动的后台进程会被内核 timer coalescing 合并定时器，
    # 实测请求 17.8ms 实际睡 ~76ms → 30fps 掉到 10.9fps（水波纹一卡一卡）。
    # 一旦检测到明显超时就切忙等，宁可吃一点 CPU 也要保住流畅度。
    # MONOMEWB_BUSY_WAIT=auto(默认) | on(强制忙等) | off(禁止忙等)
    SLEEP_BROKEN_THRESHOLD = float(
        os.environ.get("MONOMEWB_SLEEP_BROKEN_MS", "20")
    ) / 1000.0
    _busy_setting = os.environ.get("MONOMEWB_BUSY_WAIT", "auto")
    _sleep_broken = _busy_setting == "on"
    _sleep_comp = 0.0  # sleep 系统性超时的滑动平均补偿

    try:
        while True:
            frame_start = time.monotonic()

            # 1. 轮询状态文件
            changed = store.poll()
            if changed:
                _check_done_sound(store.tasks, last_states)  # 回答结束播放提示音
                n = len(store.tasks)
                if n != last_log_n:
                    print(f"[daemon] 推送 {n} 个任务到真机", flush=True)
                    last_log_n = n

            # 1.5 定期同步 CDP 会话（显示全部会话，而非仅 hook 触发的活跃会话）。
            # 提交到后台 worker：CDP 不可用时同步会等超时，直接调用会冻结渲染。
            # 队列有积压时跳过本轮（同步是周期性的，没必要堆积）。
            if frame_start - last_sync >= SESSION_SYNC_INTERVAL:
                last_sync = frame_start
                if cdp_q.qsize() < 2:
                    submit_cdp("session-sync", refresh_sessions)

            # 1.6 arc 视图状态轮询（ring 1/2/3 的校正源）：滚动位置/审批卡片/子 agent。
            # 同样走后台 worker；队列有积压时跳过本轮。
            if arc is not None and frame_start - last_view_sync >= VIEW_SYNC_INTERVAL:
                last_view_sync = frame_start
                if cdp_q.qsize() < 3:
                    submit_cdp("view-sync", refresh_view_state)

            # 1.7 定期重声明按键端口（/sys/port 保活）。
            # serialosc 的端口注册会被设备重枚举 / serialoscd 重启 / 其他客户端
            # 后注册覆盖，失效后按键静默丢弃但 LED 照常 → 「灯正常、按键全无反应」。
            if (
                conn is not None
                and frame_start - last_port_assert >= PORT_ASSERT_INTERVAL
            ):
                last_port_assert = frame_start
                conn.reassert_port()
                if arc is not None:
                    # arc 同一套机制：注册失效后环还能画、旋钮事件被静默丢弃（SPEC 14.10）
                    try:
                        arc.reassert_port()
                    except Exception:  # noqa: BLE001 - 拔除等异常不影响主链路
                        pass
                # 注册会触发 serialosc 重放积压事件：之后一小段时间静默（SPEC 7.9）
                gate.silence_for(frame_start, PORT_ASSERT_SILENCE_SEC)

            # 1.8 arc 热插拔：未连接时定期重试（v2.13，启动时没插也能后来接上）
            if arc is None and frame_start - last_arc_retry >= ARC_RETRY_INTERVAL:
                last_arc_retry = frame_start
                try_connect_arc()

            # 1.9 设备状态定期发布（供托盘显示；updated 时间戳也用来判断 daemon 是否存活）
            if frame_start - last_dev_publish >= DEVICE_PUBLISH_INTERVAL:
                last_dev_publish = frame_start
                _publish_devices(conn, arc)

            # 2. 按帧率渲染（含动画）并推送
            _t_render = time.monotonic()
            render_and_send(frame_start)
            stat_send += time.monotonic() - _t_render

            # 3. 轮询按键（仅设备已连接时）
            in_grace = frame_start < input_ignore_until
            if not in_grace and grace_dropped:
                print(
                    f"[daemon] 启动宽限期丢弃 {grace_dropped} 条重放事件",
                    flush=True,
                )
                grace_dropped = 0
            if conn is not None:
                # 批量取事件（成串噪声检测的前提）→ KeyGate 过滤幽灵按键（SPEC 7.9）
                items: list[tuple[float, KeyEvent]] = []
                invalid = 0
                for t_ev, bx, by, bs in conn.poll_keys():
                    try:
                        items.append((t_ev, KeyEvent(x=bx, y=by, state=bs)))
                    except ValueError:
                        invalid += 1  # 噪声可能给出越界坐标
                decisions = gate.filter_batch(items)
                dropped = [(ev, r) for ev, r in decisions if r]
                if dropped or invalid:
                    _log_dropped_keys(dropped)
                    if frame_start - last_drop_log >= 2.0:
                        last_drop_log = frame_start
                        print(
                            f"[daemon] 过滤异常按键 {len(dropped) + invalid} 条"
                            f"（burst={sum(1 for _e, r in dropped if r == 'burst')},"
                            f" post_assert={sum(1 for _e, r in dropped if r == 'post_assert')},"
                            f" debounce={sum(1 for _e, r in dropped if r == 'debounce')},"
                            f" invalid={invalid}）",
                            flush=True,
                        )
                for ev, reason in decisions:
                    if reason:
                        continue
                    x, y, s = ev.x, ev.y, ev.state
                    if in_grace:
                        grace_dropped += 1
                        continue
                    if s == 1:  # 只处理按下
                        key = KeyEvent(x=x, y=y, state=s)
                        # 按键列号相对当前窗口（与渲染视图一致）
                        cols = to_cols(windowed(store.tasks, window.offset))
                        task, action = apply_key_action(cols, key, mapper)
                        # 记录原始坐标，便于排查"按键位置对不对"
                        print(f"[daemon] 按键 (x={x}, y={y}) -> {action}", flush=True)
                        if action == "new":
                            # 空列新建：点击「新建任务」打开输入框（CDP → 后台 worker）
                            def job(x=x):
                                ok, msg = handle_new()
                                print(f"[daemon] [new] 列 {x} -> {msg}", flush=True)
                            submit_cdp("new", job)
                            continue
                        if action == "voice_new":
                            # 空列语音：作用于新建任务输入区（开启/确认转写）
                            def job(x=x):
                                ok, msg = handle_voice_new()
                                print(f"[daemon] [voice_new] 列 {x} -> {msg}", flush=True)
                            submit_cdp("voice_new", job)
                            continue
                        if action == "send_new":
                            # 空列发送：发送新建任务输入区内容（创建新任务）
                            def job(x=x):
                                ok, msg = handle_send_new()
                                print(f"[daemon] [send_new] 列 {x} -> {msg}", flush=True)
                            submit_cdp("send_new", job)
                            continue
                        if task is None:
                            continue
                        if action == "select":
                            # 切换会话：不改任务状态，但要更新「选中列标记」（SPEC 3.6）。
                            # 先做本地乐观更新——CDP 往返几百毫秒，等同步回来才亮会明显滞后；
                            # 真实值由下一轮 session-sync 按侧边栏 DOM 纠偏。
                            cruise.sync_focus(x)  # 巡航焦点跟随 grid 选择
                            if mark_selected(store.tasks, task.id):
                                StateFile(STATE_PATH).write(store.tasks)
                                store.last_hash = None
                                render_and_send()
                            last_sync = 0.0  # 立刻拉一次真实会话状态（不必等 5s 周期）

                            def job(task=task, x=x):
                                ok, msg = handle_select(task)
                                print(
                                    f"[daemon] [select] 列 {x} ({task.label}) -> {msg}",
                                    flush=True,
                                )
                            submit_cdp("select", job)
                        elif action == "speak":
                            # 朗读：speak() 是子进程异步，立即返回，不阻塞主循环
                            ok, msg = handle_speak(task)
                            print(
                                f"[daemon] [speak] 列 {x} ({task.label}) -> {msg}",
                                flush=True,
                            )
                        elif action == "cancel":
                            # 取消：真正停止 WorkBuddy 任务（CDP 点停止按钮），
                            # 同时回写 monome 状态（ERROR 快闪，apply_key_action 已置位）。
                            # CDP + 回写都在 worker；主循环经 poll 感知文件变化后自然重渲染。
                            def job(task=task, x=x):
                                ok, msg = handle_cancel(task)
                                StateFile(STATE_PATH).write(store.tasks)
                                store.last_hash = None
                                print(
                                    f"[daemon] [cancel] 列 {x} ({task.label}) -> {msg}",
                                    flush=True,
                                )
                            submit_cdp("cancel", job)
                            # 本地立即渲染 ERROR 反馈（不等 worker 的 CDP 往返）
                            StateFile(STATE_PATH).write(store.tasks)
                            store.last_hash = None
                            render_and_send()
                        elif action == "voice":
                            # 语音输入：切到会话并点语音按钮（CDP → 后台 worker）
                            def job(task=task, x=x):
                                ok, msg = handle_voice(task)
                                print(
                                    f"[daemon] [voice] 列 {x} ({task.label}) -> {msg}",
                                    flush=True,
                                )
                            submit_cdp("voice", job)
                        elif action == "send":
                            # 发送消息：切到会话并点发送按钮（CDP → 后台 worker）
                            def job(task=task, x=x):
                                ok, msg = handle_send(task)
                                print(
                                    f"[daemon] [send] 列 {x} ({task.label}) -> {msg}",
                                    flush=True,
                                )
                            submit_cdp("send", job)
                        else:
                            # 状态类动作：回写状态文件并立即渲染推送
                            StateFile(STATE_PATH).write(store.tasks)
                            store.last_hash = None  # 强制下一轮生效
                            render_and_send()
                            print(
                                f"[daemon] [{action}] 列 {x} ({task.label})",
                                flush=True,
                            )

            # 3.5 轮询 arc 旋钮事件（v2.3：每帧排空全部积压事件，同环 delta 合并）。
            # 原实现每帧只取 1 条（30 FPS = 每秒消化 30 条），而快拧时编码器
            # 一秒报几十~上百条 → 事件在 socket 缓冲区越积越多，之后的环操作
            # 全部排队延迟（实测"拧完好几秒还在动"）。排空 + 合并后语义不变：
            # apply_delta 内部本来就是按累积量循环步进。
            if arc is not None:
                deltas = [0, 0, 0, 0]
                arc_presses: list[int] = []  # 本帧按下（press）的旋钮编号
                while True:
                    enc = arc.poll_enc()
                    if enc is None:
                        break
                    if in_grace:
                        grace_dropped += 1
                        continue
                    kind, n, val = enc
                    if kind == "delta":
                        deltas[n] += val
                    elif val == 1:
                        arc_presses.append(n)
                # 按下防抖：机械抖动/拧动扭矩会在几十 ms 内连发 press，
                # 一帧内的多个 press 只认一次（同一防抖窗口也覆盖跨帧连发）。
                if arc_presses:
                    now_p = time.monotonic()
                    if now_p - last_arc_confirm < ARC_CONFIRM_DEBOUNCE_SEC:
                        arc_presses = []
                    else:
                        last_arc_confirm = now_p
                        arc_presses = arc_presses[:1]
                # ---- 转动（四环各应用一次合并后的 delta）----
                if deltas[0]:
                    cruise.apply_delta(deltas[0])
                if deltas[1]:
                    # ring 1 回答滚轮：满阈值产生滚动 tick → CDP 滚动对话视图。
                    # 队列有积压时合并丢弃（转动很快时不必每 tick 都滚）。
                    ticks = scroller.apply_delta(deltas[1])
                    if ticks and cdp_q.qsize() < 4:
                        dy = ticks * 0.5 * scroller.viewport_px

                        def job(dy=dy):
                            r = scroll_chat(dy)
                            if r:
                                rng = max(1.0, r["sh"] - r["ch"])
                                scroller.sync(r["st"] / rng, r["ch"] / max(1.0, r["sh"]))
                        submit_cdp("scroll", job)
                if deltas[2]:
                    # ring 2 审批选择器：转动移动选项游标（有审批时才响应）
                    approval.apply_delta(deltas[2])
                if deltas[3]:
                    # ring 3 转动：横向滚动 grid 显示窗口（任务 > 16 时）
                    old_off = window.offset
                    window.set_total(len(store.tasks))
                    new_off = window.apply_delta(deltas[3])
                    if new_off != old_off:
                        print(
                            f"[daemon] [arc window] 窗口 {old_off} -> {new_off} "
                            f"(共 {len(store.tasks)} 个任务)",
                            flush=True,
                        )
                # ---- 按下（一帧最多一次，见上方防抖）----
                for n in arc_presses:
                    if n == 0:
                        # 巡航确认：焦点列有任务→切会话；空列→新建
                        col = cruise.confirm()
                        cols = to_cols(windowed(store.tasks, window.offset))
                        task = cols[col]
                        print(
                            f"[daemon] [arc] 巡航确认 列 {col} "
                            f"({task.label if task else '空列'})",
                            flush=True,
                        )
                        if task is None:
                            def job(col=col):
                                ok, msg = handle_new()
                                print(
                                    f"[daemon] [arc new] 列 {col} -> {msg}",
                                    flush=True,
                                )
                            submit_cdp("new", job)
                        else:
                            def job(task=task, col=col):
                                ok, msg = handle_select(task)
                                print(
                                    f"[daemon] [arc select] 列 {col} "
                                    f"({task.label}) -> {msg}",
                                    flush=True,
                                )
                            submit_cdp("select", job)
                    elif n == 1:
                        # ring 1 按下：跳到对话底部
                        scroller.jump_bottom()

                        def job():
                            r = scroll_chat_bottom()
                            if r:
                                rng = max(1.0, r["sh"] - r["ch"])
                                scroller.sync(r["st"] / rng, r["ch"] / max(1.0, r["sh"]))
                        submit_cdp("scroll-bottom", job)
                    elif n == 2:
                        # ring 2 按下：点击被选审批选项
                        sel = approval.confirm()
                        if sel is not None:
                            print(
                                f"[daemon] [arc approve] 选项 {sel} "
                                f"({approval.options[sel]})",
                                flush=True,
                            )

                            def job(sel=sel):
                                try:
                                    r = click_approval(sel)
                                    print(f"[daemon] [arc approve] -> {r}", flush=True)
                                except CdpError as e:
                                    print(f"[daemon] [arc approve] 失败: {e}", flush=True)
                            submit_cdp("approve", job)
                            approval.clear()  # 乐观清空，轮询再按真实状态填
                    elif n == 3:
                        # ring 3 按下：窗口跳回第一页
                        if window.offset != 0:
                            window.reset()
                            print("[daemon] [arc window] 窗口回到第一页", flush=True)

            # 4. 自适应 sleep：补足到目标帧间隔（避免固定 sleep 导致帧率漂移）
            elapsed = time.monotonic() - frame_start
            remaining = frame_interval - elapsed
            if remaining > 0:
                _t_sleep = time.monotonic()
                if _sleep_broken:
                    # 系统定时器精度不足：忙等补足（保证 30fps，代价是单核 CPU）
                    _deadline = frame_start + frame_interval
                    while time.monotonic() < _deadline:
                        pass
                else:
                    # 动态补偿 sleep 的系统性超时（macOS 上稳定多睡 3~4ms，
                    # 不补偿的话 30fps 只能跑到 26.7fps）
                    _req = remaining - _sleep_comp
                    if _req > 0:
                        time.sleep(_req)
                    _over = (time.monotonic() - _t_sleep) - _req
                    stat_sleep_over += _over
                    _sleep_comp = _sleep_comp * 0.85 + _over * 0.15
                    # 一次明显超时即判定精度不足（正常应为 1~5ms）
                    if _over > SLEEP_BROKEN_THRESHOLD and _busy_setting != "off":
                        _sleep_broken = True
                        print(
                            f"[daemon] 系统定时器精度不足（睡眠超出 {_over * 1000:.0f}ms，"
                            f"通常由 App Nap 合并定时器导致），已切换为忙等以保证帧率",
                            flush=True,
                        )

            # 帧率诊断：每 10s 一行，用于定位「水波纹不够流畅」
            stat_frames += 1
            stat_cost += elapsed
            _now_stat = time.monotonic()
            if _now_stat - stat_start >= 10.0:
                span = _now_stat - stat_start
                print(
                    f"[daemon] 帧率 {stat_frames / span:.1f} fps（目标 {FPS:.0f}），"
                    f"帧耗时 {stat_cost / stat_frames * 1000:.1f} ms"
                    f"（渲染+发送 {stat_send / stat_frames * 1000:.1f} ms），"
                    f"睡眠超时 {stat_sleep_over / stat_frames * 1000:.1f} ms/帧",
                    flush=True,
                )
                stat_start = _now_stat
                stat_frames = 0
                stat_cost = 0.0
                stat_send = 0.0
                stat_sleep_over = 0.0
    except KeyboardInterrupt:
        pass
    finally:
        if arc is not None:
            try:
                arc.clear()
            except Exception:  # noqa: BLE001
                pass
            arc.close()
        if conn is not None:
            try:
                grid.render([])
                conn.send_frame(grid.levels)
            except Exception:  # noqa: BLE001 - 清屏失败不影响退出
                pass
            conn.close()
        print("[daemon] 已退出，清屏。", flush=True)


if __name__ == "__main__":
    run()
