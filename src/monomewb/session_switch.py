"""通过 Chrome DevTools Protocol (CDP) 切换 WorkBuddy 会话焦点（契约见 SPEC.md 第 11 章）。

原理：
- WorkBuddy 以 --remote-debugging-port=9222 启动时，渲染进程暴露 CDP。
- 会话列表是 DOM 里的 .conversation-item 元素，每个带 data-conversation-id 属性
  （值 = session_id，与 hook 里的 session_id 一致）。
- 切换 = 找到对应 data-conversation-id 的元素，调用其 .cb-agent-card 的 click()。

纯函数与 IO 分离：connect/eval 是 IO，switch_to / list_conversations 是可测逻辑。
本模块只在 CDP 可用时被 daemon 调用；CDP 不可用时安全降级（不抛异常）。
"""
from __future__ import annotations

import http.client
import json
import time

# 兼容可选依赖：websocket-client 未安装时，本模块所有 IO 函数抛 RuntimeError，
# 但模块仍可 import（daemon 启动不因此失败）。
try:
    import websocket  # type: ignore
    _WS_AVAILABLE = True
except ImportError:  # pragma: no cover - 依赖缺失路径
    websocket = None  # type: ignore
    _WS_AVAILABLE = False


CDP_HTTP = "http://127.0.0.1:9222"

# 会话项选择器与属性名（实测于 WorkBuddy 5.6.2 / Electron 37）
_ITEM_SEL = ".conversation-item"
_ITEM_ID_ATTR = "data-conversation-id"
_CARD_SEL = ".cb-agent-card"
_SELECTED_CLS = "_selected_1ufy3_20"


class CdpError(RuntimeError):
    """CDP 交互失败（端口未开、连接拒绝、找不到元素等）。"""


def _is_available() -> bool:
    """判断 CDP 端口是否可达（快速探测 /json，直连回环、不走代理）。"""
    if not _WS_AVAILABLE:
        return False
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", 9222, timeout=0.5)
        conn.request("GET", "/json", headers={"Connection": "close"})
        return conn.getresponse().status == 200
    except Exception:  # noqa: BLE001 - 不可达即视为不可用
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


# WebSocket 调试地址缓存（v2.14）。
# 原本每次调用都先请求 /json 拿 target id：daemon 每 2s 同步 + 每次按键都要打一次，
# 而 WorkBuddy 的 CDP HTTP 端点偶发 `Remote end closed connection without response`
# （连接被服务端直接关闭）。缓存 target id 后绝大多数调用不再触碰 /json，
# 只有连接本身失败时才重新拉取（WorkBuddy 重启后 target id 会变）。
_WS_URL_CACHE: tuple[str, float] | None = None
_WS_URL_TTL = 60.0  # 缓存有效期（秒）；target id 在 WorkBuddy 生命周期内稳定


def _fetch_targets() -> list:
    """请求 /json，带一次重试。

    v2.14：不再用 urllib —— 它会读取 `http_proxy` 等环境变量，把发往
    127.0.0.1 的请求也丢给代理；而 launchd 启动的 daemon 与终端里的进程
    环境不同，会出现「终端能连、daemon 连不上」的诡异差异
    （表现为 `Remote end closed connection without response`）。
    http.client 直连回环地址，不理会任何代理设置，显式 Connection: close
    也避免服务端 keep-alive 处理差异。
    """
    last: Exception | None = None
    for attempt in (0, 1):
        conn = None
        try:
            conn = http.client.HTTPConnection("127.0.0.1", 9222, timeout=2)
            conn.request(
                "GET", "/json",
                headers={"Host": "127.0.0.1:9222", "Connection": "close"},
            )
            resp = conn.getresponse()
            return json.loads(resp.read())
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt == 0:
                time.sleep(0.05)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
    raise CdpError(f"无法访问 CDP /json: {last}")


def _page_ws_url(refresh: bool = False) -> str:
    """获取主窗口（type=page）的 WebSocket 调试地址（带缓存）。"""
    global _WS_URL_CACHE
    if not _WS_AVAILABLE:
        raise CdpError("websocket-client 未安装")
    if not refresh and _WS_URL_CACHE is not None:
        url, at = _WS_URL_CACHE
        if time.time() - at < _WS_URL_TTL:
            return url
    data = _fetch_targets()
    for t in data:
        if t.get("type") == "page" and "webSocketDebuggerUrl" in t:
            _WS_URL_CACHE = (t["webSocketDebuggerUrl"], time.time())
            return t["webSocketDebuggerUrl"]
    raise CdpError("未找到 type=page 的调试目标")


def _eval(ws, expr: str, timeout: float = 3.0):
    """通过已连接的 websocket 执行 JS，返回 result.value。"""
    ws.send(json.dumps({
        "id": 1,
        "method": "Runtime.evaluate",
        "params": {"expression": expr, "returnByValue": True, "awaitPromise": True},
    }))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            msg = json.loads(ws.recv())
        except websocket.WebSocketTimeoutException:  # type: ignore
            continue
        except Exception:  # noqa: BLE001
            break
        if msg.get("id") == 1:
            r = msg.get("result", {})
            if "exceptionDetails" in r:
                desc = r["exceptionDetails"].get("exception", {}).get("description")
                raise CdpError(f"JS 异常: {desc}")
            return r.get("result", {}).get("value")
    raise CdpError("CDP 求值超时")


# ---------- CDP 熔断器 ----------
# WorkBuddy 未以 --remote-debugging-port 启动时，urlopen/websocket 连接要
# 等数秒超时；若每次调用都真等，daemon 渲染主循环会被冻结（LED 动画卡顿）。
# 熔断器：一次连接失败后进入冷却期，期间所有调用立即抛 CdpError（不阻塞），
# 冷却结束后允许下一次真实尝试（成功则关闭熔断，自动恢复）。
_CB_COOLDOWN = 3.0  # 冷却秒数（WorkBuddy 重启后 ~3 秒即可自动恢复）
_cb_open_until = 0.0


def _cb_check() -> None:
    """熔断中立即失败（快速，不发起任何网络请求）。"""
    if time.time() < _cb_open_until:
        raise CdpError("CDP 熔断冷却中（WorkBuddy 未开调试端口？）")


def _cb_record(ok: bool) -> None:
    global _cb_open_until
    _cb_open_until = 0.0 if ok else time.time() + _CB_COOLDOWN


def _connect():
    """建立到主窗口渲染进程的 CDP 连接（调用方负责 close）。

    带熔断：冷却期内立即抛 CdpError；连接失败触发熔断，成功则解除。
    v2.14：失败后清缓存重试一次——WorkBuddy 重启会让旧 target id 失效，
    此时第一次连不上、拉新地址即可成功；偶发的连接被关闭也能自愈，
    不会因为一次抖动让 daemon 卡在"熔断冷却中"再也起不来。
    """
    global _WS_URL_CACHE
    _cb_check()
    last: Exception | None = None
    for attempt in (0, 1):
        try:
            url = _page_ws_url(refresh=(attempt == 1))
            # suppress_origin：Chrome 会拒绝带 Origin 的非浏览器连接，去掉 Origin 头即可连上。
            ws = websocket.create_connection(url, timeout=3, suppress_origin=True)
            _cb_record(True)
            return ws
        except CdpError as e:
            last = e
        except Exception as e:  # noqa: BLE001 - 连接失败统一转 CdpError
            last = e
        if attempt == 0:
            # 第一次失败：丢弃缓存的 target id，短暂等待后重试
            _WS_URL_CACHE = None
            time.sleep(0.1)
    _cb_record(False)
    raise CdpError(f"CDP 连接失败: {last}")


# ---------- 可测的纯逻辑 ----------

def extract_session_id(task_id: str) -> str | None:
    """从 hook 任务 id（"hook:<session_id>"）提取 session_id；非 hook 任务返回 None。"""
    if task_id.startswith("hook:"):
        return task_id[len("hook:"):]
    return None


def build_click_js(session_id: str) -> str:
    """生成按 data-conversation-id 定位并点击的 JS 代码（返回被点元素 id 或 null）。"""
    # 用 attribute selector 精确匹配，避免引号注入
    return (
        "(() => {"
        f"const el = document.querySelector('.conversation-item[data-conversation-id=\"{session_id}\"]');"
        "if (!el) return null;"
        "const card = el.querySelector('.cb-agent-card') || el;"
        "card.click();"
        f"return el.getAttribute('{_ITEM_ID_ATTR}');"
        "})()"
    )


def build_list_js() -> str:
    """生成枚举会话列表的 JS（返回 [{id, title, selected, running, tag, unread}]）。

    running：卡片内存在旋转菊花（wb-icon--spin）= agent 正在运行。
    tag：状态标签文字（如「待确认」），无则空串（实测很少出现，仅作辅助）。
    unread：卡片头部存在未读小绿点（_unreadDot_）= 任务完成且用户未查看。
    这三个字段是 CDP 侧的真实状态，用于纠正 hook 事件竞态导致的卡死状态；
    其中 unread 是 WorkBuddy 自己维护的「完成未读」标记（前端反编译确认：
    会话卡片在 hasUnread 时渲染 <span class="_unreadDot_...">），是判定
    「任务正常跑完」最可靠的信号。

    收起过滤（v1.6）：空间文件夹收起时，会话项 DOM 节点仍然保留（只是外层
    .collapsible-section-motion 容器加 `_collapsed_` class 做高度动画），
    不过滤的话收起的会话会一直挂在 grid 上。这里用 closest('[class*=_collapsed_]')
    把收起文件夹里的会话项排除掉（反编译确认：collapsed class 加在内容容器上）。
    """
    return (
        "(() => [...document.querySelectorAll('.conversation-item')]"
        ".filter(el => !el.closest('[class*=_collapsed_]'))"
        ".map(el => ({"
        f"id: el.getAttribute('{_ITEM_ID_ATTR}'),"
        "title: (el.innerText || '').replace(/\\s+/g,' ').trim().slice(0,60),"
        "selected: !!el.querySelector('.' + '_selected_1ufy3_20'),"
        "running: !!el.querySelector('.wb-icon--spin'),"
        "tag: ((el.querySelector('.cb-agent-card__status-tag')||{}).innerText||'').trim(),"
        "unread: !!el.querySelector('[class*=_unreadDot_]')"
        "})))()"
    )


def build_new_js() -> str:
    """生成点击「新建任务」按钮的 JS（打开新建输入框并聚焦）。

    按钮：<button class="conversation-list-tab-button ...">新建任务</button>
    实测点击后打开一个 contenteditable 输入框（placeholder「今天帮你做些什么？…」），
    但**不会自动聚焦**（activeElement 仍是 body）——焦点不在输入框时 Ctrl+D 等
    快捷键不生效，因此点击后等待渲染再显式 focus。
    返回 'clicked' / 'not found'。
    """
    return (
        "(async () => {"
        "const sleep = ms => new Promise(r => setTimeout(r, ms));"
        "const b = [...document.querySelectorAll('button')].find(el => (el.innerText||'').trim() === '新建任务');"
        "if (!b) return 'not found';"
        "b.click();"
        "await sleep(200);"  # 等 WorkBuddy 渲染新建输入区
        "const ed = document.querySelector('[contenteditable=\"true\"]');"
        "if (ed) ed.focus();"
        "return 'clicked';"
        "})()"
    )


# 新建任务页签激活标记：「新建任务」是页签按钮，激活时 class 含 active，
# 且侧栏无选中会话。这是区分「新建输入区」与「已有会话视图」的可靠特征
# （两者的输入框/语音/发送按钮 class 完全相同，无法用按钮选择器区分）。
_NEW_TAB_ACTIVE_JS = (
    "const nb = [...document.querySelectorAll('button')]"
    ".find(el => (el.innerText||'').trim() === '新建任务');"
    "if (!nb) return 'no_new_btn';"
    "if (!(nb.className||'').includes('active')) { nb.click(); await sleep(300); }"
    "const ed = document.querySelector('[contenteditable=\"true\"]');"
    "if (ed) ed.focus();"
)


def build_voice_new_js() -> str:
    """生成「新建任务输入区」语音输入 toggle 的 JS。

    与 build_voice_js 的差别：不依赖「当前焦点是某会话」，而是先确保
    新建页签处于激活态（未激活则点击「新建任务」切换过去并聚焦输入框）。
    录音中（voice-pill 出现）直接确认转写，**不切换视图**（否则打断录音）。

    返回 'started' / 'confirmed' / 'not_found' / 'no_new_btn'。
    """
    return (
        "(async () => {"
        "const sleep = ms => new Promise(r => setTimeout(r, ms));"
        # 1. 录音中 → 确认转写
        "let c = document.querySelector('.cr-voice-pill__confirm');"
        "if (!c) c = [...document.querySelectorAll('button')]"
        ".find(b => (b.getAttribute('aria-label')||'')==='完成' && (b.className||'').includes('voice-pill'));"
        "if (c) { c.click(); return 'confirmed'; }"
        # 2. 确保新建页签激活并聚焦输入框
        + _NEW_TAB_ACTIVE_JS +
        # 3. 点语音按钮开启录音
        "let t = document.querySelector('.cr-voice-trigger');"
        "if (!t) t = [...document.querySelectorAll('button')]"
        ".find(b => (b.getAttribute('aria-label')||'').includes('语音输入'));"
        "if (t) { t.click(); return 'started'; }"
        "return 'not_found';"
        "})()"
    )


def build_send_new_js() -> str:
    """生成「新建任务输入区」发送消息的 JS。

    先确保新建页签激活（未激活则点击「新建任务」切回，输入草稿保留——
    新建区是页签，切换不清空），再点「发送」按钮。
    返回 'sent' / 'disabled'（输入框为空）/ 'no_send' / 'no_new_btn'。
    """
    return (
        "(async () => {"
        "const sleep = ms => new Promise(r => setTimeout(r, ms));"
        + _NEW_TAB_ACTIVE_JS +
        "let btn = [...document.querySelectorAll('button')]"
        ".find(b => (b.getAttribute('aria-label')||'')==='发送');"
        "if (!btn) btn = [...document.querySelectorAll('button')]"
        ".find(b => { const c=(b.className||'').toString(); "
        "  return c.includes('cr-send-button') && !c.includes('--sending') && !c.includes('--stop'); });"
        "if (!btn) return 'no_send';"
        "if (btn.disabled) return 'disabled';"
        "btn.click();"
        "return 'sent';"
        "})()"
    )


def build_stop_js() -> str:
    """生成点击「停止」按钮（中断当前会话正在执行的 agent）的 JS。

    按钮：<button class="cr-send-button cr-send-button--sending" aria-label="停止">。
    仅当 agent 正在执行（按钮处于 sending/停止态）时才存在；空闲时同一位置是「发送」按钮。
    返回 'stopped'（已点击）/ 'not_sending'（无停止按钮，即未在执行）。
    """
    return (
        "(() => {"
        "let btn = [...document.querySelectorAll('button')]"
        ".find(b => (b.getAttribute('aria-label')||'')==='停止');"
        "if (!btn) btn = document.querySelector('.cr-send-button--sending');"
        "if (!btn) return 'not_sending';"
        "btn.click();"
        "return 'stopped';"
        "})()"
    )


def build_send_js() -> str:
    """生成点击「发送」按钮（发送当前输入框内容）的 JS。

    发送按钮：空闲时 <button class="cr-send-button" aria-label="发送">。
    agent 执行时它变成「停止」（cr-send-button--sending），此时无发送按钮。
    返回 'sent'（已点击发送）/ 'no_send'（无发送按钮，agent 正在执行或输入框为空）。
    """
    return (
        "(() => {"
        "let btn = [...document.querySelectorAll('button')]"
        ".find(b => (b.getAttribute('aria-label')||'')==='发送');"
        "if (!btn) btn = [...document.querySelectorAll('button')]"
        ".find(b => { const c=(b.className||'').toString(); "
        "  return c.includes('cr-send-button') && !c.includes('--sending') && !c.includes('--stop'); });"
        "if (!btn) return 'no_send';"
        "if (btn.disabled) return 'disabled';"
        "btn.click();"
        "return 'sent';"
        "})()"
    )


def build_voice_js() -> str:
    """生成「语音输入」toggle 的 JS：未激活→开启录音，已激活→确认转写。

    - 未激活：点 <button class="cr-voice-trigger" aria-label="语音输入 (Ctrl+D)"> 开启。
    - 已激活：点 <button class="cr-voice-pill__confirm" aria-label="完成"> 确认并开始转写
      （即用户说的"对号"；语音激活后 cr-voice-trigger 消失，换成 voice-pill）。
    返回 'started'（已开启）/ 'confirmed'（已确认转写）/ 'not_found'。
    """
    return (
        "(() => {"
        "let c = document.querySelector('.cr-voice-pill__confirm');"
        "if (!c) c = [...document.querySelectorAll('button')]"
        ".find(b => (b.getAttribute('aria-label')||'')==='完成' && b.className.includes('voice-pill'));"
        "if (c) { c.click(); return 'confirmed'; }"
        "let t = document.querySelector('.cr-voice-trigger');"
        "if (!t) t = [...document.querySelectorAll('button')]"
        ".find(b => (b.getAttribute('aria-label')||'').includes('语音输入'));"
        "if (t) { t.click(); return 'started'; }"
        "return 'not_found';"
        "})()"
    )


def build_archive_js(session_id: str) -> str:
    """生成归档指定会话的 JS（点该会话卡片上的 Archive 按钮，无需切换会话）。

    归档按钮在列表的会话卡片上（hover 才显示，但 DOM 里存在，click() 有效）。
    返回 'archived' / 'not_found' / 'no_btn' / 'disabled'（当前选中会话被 WorkBuddy 禁止归档）。
    """
    return (
        "(() => {"
        f"const el = document.querySelector('.conversation-item[data-conversation-id=\"{session_id}\"]');"
        "if (!el) return 'not_found';"
        "const btn = el.querySelector('button[aria-label=\"Archive\"], button[aria-label*=\"归档\"]');"
        "if (!btn) return 'no_btn';"
        "if (btn.disabled || /Disabled/i.test(btn.className)) return 'disabled';"
        "btn.click();"
        "return 'archived';"
        "})()"
    )


# ---------- arc ring 1/2：滚动与审批（v1.8）----------

# 对话视图滚动容器（实测于 WorkBuddy 5.7.x：sh 36900 / ch 849 的唯一大滚动区）
_SCROLL_SEL = ".cr-message-list"
# 会话内审批卡片选项（另有一种浮层变体 high-credit-approval-floating）
_APPROVAL_OPT_SEL = (
    ".conversation-high-credit-approval__option, "
    ".high-credit-approval-floating__option"
)


def build_scroll_js(dy: float) -> str:
    """生成滚动对话视图的 JS（dy>0 向下）。返回滚动后的 {st, sh, ch} 或 null。"""
    return (
        "(() => {"
        f"const el = document.querySelector('{_SCROLL_SEL}');"
        "if (!el) return null;"
        f"el.scrollTop += ({float(dy)});"
        "return {st: el.scrollTop, sh: el.scrollHeight, ch: el.clientHeight};"
        "})()"
    )


def build_scroll_bottom_js() -> str:
    """生成跳到对话底部的 JS。返回滚动后的 {st, sh, ch} 或 null。"""
    return (
        "(() => {"
        f"const el = document.querySelector('{_SCROLL_SEL}');"
        "if (!el) return null;"
        "el.scrollTop = el.scrollHeight;"
        "return {st: el.scrollTop, sh: el.scrollHeight, ch: el.clientHeight};"
        "})()"
    )


def build_view_state_js() -> str:
    """生成读取「当前视图状态」的 JS（arc ring 1/2 的慢速轮询源）。

    返回 {scroll: {st, sh, ch} | null, approval: [选项文字...]}：
    - scroll：对话滚动容器位置（无容器/当前在新建页签时为 null）。
    - approval：屏幕上审批卡片的选项文字列表（无卡片为空数组）。
      选项是 .conversation-high-credit-approval__option（含浮层变体），
      文案取自 __option-text（如 允许/本次会话始终允许/拒绝）。
    """
    return (
        "(() => {"
        f"const el = document.querySelector('{_SCROLL_SEL}');"
        "const scroll = el ? {st: el.scrollTop, sh: el.scrollHeight, ch: el.clientHeight} : null;"
        f"const opts = [...document.querySelectorAll('{_APPROVAL_OPT_SEL}')]"
        ".map(o => {"
        "  const t = o.querySelector('[class*=__option-text]');"
        "  return ((t ? t.innerText : o.innerText) || '').trim();"
        "}).filter(s => s);"
        "return {scroll, approval: opts};"
        "})()"
    )


def build_approval_click_js(index: int) -> str:
    """生成点击审批卡片第 index 个选项的 JS。

    返回 'clicked:<选项文字>' / 'no_card'（卡片已消失）/ 'bad_index'。
    """
    return (
        "(() => {"
        f"const opts = [...document.querySelectorAll('{_APPROVAL_OPT_SEL}')];"
        "if (!opts.length) return 'no_card';"
        f"const o = opts[{int(index)}];"
        "if (!o) return 'bad_index';"
        "const t = o.querySelector('[class*=__option-text]');"
        "const label = ((t ? t.innerText : o.innerText) || '').trim();"
        "o.click();"
        "return 'clicked:' + label;"
        "})()"
    )


def scroll_chat(dy: float) -> dict | None:
    """滚动对话视图 dy 像素（正=向下）。返回 {st, sh, ch} 或 None。CDP 不可用抛 CdpError。"""
    ws = _connect()
    try:
        return _eval(ws, build_scroll_js(dy))
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass


def scroll_chat_bottom() -> dict | None:
    """对话视图跳到底部。返回 {st, sh, ch} 或 None。CDP 不可用抛 CdpError。"""
    ws = _connect()
    try:
        return _eval(ws, build_scroll_bottom_js())
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass


def read_view_state() -> dict:
    """读取当前视图状态（滚动位置 + 审批选项）。CDP 不可用抛 CdpError。"""
    ws = _connect()
    try:
        return _eval(ws, build_view_state_js()) or {}
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass


def click_approval(index: int) -> str:
    """点击审批卡片第 index 个选项。返回 'clicked:<文字>' / 'no_card' / 'bad_index'。"""
    ws = _connect()
    try:
        result = _eval(ws, build_approval_click_js(index))
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    return str(result)


# ---------- IO 封装（供 daemon 调用）----------

def switch_to(session_id: str) -> bool:
    """切换 WorkBuddy 焦点到指定会话，成功返回 True。

    CDP 不可用或找不到会话时抛 CdpError（由调用方捕获降级）。
    """
    ws = _connect()
    try:
        result = _eval(ws, build_click_js(session_id))
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    return result == session_id


def new_conversation() -> bool:
    """点击「新建任务」按钮，打开新建会话输入框。成功返回 True。

    CDP 不可用或找不到按钮时抛 CdpError（由调用方捕获降级）。
    """
    ws = _connect()
    try:
        result = _eval(ws, build_new_js())
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    return result == "clicked"


def stop_current() -> bool:
    """点击当前焦点会话的「停止」按钮，中断正在执行的 agent。

    成功点击返回 True；按钮不存在（agent 未在执行/处于发送态）返回 False。
    CDP 不可用时抛 CdpError（由调用方捕获降级）。
    """
    ws = _connect()
    try:
        result = _eval(ws, build_stop_js())
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    return result == "stopped"


def send_message() -> str:
    """点击当前焦点会话的「发送」按钮，发送输入框内容。

    返回 'sent'（已点击发送）/ 'no_send'（无发送按钮，agent 执行中或输入框空）/ 'disabled'。
    CDP 不可用时抛 CdpError。
    """
    ws = _connect()
    try:
        result = _eval(ws, build_send_js())
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    return str(result)


def voice_input() -> str:
    """语音输入 toggle：未激活→开启录音，已激活→确认转写（CDP 点击，非模拟按键）。

    返回 'started'（已开启）/ 'confirmed'（已确认转写）/ 'not_found'。
    CDP 不可用时抛 CdpError。
    """
    ws = _connect()
    try:
        result = _eval(ws, build_voice_js())
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    return str(result)


def voice_input_new() -> str:
    """新建任务输入区的语音输入 toggle：未激活→开启录音，已激活→确认转写。

    不依赖会话焦点，先确保新建页签激活并聚焦输入框。
    返回 'started' / 'confirmed' / 'not_found' / 'no_new_btn'。
    CDP 不可用时抛 CdpError。
    """
    ws = _connect()
    try:
        result = _eval(ws, build_voice_new_js())
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    return str(result)


def send_message_new() -> str:
    """发送新建任务输入区的内容（先确保新建页签激活，草稿保留）。

    返回 'sent' / 'disabled'（输入框为空）/ 'no_send' / 'no_new_btn'。
    CDP 不可用时抛 CdpError。
    """
    ws = _connect()
    try:
        result = _eval(ws, build_send_new_js())
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    return str(result)


def archive_task(session_id: str) -> str:
    """归档指定会话（点该会话卡片上的 Archive 按钮，无需切换会话）。

    返回 'archived' / 'not_found' / 'no_btn' / 'disabled'（当前选中会话不可归档）。
    CDP 不可用时抛 CdpError。
    """
    ws = _connect()
    try:
        result = _eval(ws, build_archive_js(session_id))
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    return str(result)


def list_conversations() -> list[dict]:
    """枚举当前会话列表，返回 [{id, title, selected}]。"""
    ws = _connect()
    try:
        return _eval(ws, build_list_js()) or []
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass


def is_available() -> bool:
    """公开的可用性探测（daemon 启动时打印一次状态）。"""
    return _is_available()


if __name__ == "__main__":
    # 冒烟测试：打印会话列表 + 当前选中
    if not is_available():
        print("CDP 不可用（WorkBuddy 未以 --remote-debugging-port 启动？）")
    else:
        convs = list_conversations()
        for c in convs:
            mark = "*" if c["selected"] else " "
            print(f" {mark} {c['id']}  {c['title']}")
