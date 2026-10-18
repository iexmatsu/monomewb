# monomewb

用 **monome grid**（16×8）当 WorkBuddy 的物理任务控制键盘：每个 AI 会话占一列，状态用动画实时反映，按键直接操作会话（切换 / 停止 / 语音 / 朗读 / 发送）。

```
 ┌──────────────────────────────────────────────┐
 │  y=0  ▓  ▓  ░  ░   ← 状态区：动画反映 agent 状态 │
 │  y=1  ▓  ░  ▓  ░                              │
 │  y=2  ░  ▓  ▓  ░                              │
 │  y=3  ░  ░  ░  ▓                              │
 │  y=4  ●  ●  ●  ●   ← 朗读回答（toggle）        │
 │  y=5  ○  ○  ○  ○   ← 语音输入（toggle）        │
 │  y=6  ○  ○  ○  ○   ← 停止任务                  │
 │  y=7  ○  ○  ○  ○   ← 发送消息                  │
 └──────────────────────────────────────────────┘
   每列 = 一个会话（最多 16 个）
```

---

## 快速开始

### 1. 安装（uv）

包管理用 [uv](https://docs.astral.sh/uv/)（先装好 uv，Windows：`winget install astral-sh.uv`；macOS：`brew install uv`）。

```bash
git clone https://github.com/iexmatsu/monomewb.git
cd monomewb

# 创建项目内 .venv 并按 uv.lock 安装全部依赖（含 dev/pytest）
uv sync --extra dev

# 跑测试
uv run pytest -q
```

> **macOS 注意**：如果项目路径含空格（如外置卷 `Lightspeed - Data`），setuptools 的
> editable 安装会报 `EEXIST: mkdir` 失败。改用 `uv sync --extra dev --no-editable`
> 即可；注意此模式是「快照安装」，之后改了 `src/` 代码要重跑一次 sync 才生效
> （跑测试不受影响，pytest 配置直接走 `src/`）。

所有启动脚本（`start_tray.bat` / `start_tray.command` 等）都引用项目内 `.venv`（相对定位），仓库 clone 到任意路径都能直接用。

依赖：

| 包 | 用途 |
|---|---|
| `python-osc` | 与 serialosc 通信（推 LED、收按键） |
| `pystray` + `pillow` | 系统托盘 / macOS 菜单栏应用 |
| `websocket-client` | CDP：操作 WorkBuddy 主窗口（Windows / macOS） |
| `pywin32` | SAPI 离线中文朗读（仅 Windows；macOS 用系统自带 `say`，零依赖） |
| `mcp` | MCP server（**可选扩展**，见下文） |

### 2. 启动

**推荐：系统托盘**（取代手动启停脚本）

- Windows：双击 `start_tray.bat`
- macOS：双击 `start_tray.command`（图标在屏幕右上角菜单栏）

托盘图标：**亮绿色 = Daemon 运行中，灰色 = 已停止**。右键（macOS 左键点菜单栏图标）：

- `启动 Daemon` / `停止 Daemon`
- `退出程序`（会一并停止 Daemon）

开机自启（一次即可）：

- Windows：双击 `install_tray_autostart.bat`（卸载：`uninstall_tray_autostart.bat`）
- macOS：`bash install_tray_autostart_mac.sh`（注册 LaunchAgent；卸载：`bash uninstall_tray_autostart_mac.sh`）

> 迁移提醒：如果你之前是手动启的 daemon，迁到托盘前先停掉旧的（Windows `stop_daemon.bat`；macOS `bash stop_daemon.sh`），避免两个 Daemon 抢 serialosc 端口。

### 3. 接上键盘

确保 [serialosc](https://monome.org/docs/serialosc/) 在跑、grid 已连接。Daemon 会自动发现设备并推送帧，日志在 `~/.workbuddy/logs/monomewb-daemon.log`（可用 `MONOMEWB_LOG` 覆盖）。

> **幽灵按键（自动新建任务 / 自动开语音）已过滤**：daemon 会丢弃「成串到达」「`/sys/port` 重发后 300ms 内」「同键 200ms 内重复」的异常事件，并记到 `~/.workbuddy/logs/monomewb-keys.log`。
> 调参：`MONOMEWB_PORT_ASSERT_SILENCE_SEC`（静默窗，默认 0.3）、`MONOMEWB_PORT_ASSERT_INTERVAL`（保活间隔，默认 10）、`MONOMEWB_KEY_LOG`（取证日志路径）。

### 4. 接入 WorkBuddy（hook）

要让 grid 反映 agent 状态，需要注册 WorkBuddy hook。**每台机器跑一次**：

```bash
bash install_hooks.sh
```

它会生成 `~/.workbuddy/hooks/monomewb-hook.sh`（指向本项目 `.venv`），并检查 `~/.workbuddy/settings.json` / `mcp.json`，缺失时打印需要手动补充的配置片段（**缺 PreToolUse/PostToolUse 会导致任务永远到不了 WORKING**）。

改完**重启 WorkBuddy** 生效。

> **需要按键操作会话（切换/停止/语音/发送）时**，WorkBuddy 必须用 CDP 启动：
> Windows 双击 `start_workbuddy_cdp.bat`；macOS 双击 `start_workbuddy_cdp.command`
> （开 9222 调试端口）。平时用对应的 `start_workbuddy_normal.*` 恢复。
> CDP 不可用时，状态显示仍然工作，只有按键操作会降级。

---

## 按键布局

每个任务占一整列，命令键是底部固定行（对任何任务都可用）：

| 行 | 功能 | 说明 |
|---|---|---|
| y=0~3 | **状态区** | 4 点协同动画，反映 agent 实时状态（见下表） |
| y=4 | **朗读** | toggle：朗读 / 停止朗读该会话的最新回答（SAPI 离线中文女声） |
| y=5 | **语音输入** | toggle：按一次开启录音，再按一次确认转写（等价 Ctrl+D，但走 CDP 点按钮，不模拟按键） |
| y=6 | **停止** | 切到该会话并点「停止」按钮，真正中断 agent |
| y=7 | **发送** | 切到该会话并发送输入框内容（语音输入后可直接发送） |
| 按空列 | **新建会话** | 点 WorkBuddy「新建任务」打开输入框 |

### 状态区动画

| 状态 | 动画 | 含义 |
|---|---|---|
| `QUEUED` | 水波（value noise，2~6） | 空闲待命 |
| `THINKING` | 随机亮灭（0/8） | 思考中 |
| `WORKING` | 跑马灯（6~12） | 执行工具 / 输出回答 |
| `BLOCKED` | 慢闪（0~15，1Hz） | 等待审批 |
| `DONE` | 全亮（15） | 完成 |
| `ERROR` | 水波（同 QUEUED） | 被停止（主动停止 = 回到待命，无告警光效） |

### 选中列标记（v2.12）

WorkBuddy 里当前打开的那个会话，在 grid 上以**该列状态区中间两格（y=1、y=2）恒亮满亮 15** 标出，一眼就能定位"我现在在哪一列"。

- 位置标记，不参与任何动画（状态动画仍在 y=0、y=3 上继续）。
- 与侧边栏高亮同步，周期 2s（`MONOMEWB_SESSION_SYNC_INTERVAL`）。
- 在 grid 上按列切会话时立刻点亮该列（乐观更新），随后由 CDP 同步纠偏。
- 空列（新建区）不显示标记。

---

## 架构

三个独立进程，通过 `~/.workbuddy/monomewb-state.json` 协作：

```
 ┌──────────────┐   hook 事件    ┌──────────────────┐
 │ WorkBuddy    │ ─────────────► │ hook_sync        │  短进程（每事件一个）
 │ (agent)      │                │ 写状态文件        │
 └──────────────┘                └────────┬─────────┘
        ▲                                 │  ~/.workbuddy/monomewb-state.json
        │ CDP 操作                        ▼
        │                        ┌──────────────────┐
        └─────────────────────── │ daemon           │  长进程（唯一）
         （切会话/停止/语音/发送） │ 读→渲染→推 LED    │
                                 │ CDP 会话同步      │
                                 └────────┬─────────┘
                                          │ OSC (serialosc)
                                          ▼
                                 ┌──────────────────┐
                                 │ monome grid      │  16×8
                                 └──────────────────┘
```

| 进程 | 生命周期 | 职责 |
|---|---|---|
| **hook_sync** | 短进程 | WorkBuddy hook 事件 → 写状态文件（会话状态来源） |
| **daemon** | 长进程 | 读状态文件 → 渲染 → 推 LED；按键 → CDP 操作 WorkBuddy；CDP 同步会话列表 |
| **mcp_server** | 短进程（可选） | 让 agent **主动**在 grid 上创建/更新自定义任务 |

### MCP 是可选扩展，不是核心依赖

你停掉 MCP 后 grid 照常工作，是因为**显示的任务来自 hook（会话），不是 MCP**。

- **核心体验**（会话状态显示 + 按键操作）由 `hook_sync` + `daemon` 提供，**不需要 MCP**。
- **MCP** 提供的是 agent 主动写入通道（`register_task` / `update_task_progress` / `list_tasks` / `approve_task`），用于把多步骤任务的子进度可视化到物理键盘。

两者数据上共享状态文件、功能上互补（一个写、一个读+显+操作），因此**不合并**：合并会让 daemon 既要跑 20fps 渲染长循环，又要响应 stdio 请求，架构反而变复杂。

---

## 状态流转

```
用户发消息 → THINKING(随机亮灭)
          → PreToolUse → WORKING(跑马灯)
          → ...多轮工具调用，每轮都回到 WORKING...
          → Stop → QUEUED(水波，1.5s 宽限后生效)
```

两个已修复的坑（回归测试覆盖）：

1. **多轮 request**：WorkBuddy 的 `Stop` 是「每轮响应结束」触发，不是整个 request 结束。多轮时前一轮 Stop 会把状态置回 QUEUED，而 `QUEUED→WORKING` 在迁移表里非法 → 卡死。修复：`WORKING` 类事件直接置位。
2. **SessionStart 降级**：每次发消息会同时触发 `SessionStart`（目标 QUEUED）+ `UserPromptSubmit`（目标 THINKING），并发短进程顺序不保证，SessionStart 晚到就会把 THINKING 冲成 QUEUED。修复：**SessionStart 不降级活跃状态**（它只表示"会话被激活"，`Stop` 才是结束信号）。

排查状态问题先看事件日志：`~/.workbuddy/logs/hook-events.log`（每次事件一行：时间 / 事件名 / 会话 / 应用后状态）。

---

## 目录结构

```
src/monomewb/
├── model.py          领域模型 TaskState / Task（含 idle_since 宽限期字段）
├── state.py          状态文件原子读写（含 16MB 自愈阈值）
├── grid.py           16×8 帧缓冲 + 渲染 + 状态动画
├── keys.py           按键 → 动作映射（布局定义在此）
├── serial.py         serialosc 通信
├── daemon.py         常驻主循环（渲染 / 按键 / CDP 同步）
├── hook_sync.py      hook 事件 → 状态文件（状态机核心）
├── session_switch.py CDP：切会话 / 停止 / 语音 / 发送 / 新建 / 归档
├── session_sync.py   CDP 会话列表同步（让 grid 显示所有会话）
├── tts.py            回答朗读（SAPI 子进程）
├── tray.py           系统托盘应用
├── mcp_server.py     MCP server（可选）
└── mcp_tools.py      MCP 工具逻辑（可选）
```

---

## 脚本

| Windows | macOS | 用途 |
|---|---|---|
| `start_tray.bat` | `start_tray.command` | **推荐入口**：启动系统托盘/菜单栏（自动拉起 Daemon） |
| `install_tray_autostart.bat` / `uninstall_tray_autostart.bat` | `install_tray_autostart_mac.sh` / `uninstall_tray_autostart_mac.sh` | 开机自启托盘 安装 / 卸载（macOS 用 LaunchAgent） |
| `start_workbuddy_cdp.bat` / `start_workbuddy_normal.bat` | `start_workbuddy_cdp.command` / `start_workbuddy_normal.command` | 以 CDP 模式 / 普通模式启动 WorkBuddy |
| — | `workbuddy_cdp_launch.sh` | CDP 启动核心逻辑（非交互，供 .command 与登录自启共用） |
| — | `install_workbuddy_cdp_autostart_mac.sh` / `uninstall_workbuddy_cdp_autostart_mac.sh` | WorkBuddy CDP 模式**登录自启** 安装 / 卸载（macOS LaunchAgent） |
| `start_daemon.bat` / `start_daemon_hidden.bat` / `stop_daemon.bat` | `start_daemon.command` / `stop_daemon.sh` | 旧的手动启停（托盘已取代，保留备用） |
| `install_hooks.sh` | `install_hooks.sh`（同一脚本，跨平台） | 换机安装：生成 hook 脚本（指向本项目 .venv）并检查 WorkBuddy 配置 |

> 所有脚本相对定位项目内 `.venv`，无硬编码路径；Windows `.bat` 脚本必须纯 ASCII（中文会被 GBK 解码乱码），macOS `.command`/`.sh` 无此限制。

### 换机迁移清单

1. 装 [uv](https://docs.astral.sh/uv/) 和 Git，clone 仓库；
2. `uv sync --extra dev`（建项目 `.venv`，依赖按 `uv.lock` 锁定）；
3. `bash install_hooks.sh`（生成 hook + 按提示补 `settings.json` / `mcp.json`）；
4. 启动托盘：Windows 双击 `start_tray.bat`，macOS 双击 `start_tray.command`；需要按键操作时 WorkBuddy 用对应的 `start_workbuddy_cdp.*` 启动；
5. （可选）注册开机自启（见上表）。

---

## 测试

```bash
uv run pytest -q
```

242 个用例覆盖：状态机迁移、多轮/竞态回归、渲染帧、按键映射、状态文件持久化与自愈、CDP 熔断器、空列新建区语音/发送。
