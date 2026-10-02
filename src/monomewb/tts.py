"""文本提取 + 微软语音朗读（契约见 SPEC.md 第 12 章）。

两部分能力，彼此独立、均可测：

1. 文本提取：从 transcript 文件（~/.workbuddy/projects/<dir>/<session_id>.jsonl）
   提取该会话「最新一轮 assistant 的完整回答文本」。
2. 朗读：通过 Windows SAPI（win32com）用本地「Microsoft Huihui Desktop」语音朗读。
   - 零网络、零 Edge、即时发声（SAPI 本地合成，最快）。
   - win32com / SAPI 不可用时安全降级（不抛异常，daemon 不崩溃）。

纯函数（提取逻辑）与 IO（读文件 / 朗读）分离，便于测试。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

# 兼容可选依赖：win32com 未安装时，朗读函数抛 RuntimeError，但模块仍可 import。
try:
    import win32com.client  # type: ignore
    import pythoncom  # type: ignore
    _SAPI_AVAILABLE = True
except ImportError:  # pragma: no cover - 依赖缺失路径
    win32com = None  # type: ignore
    pythoncom = None  # type: ignore
    _SAPI_AVAILABLE = False


PROJECTS_DIR_DEFAULT = os.path.expanduser("~/.workbuddy/projects")

# 微软离线中文女声（SAPI 名）。速度最快，无需联网/Edge。
VOICE_HUIHUI = "Microsoft Huihui Desktop"
RATE_FAST = 10  # SAPI 语速 -10..10，正值加快；10 = 最快


# ---------- 文本提取（纯逻辑，可测）----------

def extract_latest_answer(
    transcript_lines: list[str],
) -> str:
    """从 transcript 的 jsonl 行中提取「最新一条 assistant 的回答文本」。

    规则：
    - 找到最后一条 user 消息的位置，取它之后**最后一条** assistant 消息的
      output_text/text 块（只取单条，不拼接所有——否则会把中间进展说明、
      工具调用间的碎碎念都拼进来，朗读时就是"乱码"）。
    - 若无 user 消息，退化为「最后一条 assistant 消息的文本」。
    - 返回纯文本（可能为空字符串）。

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

    # 取 user 之后的最后一条 assistant 文本（单条）
    for role, text in reversed(messages[last_user_idx + 1:]):
        if role == "assistant" and text:
            return text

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

# 当前朗读子进程。朗读用独立子进程（进程内同步 Speak 阻塞到读完），
# 停止朗读 = kill 该子进程，可靠且无跨线程 COM marshaling 问题。
_SPEAK_LOCK = threading.Lock()
_current_proc: subprocess.Popen | None = None


def _speak_child_code(rate: int) -> str:
    """生成子进程的朗读代码：独立进程内同步 Speak，读 stdin 直到结束。"""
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


def speak(text: str, rate: int = RATE_FAST) -> bool:
    """启动朗读（异步，立即返回）。返回是否成功启动。

    每次朗读启动一个独立子进程；停止朗读调用 stop() kill 该进程。
    """
    global _current_proc
    if not _SAPI_AVAILABLE:
        return False
    # 朗读前清理 markdown/代码符号（否则 SAPI 会念出 **、`、# 等，听起来是乱码）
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
                [sys.executable, "-c", _speak_child_code(rate)],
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
