"""文本提取 + 离线语音朗读（契约见 SPEC.md 第 12 章，跨平台见 v2.7）。

两部分能力，彼此独立、均可测：

1. 文本提取：从 transcript 文件（~/.workbuddy/projects/<dir>/<session_id>.jsonl）
   提取该会话「最新一轮 assistant 的完整回答文本」。
2. 朗读：按平台分发后端——
   - Windows：SAPI（win32com）本地「Microsoft Huihui Desktop」语音，零网络、零 Edge。
   - macOS：系统自带 `say` 命令，美嘉（Meijia）离线中文语音，零依赖。
   后端不可用时安全降级（不抛异常，daemon 不崩溃）。

纯函数（提取逻辑）与 IO（读文件 / 朗读）分离，便于测试。
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

_IS_MAC = sys.platform == "darwin"

# Windows 后端：兼容可选依赖 win32com，未安装时朗读安全降级，但模块仍可 import。
try:
    import win32com.client  # type: ignore
    import pythoncom  # type: ignore
    _SAPI_AVAILABLE = True
except ImportError:  # pragma: no cover - 依赖缺失路径
    win32com = None  # type: ignore
    pythoncom = None  # type: ignore
    _SAPI_AVAILABLE = False

# macOS 后端：系统自带 say（婷婷为内置离线中文语音）。
_SAY_AVAILABLE = _IS_MAC and shutil.which("say") is not None

# 任一朗读后端可用即视为可朗读。
_TTS_AVAILABLE = _SAY_AVAILABLE or _SAPI_AVAILABLE


PROJECTS_DIR_DEFAULT = os.path.expanduser("~/.workbuddy/projects")

# 微软离线中文女声（SAPI 名）。速度最快，无需联网/Edge。
VOICE_HUIHUI = "Microsoft Huihui Desktop"
RATE_FAST = 10  # SAPI 语速 -10..10，正值加快；10 = 最快

# macOS say 语音与语速。
# 语音按优先级回退：美嘉（用户偏好）→ 婷婷 → 系统默认（不传 -v）。
# 注意：say -v '?' 列表**不包含**按需下载的中文语音，不能靠列表判断可用性；
# say -v <不存在的名字> 也不报错（exit 0），只生成一个 ~512 字节的空音频。
# 因此必须试合成一次、按音频体量判断（见 _say_voice_works）。
SAY_VOICE_PREFERENCES = ("Meijia", "Tingting")
# 语速：say 的 -r 实测在 900 处饱和（900 与 1200 生成的音频等长），即最快；
# 但 900 实听偏赶，600 是「比默认快约 2.3 倍、仍听得清」的折中值（用户选定）。
SAY_RATE = int(os.environ.get("MONOMEWB_SAY_RATE", "600"))


# ---------- 文本提取（纯逻辑，可测）----------

def _is_lead_in(text: str) -> bool:
    """判断一段 assistant 文本是不是「过渡引子」而不是正文（v2.20）。

    WorkBuddy 的一次回答通常由若干条 assistant 消息组成：
    中间夹着「让我先看看…」「接下来检查…：」这类引子，最后才是完整回答。
    引子的共同特征：**很短、且以冒号结尾**（引出下一步动作）。
    朗读时这些引子是噪音，实测用户要的是完整正文。

    阈值取 150 字：正文极少这么短还以冒号结尾；而真实的短回答（如「好的」）
    不会以冒号收尾，不会被误杀。
    """
    s = text.strip()
    if not s or len(s) >= 150:
        return False
    if s.endswith(("：", ":", "…", "...")):
        return True
    return bool(re.match(r"^(让我|我来|我先|接下来|现在|先看|先检查|好的[，,])", s))


def extract_latest_answer(
    transcript_lines: list[str],
) -> str:
    """从 transcript 的 jsonl 行中提取「最新一轮 assistant 的完整回答文本」。

    规则（v2.20 起）：
    - 找到最后一条 user 消息的位置，取它之后**所有** assistant 文本，
      过滤掉过渡引子后拼接——这样「分了好几段」的回答不会只读到最后一段。
    - 若全被过滤，退回最后一条 assistant 文本。
    - 若无 user 消息，退化为「最后一条 assistant 消息的文本」。
    - 返回纯文本（可能为空字符串）。

    v2.19 及以前只取最后一条——当回答被拆成多条正文时，用户听到的只是结尾那段。

    这是纯函数：传入行列表，返回字符串，便于单元测试。
    """
    # 解析出 (role, text) 序列，仅保留 message 行
    messages: list[tuple[str, str]] = []
    for line in transcript_lines:
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if d.get("type") != "message":
            continue
        role = d.get("role")
        if role not in ("user", "assistant"):
            continue
        parts: list[str] = []
        for c in d.get("content", []):
            if not isinstance(c, dict):
                continue
            if c.get("type") in ("output_text", "text"):
                t = c.get("text", "")
                if t:
                    parts.append(t)
        messages.append((role, "".join(parts)))

    # 定位最后一条 user 消息
    last_user_idx = -1
    for i in range(len(messages) - 1, -1, -1):
        if messages[i][0] == "user":
            last_user_idx = i
            break

    # 取 user 之后的 assistant 文本：过滤引子后拼接正文
    tails = [
        text
        for role, text in messages[last_user_idx + 1:]
        if role == "assistant" and text
    ]
    body = [t for t in tails if not _is_lead_in(t)]
    if body:
        return "\n\n".join(body)
    if tails:
        return tails[-1]

    # 退化：最后一条 assistant 消息
    for role, text in reversed(messages):
        if role == "assistant" and text:
            return text
    return ""


def clean_for_speech(text: str) -> str:
    """清理文本中的 markdown/代码符号，使其适合语音朗读。

    去掉加粗/斜体/代码/标题/列表/链接/表格等 markdown 语法，压缩空白。
    纯函数，便于测试。
    """
    # HTML 实体反转义：transcript 里偶有 `&lt;服务名&gt;` 这种存储形式（v2.20）。
    # &nbsp; 是不间断空格，替换成普通空格才能被后面的空白压缩处理。
    text = html.unescape(text).replace("\u00a0", " ")

    # 尖括号必须去掉（v2.20）：macOS 的 `say` 会把 <...> 当成语音标记（类似 SSML）
    # 连同内容一起吞掉。实测同一句话「目录约定 ~/services/<服务名>/ …」朗读时长
    # 从 3.60s 掉到 1.42s——丢了大半，用户听感就是"内容被截断"。
    # 只删括号本身，保留里面的文字（<服务名> → 服务名）。
    text = re.sub(r"[<>]", "", text)

    # 代码块（```...```）
    text = re.sub(r"```[^`]*```", " ", text, flags=re.DOTALL)
    # 行内代码 `...`
    text = re.sub(r"`([^`]*)`", r"\1", text)
    # 加粗 / 斜体
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"__([^_]+)__", r"\1", text)
    # 链接 [text](url) -> text
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    # 标题 # （行首）
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    # 无序列表符号（行首 - * +）
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    # 有序列表（行首 1. 2) 等）
    text = re.sub(r"^\s*\d+[.)]\s+", "", text, flags=re.MULTILINE)
    # 表格：竖线分隔 + 分隔行
    text = re.sub(r"\|", " ", text)
    text = re.sub(r"^\s*[-:]+\s*$", " ", text, flags=re.MULTILINE)
    # 压缩空白
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n+", " ", text)
    return text.strip()


def _find_transcript(session_id: str, projects_dir: str = PROJECTS_DIR_DEFAULT) -> str | None:
    """按 session_id 在 projects 目录下查找 transcript 文件（IO）。

    文件名即 <session_id>.jsonl，位于 ~/.workbuddy/projects/<project-dir>/ 下。
    遍历 projects 目录（浅层）查找。找不到返回 None。
    """
    base = Path(projects_dir)
    if not base.is_dir():
        return None
    fname = f"{session_id}.jsonl"
    for child in base.iterdir():
        if child.is_dir():
            candidate = child / fname
            if candidate.is_file():
                return str(candidate)
    return None


def get_latest_answer(session_id: str, projects_dir: str = PROJECTS_DIR_DEFAULT) -> str:
    """按 session_id 读取 transcript 并返回最新回答文本（IO 封装）。

    找不到文件 / 读取失败 / 无内容时返回空字符串（不抛异常）。
    """
    path = _find_transcript(session_id, projects_dir)
    if path is None:
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return ""
    return extract_latest_answer(lines)


# ---------- 朗读（IO）----------

# 当前朗读子进程。朗读用独立子进程（Windows 进程内同步 Speak 阻塞到读完；
# macOS 直接拉起 say），停止朗读 = kill 该子进程，可靠且无跨线程 COM marshaling 问题。
_SPEAK_LOCK = threading.Lock()
_current_proc: subprocess.Popen | None = None


def _speak_child_code(rate: int) -> str:
    """生成 Windows 子进程的朗读代码：独立进程内同步 Speak，读 stdin 直到结束。"""
    return (
        "import sys, pythoncom, win32com.client\n"
        "pythoncom.CoInitialize()\n"
        "v = win32com.client.Dispatch('SAPI.SpVoice')\n"
        "for vv in v.GetVoices():\n"
        "    if 'Huihui' in vv.GetDescription():\n"
        "        v.Voice = vv\n"
        "        break\n"
        f"v.Rate = {rate}\n"
        "data = sys.stdin.buffer.read().decode('utf-8') if sys.stdin else ''\n"
        "if data:\n"
        "    v.Speak(data)\n"
    )


# 语音可用性探测结果缓存（None = 尚未探测；"" = 用系统默认语音）
_voice_cache: str | None = None


def _say_voice_works(name: str) -> bool:
    """探测某个 say 语音是否真的可用（IO）。

    不能用 `say -v '?'` 判断：macOS 按需下载的中文语音（美嘉/婷婷）不会出现在
    该列表里。也不能只看退出码：`say -v <未知名>` 返回 0，但只产出一个约
    512 字节的空音频。所以试合成一个单字，按音频体量判断（正常单字 > 4KB）。
    """
    out = os.path.join(
        tempfile.gettempdir(), f".mwb-voice-check-{os.getpid()}.aiff"
    )
    try:
        r = subprocess.run(
            ["say", "-v", name, "-o", out, "测"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return r.returncode == 0 and os.path.getsize(out) > 4096
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        try:
            os.unlink(out)
        except OSError:
            pass


def _resolve_voice() -> str:
    """解析实际使用的 say 语音名（空串 = 不传 -v，用系统默认语音）。

    优先级：`MONOMEWB_SAY_VOICE` 环境变量 > `SAY_VOICE_PREFERENCES` 中第一个
    真正可用的 > 空（系统默认）。结果进程内缓存，只在首次朗读付一次探测开销。
    """
    global _voice_cache
    if _voice_cache is not None:
        return _voice_cache
    env = os.environ.get("MONOMEWB_SAY_VOICE")
    if env is not None:
        _voice_cache = env
        return _voice_cache
    for cand in SAY_VOICE_PREFERENCES:
        if _say_voice_works(cand):
            _voice_cache = cand
            return _voice_cache
    _voice_cache = ""
    return _voice_cache


def _speak_argv(rate: int) -> list[str]:
    """按平台返回朗读子进程命令行（文本统一走 stdin）。"""
    if _IS_MAC:
        # say 不带文本参数时从 stdin 读取；-v 语音、-r 语速
        argv = ["say"]
        voice = _resolve_voice()
        if voice:
            argv += ["-v", voice]
        argv += ["-r", str(SAY_RATE)]
        return argv
    return [sys.executable, "-c", _speak_child_code(rate)]


def speak(text: str, rate: int = RATE_FAST) -> bool:
    """启动朗读（异步，立即返回）。返回是否成功启动。

    每次朗读启动一个独立子进程；停止朗读调用 stop() kill 该进程。
    """
    global _current_proc
    if not _TTS_AVAILABLE:
        return False
    # 朗读前清理 markdown/代码符号（否则会念出 **、`、# 等，听起来是乱码）
    text = clean_for_speech(text)
    text = text.strip()
    if not text:
        return False
    with _SPEAK_LOCK:
        # 已有朗读在跑，不重复启动
        if _current_proc is not None and _current_proc.poll() is None:
            return False
        try:
            proc = subprocess.Popen(
                _speak_argv(rate),
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return False
        try:
            proc.stdin.write(text.encode("utf-8"))
            proc.stdin.close()
        except OSError:  # 子进程提前退出等
            try:
                proc.kill()
            except OSError:
                pass
            _current_proc = None
            return False
        _current_proc = proc
        return True


def stop() -> bool:
    """停止当前朗读。返回是否有朗读被停止。"""
    global _current_proc
    with _SPEAK_LOCK:
        proc = _current_proc
        _current_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            return True
        return False


def is_speaking() -> bool:
    """是否有朗读正在进行。"""
    global _current_proc
    proc = _current_proc
    if proc is not None and proc.poll() is None:
        return True
    _current_proc = None
    return False


if __name__ == "__main__":
    # 冒烟测试：启动朗读，1.5 秒后停止，验证 toggle 流程
    print("启动朗读...")
    ok = speak("朗读功能测试，你好，这是一段用来测试停止的文本。" * 5)
    print("speak 返回:", ok, "| is_speaking:", is_speaking())
    time.sleep(1.5)
    print("触发停止...")
    print("stop 返回:", stop(), "| is_speaking:", is_speaking())
