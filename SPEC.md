# SPEC — monome grid × WorkBuddy 控制键盘

> 本文档是本项目所有代码的契约依据。采用 spec-first + TDD 开发：
> **先改 SPEC，再改测试，最后改实现。** 任何实现细节与本文档冲突时，以本文档为准，并同步修订本文档。

## 0. 目标

用 monome grid（16×8，每格 LED 支持 0–15 共 16 级亮度）作为 WorkBuddy 的多任务控制与可视化键盘：

- **LED 网格** = 环境态仪表盘（ambient dashboard），一眼看出多个并行 agent 的进度与状态。
- **按键** = 审批/调度台（后续迭代引入）。
- 目标：让用户在关键决策点拍板，其余交给 AI，最大化利用 AI 处理日常并行工作。

## 1. 硬件约定

| 项 | 值 |
|---|---|
| 型号 | monome grid 128（16×8） |
| 列数（x） | 16（0–15） |
| 行数（y） | 8（0–7） |
| 亮度范围 | 0–15 整数，0=灭，15=最亮 |
| 通信 | serialosc（OSC over UDP） |

- **坐标约定**：`x` 为水平（列，0–15），`y` 为垂直（行，0–7）。渲染输出统一为 `frame[y][x]` 的 8×16 亮度矩阵。
- **方向约定（竖条布局，v0.15）**：第 0 行在最上方（靠近 device 顶部）。**每个任务占一整列（8 格高）**：`y=0` 为状态灯，`y=1~3` 为进度条（从上向下），`y=4~7` 为命令键；16 列对应 16 个任务槽位。

## 2. 领域模型

### 2.1 TaskState（任务状态机）

一个 Task 在任意时刻处于以下**互斥状态之一**：

| 状态 | 含义 | 说明 |
|---|---|---|
| `QUEUED` | 排队等待 | 已登记，尚未开始执行 |
| `THINKING` | 思考中 | agent 在推理/规划 |
| `WORKING` | 执行工具 | agent 在调用工具/读写文件/运行命令 |
| `BLOCKED` | 等待人工 | 需要用户审批/输入，暂停 |
| `DONE` | 完成 | 正常结束 |
| `ERROR` | 出错 | 异常终止 |

**状态迁移规则**（非法迁移必须抛异常 `InvalidTransitionError`）：

```
QUEUED    → THINKING / ERROR
THINKING  → WORKING / BLOCKED / DONE / ERROR / QUEUED(重新入队)
WORKING   → THINKING / BLOCKED / DONE / ERROR
BLOCKED   → THINKING / WORKING / ERROR   （恢复后回到执行）
DONE      → （终态，不可迁移）
ERROR     → （终态，不可迁移）
```

- `DONE`、`ERROR` 为**终态**，不可再迁移。

### 2.2 Task（任务）

字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | str | 唯一标识 |
| `label` | str | 展示名（≤ 8 字符推荐，仅用于模拟器/日志） |
| `progress` | int | 0–3 整数，进度条完成的分格数（进度条 3 格，y=1~3） |
| `state` | TaskState | 当前状态 |
| `workspace` | str | 所属工作空间（非空字符串，仅作 label 前缀/排序语义） |

- `progress` 取值 0–3；越界（<0 或 >3）必须抛 `ValueError`。
- `progress == 3` 与 `state == DONE` 语义上应一致，但不强制自动联动（由上层保证）。
- `workspace` 非空字符串；竖条布局下不再用于 grid 物理分区，仅保留语义（label 前缀、日志、来源隔离）。

### 2.3 任务布局（竖条，第 8 步改造）

- grid 的 16 列对应 16 个任务槽位：**每个任务占一整列（8 格高）**。
- **最多 16 个任务**，超出部分不渲染（不抛错）。
- 分配规则：按 `priority` 降序、再按注册顺序（稳定排序）依次填入列 0–15。
- 不再按 workspace 做物理行分区（原「最多 2 workspace × 4 行」方案已废弃）。

### 2.4 GridState（帧缓冲）

- 保存一个 8×16 的亮度矩阵 `levels`，元素为 0–15 整数。
- 提供 `render(tasks)`：把一批 Task 按 2.3 布局规则渲染进矩阵。
- 每列对应一个 Task；未占用的列整列保持 0。

## 3. 渲染规则（核心契约）

### 3.1 亮度语义

| 语义 | 亮度值 |
|---|---|
| 灭（无任务 / 未点亮的分格） | 0 |
| 进度已完成的格 | `BASE_BRIGHT = 12` |
| 任务状态灯 | 见 3.3 状态灯 |
| 需要人工介入的醒目提醒 | `ALERT_BRIGHT = 15` |

### 3.2 布局（竖条 v0.15）

每列 8 格，自上而下：

| 行 y | 内容 |
|---|---|
| `0` | **状态灯**（固定显示任务状态，用亮度+动画区分） |
| `1~3` | 进度条（progress 格，纵向向下） |
| `4` | 朗读键（底标 8） |
| `5` | 暂停键（底标 4） |
| `6` | 优先级键（底标 4） |
| `7` | 取消键（底标 6） |

进度条绘制：前 `progress` 行（y = 1 .. progress）点亮为 `BASE_BRIGHT`。

### 3.3 状态灯（状态 → 亮度）

`y=0` 的状态灯固定显示任务状态，用亮度区分：

| 状态 | 状态灯亮度 | 备注 |
|---|---|---|
| `QUEUED` | 3 | 微弱（待命） |
| `THINKING` | 6 | 中等（思考） |
| `WORKING` | 12 | 亮（工作/回答） |
| `BLOCKED` | 15 | 最亮（等待审批） |
| `DONE` | 15 | 最亮（完成） |
| `ERROR` | 3 | 与 QUEUED 一致（已停止 = 回到空闲水波） |

> 亮度相近的状态（BLOCKED vs DONE、THINKING vs ERROR）靠动画（3.5）进一步区分：BLOCKED 闪烁、DONE 呼吸（v1.4）；THINKING 随机亮灭、ERROR 水波（v1.3 起与 QUEUED 一致——停止即回到空闲）。

### 3.4 渲染输出约束

- 输出矩阵尺寸恒为 8×16，元素为 0–15 整数。
- 纯函数：`render` 不修改传入的 Task 对象，无副作用。
- 未占用的列（Task 不足 16 个时）整列保持 0。

### 3.5 动画（时间驱动）

动画是**时间驱动**的，只在 daemon 的运行循环中生效（`render` 仍是纯静态函数）。新增带时间参数的渲染入口 `render_frame(tasks, t_seconds)`。

动画只调制**状态灯**（y=0）的亮度；进度条（BASE_BRIGHT）与命令键底标保持静态，保证信息稳定可读。

| 状态 | 动画 | 亮度范围 | 周期/频率 |
|---|---|---|---|
| `QUEUED` | 静态 | 3（不变） | — |
| `THINKING` | 呼吸（正弦缓动） | 3 ↔ 8 | 0.8s 一个完整周期 |
| `WORKING` | 呼吸（正弦缓动，快） | 6 ↔ 12 | 0.35s 一个完整周期 |
| `BLOCKED` | 方波闪烁 | 15 ↔ 0 | 1.0 Hz（0.5s 亮 / 0.5s 灭） |
| `ERROR` | value noise 水波 | 1 ~ 4 | 1.1 周期/秒（v1.3：停止 = 回到空闲，与 QUEUED 完全一致） |
| `DONE` | 呼吸灯（4 点同步正弦） | 4 ↔ 15 | 2.4s 周期（v1.4：完成 = 顺畅呼吸） |

约束：

- 亮度始终取整到 0–15 闭区间（`round`）。
- 呼吸用正弦：`bright = lo + (hi - lo) * (0.5 + 0.5 * sin(2πt / period))`。
- 方波用 `sin` 符号：`bright = hi if sin(2π * freq * t) >= 0 else 0`。
- daemon 以固定帧率（默认 `MONOMEWB_FPS=30`）持续渲染并推送，而非仅在状态变更时推送；状态无变更时仍以帧率刷新动画帧。
- 暂停（`paused=True`）任务的状态灯走 `QUEUED` 的静态（弱提示"暂停中"）。
- **帧定时精度（v2.15，macOS 特有）**：daemon 主循环用「自适应 sleep + 忙等」补足帧间隔。
  终端里跑的进程 sleep 精度正常（超出 1~5ms）；但 **launchd 启动的后台进程会被内核
  timer coalescing 合并定时器**——实测请求 17.8ms 实际睡 ~76ms，30fps 掉到 **10.9fps**，
  水波纹肉眼可见地一卡一卡（Windows 无此机制，所以 PC 上更顺）。
  处理：一旦某次 sleep 超出 `MONOMEWB_SLEEP_BROKEN_MS`（默认 20ms），自动切换忙等保证帧率
  （日志会打印一行提示）；LaunchAgent plist 里加 `ProcessType=Interactive` 从源头解除限制。
  `MONOMEWB_BUSY_WAIT=auto|on|off` 可强制策略。
- 每 10 秒打印一行帧率诊断：实测 fps、平均帧耗时、渲染+发送耗时、睡眠超时。
- **每帧零阻塞（v2.15）**：grid / arc 的事件 socket 改用 `setblocking(False)`。
  原先 `settimeout(0.005)`，每轮排空都要**等满 5ms 超时**才返回 None
  （grid 一次 + arc 一次，实测主循环帧耗时 17.4ms，其中渲染+发送仅 0.6ms）。
  改非阻塞后帧耗时降到 **5.2ms**。
- **sleep 动态补偿**：macOS 的 `time.sleep` 稳定多睡 3~5ms，不补偿时 30fps 只能跑到
  26.7fps。用最近若干次超时的滑动平均（EMA 0.85/0.15）从下一次请求时长里扣掉，
  实测回到 **30.0fps**。

### 3.6 选中列标记（v2.12）

WorkBuddy 侧边栏当前选中的那个会话，要在 grid 上一眼可辨：**该列状态区的中间两格（`y=1`、`y=2`）恒亮**。

- 亮度 `SELECT_BRIGHT = 15`（满亮），固定不变，不参与任何动画。
- 覆盖顺序：状态区 4 点先照常渲染（3.3 / 3.5），随后 `y=1`、`y=2` 被标记覆盖 → 选中列的这 2 格静止，`y=0`、`y=3` 仍走状态动画。
- 空列（新建任务输入区）不显示标记：`y=1`、`y=2` 保持 0（与 3.2 的新建区底标规则一致）。
- 数据来源：`Task.selected`（bool，默认 `False`），由 CDP 会话同步写入（11.5）；非会话任务（MCP `t*`）恒为 `False`。
- 交互即时性：grid 上按列切换会话时做**乐观更新**（本地立刻改写 `selected` 并重渲染），随后 CDP 同步以真实 DOM 状态纠正。
- 纯函数约束不变：`render` / `render_frame` 只读 `Task.selected`，不改对象。

## 4. serialosc 通信层（第 1 步新增）

### 4.1 协议要点（依据 monome 官方 serialosc/osc 规范）

- serialosc 服务监听 `localhost:12002`（UDP）。
- **设备发现**：应用向 `12002` 发送 `/serialosc/list <host> <port>`，serialosc 回发 `/serialosc/device <id> <type> <port>`（`ssi`，即 id、type 为 string，port 为 int）。每个连接的设备分配一个独立 UDP 端口。
- **写 LED（16 级亮度）**：`<prefix>/grid/led/level/map <x_off> <y_off> <l[64]>`，其中 `<l[64]>` 为 64 个 0–15 整数。128 网格（16×8）由两个 8×8 quad 组成：
  - 左半（x = 0–7）对应 `x_off=0, y_off=0`
  - 右半（x = 8–15）对应 `x_off=8, y_off=0`
  - 每 quad 的 64 值按行主序（row-major，y 从 0 到 7，x 从 0 到 7）排列。
- **按键事件**：设备 → 应用 `<prefix>/grid/key <x> <y> <s>`（`iii`，s=1 按下，0 释放）。
- **默认前缀**：`/monome`。

### 4.2 GridClient 抽象

为保持可测试性，serialosc 通信封装在 `GridClient` 接口后：

| 方法 | 说明 |
|---|---|
| `send_frame(levels: list[list[int]]) -> None` | 把 8×16 亮度矩阵写到设备 |
| `start()` / `stop()` | 启动/停止（发现设备、监听按键） |
| `on_key` 回调 | 收到按键事件时调用（第 2 步实现映射，本步仅记录） |

**帧编码规则**（`send_frame` 内部）：
- 输入必须是 8×16 的 0–15 整数矩阵，否则抛 `ValueError`。
- 拆成左右两个 8×8 quad，各转成 64 长度的一维行主序数组。
- 发两条 `/monome/grid/led/level/map` 消息：`(0, 0, left64)` 和 `(8, 0, right64)`。

### 4.3 测试策略（不依赖真机）

- `GridClient` 依赖注入一个 OSC 发送器抽象（`OscSender`），测试用 fake 记录消息。
- `encode_frame()` 是纯函数，直接单元测试 quad 拆分与行主序编码。
- 真实 UDP 收发仅在集成测试/手动验证阶段使用，不进单元测试。

## 5. 按键交互层（第 2 步新增）

### 5.1 按键事件

设备 → 应用 `<prefix>/grid/key <x> <y> <s>`（`iii`）。`x∈[0,15]`、`y∈[0,7]`、`s∈{0,1}`（1=按下，0=释放）。

**KeyEvent** 结构：

| 字段 | 类型 | 说明 |
|---|---|---|
| `x` | int | 列 0–15 |
| `y` | int | 行 0–7 |
| `state` | int | 1=按下，0=释放 |

解析规则：非法坐标（越界）或非法 state 必须抛 `ValueError`。

### 5.2 交互语义（竖条布局）

本步实现**列级交互**，用最简语义验证"按键 → 动作 → 反馈"闭环：

| 交互 | 触发 | 动作 |
|---|---|---|
| **审批/恢复** | 按下某一列的任意行（命令行除外） | 若该列任务处于 `BLOCKED`，则 `transition(THINKING)`（解除阻塞）；否则视为"选中"该列 |

> 说明：按键按下（`state==1`）才触发动作；释放（`state==0`）忽略。坐标 `y` 在本步不使用（行只用于定位列号 `x`）。

### 5.3 InteractionMapper 抽象（纯函数、可测）

| 方法 | 说明 |
|---|---|
| `handle_key(cols, event) -> Action | None` | 把按键事件映射为动作 |

**Action** 定义（dataclass）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `kind` | str | `"approve"` \| `"select"` |
| `col` | int | 目标列（= event.x，若该列有任务） |

规则：
- `event.state == 0`（释放）→ 返回 `None`（无动作）。
- `event.x >= len(cols)`（空列）→ 返回 `None`。
- 该列任务为 `BLOCKED` → 返回 `Action("approve", col)`，并**由调用方**执行 `transition(THINKING)`。
- 否则 → 返回 `Action("select", col)`（选中；由上层触发「切换会话」，见第 11 章）。

> 边界：`handle_key` 是纯查询函数，**不修改** Task 状态；状态变更由上层执行（便于测试与审计）。输入 `cols` 是 `to_cols(tasks)` 的 16 列视图（空列为 None）。

### 5.4 反馈

按键触发动作后，调用 `GridState.render` 重新渲染并 `send_frame`，使解除阻塞的列从最亮（BLOCKED=15）回落到 THINKING 亮度，形成视觉反馈。

### 5.5 复杂命令映射（竖条版）

在列级交互基础上，用**行分区**直接触发命令（无选中态、无修饰键，交互简单可靠）：

| 行 y | 命令 | 动作 |
|---|---|---|
| `7` | **取消 cancel** | 将任务迁移到终态 `ERROR`（视作取消） |
| `6` | **提升优先级 priority** | 任务 `priority += 1` |
| `5` | **暂停/恢复 pause/resume** | 切换任务 `paused` 布尔标记 |
| `0–4` | 列级默认 | 任务为 `BLOCKED` → `approve`（`transition(THINKING)`）；否则 → `select` |

规则：

- 命令行（y=5/6/7）仅在**该列有任务**时生效；空列按键忽略。
- `Action.kind` 扩展为 `"approve"` \| `"select"` \| `"cancel"` \| `"priority"` \| `"pause"`。
- `handle_key` 仍是纯查询函数，**不修改** Task 状态；状态变更由上层执行。
- 终态任务（`DONE`/`ERROR`）按下命令行：取消/优先级/暂停均**忽略**（返回 `None` 或 `select`）。
- `BLOCKED` 任务按下 y=5/6/7 时，命令行优先于 approve（approve 仅在 y≤4 触发）。

### 5.6 空列 = 新建任务输入区（v1.0）

空列不只是「新建」按钮，而是映射到 WorkBuddy 的**新建任务输入区**（与已有任务项一致的操作能力）：

| 行 y | 空列动作 | 说明 |
|---|---|---|
| `5` | **语音 voice** | 确保新建页签激活（未激活则点「新建任务」并聚焦输入框）→ 点语音按钮；录音中再按 = 确认转写 |
| `7` | **发送 send** | 确保新建页签激活（页签切换不清空草稿）→ 点「发送」创建新任务 |
| `4` | ~~朗读~~ | **禁用**（任务未创建，无回答可朗读）→ 返回 `None` 忽略按键 |
| `6` | ~~停止~~ | **禁用**（任务未创建，无 agent 可停止）→ 返回 `None` 忽略按键 |
| `0–3` | **新建 new** | 点「新建任务」打开输入框并**聚焦**（焦点不在输入框时 Ctrl+D 快捷键不生效） |

**新建页签激活检测**：「新建任务」是页签按钮（`conversation-list-tab-button`），激活时 class 含 `active` 且侧栏无选中会话。新建区与已有会话的输入框/语音/发送按钮 class 完全相同（`cr-input-container` / `cr-voice-trigger` / `cr-send-button`），无法用按钮选择器区分视图，必须用页签 `active` 态判断。

**daemon 动作路由**：`apply_key_action` 对空列 voice/send 返回 `(None, "voice_new")` / `(None, "send_new")`；`handle_voice_new` / `handle_send_new` 不切换会话（无 session_id），直接操作新建区。

**LED 底标**：空列只画语音（y=5，亮度 2）/发送（y=7，亮度 3）底标，亮度弱于任务列（5~8）；朗读/停止不亮（禁用）。无任务时整板 16 列均为新建区底标。

> 已知时序：语音按钮点击后 voice-pill 确认键约 1.2s 才出现（录音初始化），期间再按等于重启录音，与任务列语音键行为一致。

**Task 新增字段**：

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `priority` | int | `0` | 全局排序权重，越大排越前（越小列号） |
| `paused` | bool | `False` | 是否暂停；暂停时渲染用低频呼吸提示（复用 QUEUED 呼吸参数） |

**渲染影响**：

- 排序：`assign_cols` 先按 `priority` 降序、再按注册顺序（稳定）排列全部任务（跨 workspace）。
- 暂停：`paused=True` 的任务，其"当前格"亮度走 `QUEUED` 的呼吸参数（弱提示"暂停中"）。

> 优先级与暂停是"第 6 步"扩展，MCP 侧暂不新增工具（后续按需）；本步仅在按键层实现命令触发与状态变更。

**命令行视觉标记（竖条版）**：

命令行（y=5/6/7）在裸 grid 上无物理标识，用户难以定位。渲染时对**有任务的列**，在命令行施加**常亮低亮度标记**（作为"按钮"提示）：

| 行 | 标记亮度 | 含义 |
|---|---|---|
| `5` | `4` | 暂停/恢复 |
| `6` | `4` | 提升优先级 |
| `7` | `6` | 取消（稍亮，提示危险操作） |

规则：

- 命令行标记是"常亮底标"（不参与动画），仅在**该列有任务**时显示。
- 进度条格（y < progress）若与命令行重叠（progress ≥ 5），进度条亮度优先（BASE_BRIGHT 覆盖底标）。
- 当前格（y = progress）若落在命令行（progress ≥ 5），状态亮度覆盖底标。

## 6. MCP Server 集成（第 3 步新增）

### 6.1 目标

把 monome 控制键盘封装为 WorkBuddy 可调用的 MCP Server（stdio 模式），让 agent 在执行任务时：
- **主动登记/更新任务** → 驱动 LED 进度条。
- **查询当前任务状态** → 了解 grid 上呈现的内容。

按键审批仍走第 5 章的本地交互路径（人工按键 → 本地改状态），MCP 层负责"AI 侧的任务登记与进度上报"。

### 6.2 TaskRegistry（纯逻辑，可测）

MCP 工具函数共享一个 `TaskRegistry`，持有任务列表（带 workspace 维度）并负责渲染到 `GridState`：

| 方法 | 说明 |
|---|---|
| `register(label, workspace, progress=0, state=QUEUED) -> Task` | 新增任务；全局超 16 个抛 `ValueError` |
| `update_progress(id, progress, state=None) -> Task` | 更新进度；可同时改状态 |
| `get(id) -> Task` | 按 id 查任务；不存在抛 `KeyError` |
| `list_tasks() -> list[Task]` | 返回当前全部任务 |
| `snapshot() -> list[list[int]]` | 渲染并返回 8×16 亮度矩阵（竖条布局） |

约束：
- `id` 由 registry 自动生成（递增，如 `t0`、`t1`…），`label` 与 `workspace` 均非空字符串。
- `register` 后任务追加到列表**末尾**（渲染时按 priority 排序决定实际列）。
- 布局规则见 2.3：全局最多 16 个任务，一列一个。
- `update_progress` 的 progress 越界抛 `ValueError`（复用 Task 校验，范围 0–3）。
- 状态变更必须走 `Task.transition`（遵守第 2 章状态机）。

### 6.3 MCP 工具（暴露给 WorkBuddy）

| 工具名 | 参数 | 返回 |
|---|---|---|
| `register_task` | `label: str`, `workspace: str` | 新任务 id + 列号 |
| `update_task_progress` | `id: str`, `progress: int`, `state?: str` | 更新后任务快照 |
| `list_tasks` | 无 | 任务列表 JSON（含 workspace） |
| `approve_task` | `id: str` | 把 BLOCKED 任务 transition 到 THINKING |

说明：
- `state` 参数用字符串（`"queued"`/`"thinking"`/`"working"`/`"blocked"`/`"done"`/`"error"`），内部映射到 `TaskState`。
- `workspace` 是必填非空字符串，标识任务所属工作空间（项目目录/会话名）。
- 工具函数是**纯逻辑包装**（不直接碰硬件），渲染结果通过 `snapshot()` 返回；真机推送由上层运行循环负责。
- 工具返回结构化文本/JSON，便于 agent 读取。

### 6.4 技术选型

- 使用官方 `mcp` Python SDK（`mcp.server.fastmcp.FastMCP`，1.x 稳定版）。
- 传输：stdio。
- WorkBuddy 配置：`~/.workbuddy/mcp.json`，`mcpServers` 下新增条目，`command` + `args` 指向 venv python 与 server 入口。

### 6.5 MVP 边界

- 本步交付：TaskRegistry + 工具函数（纯逻辑，全测试覆盖）+ 可启动的 MCP Server。
- **不在本步**：MCP 工具调用后自动推送真机 LED（需常驻运行循环），留待第 7 章。

## 7. 运行循环（第 4 步新增）

### 7.1 目标与架构动机

MCP Server 是 **stdio 短生命周期进程**（WorkBuddy 按需拉起/销毁），无法维持常驻 serialosc 连接。因此引入一个**独立的常驻守护进程**（daemon），负责"读状态 → 渲染 → 推真机 LED → 监听按键回写"的持续循环。

```
MCP 工具(短生命周期) ──写──> 共享状态文件 state.json ──轮询读──> daemon(长生命周期) ──OSC──> monome grid
                                                                          ^
                                                                          └────── /monome/grid/key (按键审批回写)
```

### 7.2 状态同步机制：共享状态文件

- 文件路径：`~/.workbuddy/monomewb-state.json`（跨进程、跨 MCP 生命周期持久）。
- MCP 工具每次变更后**原子写入**全量状态（写临时文件 + `os.replace`）。
- **多工作空间合并**：每个 MCP server 进程只持有自己 workspace 的任务；写文件时采用**读-改-写**：先读现有文件，只替换自己 workspace 的任务，保留其他 workspace 的任务（避免两个工作空间互相覆盖）。
- daemon 以 `POLL_INTERVAL`（默认 0.1s）轮询读取；读到变更（内容 hash 不同）才重渲染并推送。

状态文件结构：

```json
{
  "version": 1,
  "tasks": [
    {"id": "t0", "label": "VO整理", "progress": 3, "state": "done", "workspace": "vo库"}
  ]
}
```

### 7.3 daemon 职责与循环

| 步骤 | 说明 |
|---|---|
| 1. 发现设备 | 复用 serialosc 握手（见第 4 章），绑定监听 socket 收按键 |
| 2. 读状态文件 | 轮询读取，hash 变化才处理 |
| 3. 渲染 + 推送 | `GridState.render` → `encode_frame` → `/monome/grid/led/level/map` |
| 4. 监听按键 | poll `/monome/grid/key`，BLOCKED 行按键 → 本地改状态并**回写状态文件** |

### 7.4 按键审批回写

- daemon 收到按键（`/monome/grid/key`）后，用 `InteractionMapper.handle_key` 得到动作。
- 动作 `approve`（该行 BLOCKED）→ 对该任务 `transition(THINKING)` → 原子回写状态文件 → 重渲染推送。
- 动作 `select` → 不回写状态；若任务为 hook 来源（绑定真实会话），触发「切换会话」（见第 11 章）。

### 7.5 关键约束

- **单写者原则**：daemon 是状态文件的唯一"按键回写"来源；MCP 工具是唯一"任务登记/进度"来源。二者通过原子写避免竞态。
- **无设备降级**：daemon 启动时若未发现设备，进入"仅轮询"模式（不崩溃），设备上线后下一轮自动重连。
- **幂等渲染**：状态无变化时不重复发送 OSC（节省带宽、避免 LED 闪烁）。

### 7.6 MVP 边界

- 本步交付：共享状态文件 + daemon run loop（推送 + 按键回写）+ 端到端真机闭环。
- **不在本步**：daemon 开机自启/系统服务化；动画（呼吸/闪烁）；多设备。

### 7.7 CDP 后台 worker 与熔断器（v1.1）

**问题**：所有 CDP 操作（会话同步、切会话/语音/发送/停止/新建）若直接在渲染主循环里同步调用，当 WorkBuddy 未开调试端口（或 CDP 缓慢）时，每次 `urlopen` 要等数秒超时——主循环被冻结，LED 动画（水波）肉眼可见地周期性卡顿，按键动作也卡住。

**契约**：

- **CDP worker 线程**：daemon 启动一个 `cdp-worker` 后台线程，所有 CDP 操作经 `submit_cdp(label, fn)` 入队串行执行（保证按键动作顺序，如先语音后发送）。渲染主循环只保留：状态轮询、渲染推送、按键读取、朗读（子进程异步，无 CDP）。
- **会话同步入队**：`refresh_sessions` 每 2s（v2.12 起，原 5s）提交一次；队列积压（≥2）时跳过本轮，不堆积。
- **cancel 即时反馈**：ERROR 状态由主循环立即回写并渲染（不等 worker 的 CDP 往返）；worker 完成停止后再回写一次。
- **熔断器**（`session_switch._connect`）：一次连接失败后进入 8s 冷却，期间所有 CDP 调用**立即**抛 `CdpError`（0ms，不发起网络请求）；冷却结束允许下一次真实尝试，成功则自动关闭熔断。CDP 长时间不可用时，每个周期最多只有一次真实超时，且发生在 worker 线程，渲染永不冻结。

### 7.8 输入事件防重放与防抖（v2.1）

- **问题**：daemon 重启后，serialosc 会把停机期间积压的按键/旋钮事件**陆续**重放给新注册端口（几十~几百毫秒内流式到达）。启动时的瞬时清空（poll 到 None 即止）有竞态：清空跑完重放才到 → 被当成新按下（实测：重启后爆发一串空列"巡航确认" → 自动新建任务；积压 y=5 → 自动开语音）。
- **启动宽限期**：连接后 1s（`MONOMEWB_INPUT_GRACE_SEC`）内到达的所有 grid/arc 事件一律丢弃（渲染正常开始，不阻塞启动）；宽限期结束打印丢弃计数。
- **arc 按下防抖**：enc/key press 最小间隔 400ms（`MONOMEWB_ARC_CONFIRM_DEBOUNCE_SEC`），免疫旋钮开关机械抖动/拧动扭矩误触。

### 7.9 幽灵按键过滤（v2.11）

- **病症**：用户完全没碰 grid，WorkBuddy 却自己「新建任务 + 打开语音识别」。这个组合精确对应**空列的 voice_new 动作**（`handle_voice_new` 先点「新建任务」页签再点语音按钮），即 daemon 收到了一条 y=5、落在空列的假按键。
- **成因**（两条，都指向"事件成串涌入"）：
  1. **serialosc 事件重放**：端口注册失效期间 grid 事件被排队，重新注册时按序灌给新端口（§7.8 已记录重启时的一次性重放）；
  2. **老硬件串口噪声**：m1000513（2008 年 monome 128）串口偶发噪声字节会被 firmware/serialosc 解析成成串 key 事件。
- **为什么以前只是"偶尔且集中在 y=5"**：daemon 每帧只取**一条**事件，一串十几个事件被摊到十几帧（30fps 下约 0.5s）逐条执行，看起来就像人快速连点；串尾恰好落在 y=5 时空列就触发「新建+语音」。
- **三层过滤（`KeyGate`，纯逻辑可测）**：
  1. **成串短路**：同帧批量取到 ≥3 条且相邻到达间隔 <25ms → 整串丢弃（人类不可能 25ms 内连按 3 次）；
  2. **注册后静默窗**：每次重发 `/sys/port` 后 300ms（`MONOMEWB_PORT_ASSERT_SILENCE_SEC`）内到达的事件一律丢弃——覆盖"注册触发重放"；
  3. **同键去抖**：同一 `(x, y, state)` 在 200ms 内重复出现 → 丢弃；
  4. 越界坐标（噪声可能给出 x>15）直接判非法丢弃。
- **批量取事件**：`MonomeConnection.poll_keys()` 一次把 socket 缓冲取空（上限 64 条）并记录每条到达时刻——这是成串检测的前提，单条 poll 会把噪声摊平。
- **取证**：被丢弃事件写入 `~/.workbuddy/logs/monomewb-keys.log`（时间/坐标/原因），daemon 日志同时打印丢弃计数，便于下次确认到底哪类异常在发生。

## 8. 非目标（当前范围外）

以下能力**明确不在当前迭代**，后续再做：

- 暂停/新建/优先级等复杂命令映射 —— 后续迭代
- 动画（呼吸、闪烁、进度爬行动画）
- daemon 开机自启 / 系统服务化 —— 后续迭代
- 多 grid 拼接 / arc 设备

## 8. 目录结构约定

```
WorkbuddyKeyboard/
  SPEC.md                 # 本文档
  pyproject.toml
  src/
    monomewb/
      __init__.py
      model.py            # TaskState / Task / InvalidTransitionError
      grid.py             # GridState / render
      serial.py           # GridClient / OscSender / encode_frame
      keys.py             # KeyEvent / Action / InteractionMapper
      registry.py         # TaskRegistry
      state.py            # 共享状态文件读写（原子写 + hash 变更检测）
      mcp_server.py       # FastMCP server + 工具函数
      daemon.py           # 常驻 run loop（读状态 → 推 LED → 按键回写）
      interactive.py      # MonomeConnection（发现 + 发帧 + 监听按键）
      session_switch.py   # CDP 会话切换/语音/发送/停止 + 熔断器
      session_sync.py     # CDP 会话列表同步
      tray.py             # 系统托盘（设备状态显示 + 启动/停止 Daemon）
      tts.py              # SAPI 离线中文朗读
  tests/
    test_model.py
    test_grid.py
    test_serial.py
    test_keys.py
    test_registry.py
    test_mcp_tools.py
    test_state.py
```

## 10. Hook 集成（第 7 步新增）

### 10.1 目标与动机

方案 A（agent 手动调用 MCP 工具汇报状态）依赖模型自觉，不可靠且易遗漏。方案 B（WorkBuddy hook 驱动）是**声明式配置**，不依赖模型，只要 WorkBuddy 会话生命周期事件触发，就自动把状态写入 monomewb 状态文件，由 daemon 推送到真机。

### 10.2 事件 → 状态映射

WorkBuddy 桌面版实测会触发以下事件（payload 见实测记录），映射如下：

| Hook 事件 | 触发时机 | 映射动作 |
|---|---|---|
| `SessionStart` | 会话开始（source=new/resume） | 登记会话任务，state=THINKING |
| `UserPromptSubmit` | 用户提交消息 | 更新任务 label（取 prompt 前 N 字）；state=THINKING |
| `PreToolUse` | 工具执行前 | 推进到 WORKING（有活动） |
| `PostToolUse` | 工具执行后 | 保持 WORKING |
| `Stop` | 主 agent 一轮响应结束 | 回到待命（THINKING），表示"等待下一步" |
| `Notification`（idle_prompt 类） | 空闲提醒 | 忽略（噪音） |

### 10.3 会话 → 任务 标识

- **任务 id** = `hook:<session_id>`（前缀 `hook:` 与 MCP 注册的任务 `t0/t1/...` 区分来源）。
- **workspace** = 会话所在项目目录名（取自 `cwd` 或 `transcript_path`，取目录最后一段，如 `WorkbuddyKeyboard`、`Monome_Grid`）。目录名 → workspace 显示名可配置（见 10.5）。
- **label** = 目录名（默认）或用户 prompt 前若干字（`UserPromptSubmit` 时更新）。

### 10.4 状态文件合并（来源隔离）

hook 同步器只负责**自己来源（id 以 `hook:` 开头）的任务**。读-改-写时：保留其他来源（MCP 注册的 `t*` 任务）与 daemon 按键回写，只替换 `hook:` 前缀的任务集合。避免与 MCP 工具、daemon 相互覆盖。

### 10.5 目录 → workspace 映射（可配置）

映射表存放于 `~/.workbuddy/monomewb-hooks.json`（独立文件，换电脑随 `~/.workbuddy/` 一起迁移）：

```json
{
  "workspace_map": {
    "WorkbuddyKeyboard": "vo库",
    "Monome_Grid": "武器库"
  },
  "label_max_chars": 8
}
```

未命中映射的目录，直接用目录名作为 workspace。

### 10.6 可移植性

所有 hook 相关资产都位于 `~/.workbuddy/`（settings.json 的 hooks 键、monomewb-hooks.json 映射表、skill、mcp.json）或项目目录（hook 脚本、monomewb 包）。换电脑搬走 `~/.workbuddy/` + 项目目录即可恢复，无需重新配置。

## 11. CDP 会话切换（第 8 步新增）

### 11.1 目标

monome 按键 `select` → 切换 WorkBuddy 主窗口焦点到该列对应的 agent 会话（等价于手动点击左侧会话列表项）。

### 11.2 原理与前提

- WorkBuddy 桌面版（Electron）以 `--remote-debugging-port=9222` 启动时，渲染进程暴露 Chrome DevTools Protocol（CDP）。
- 会话列表在渲染进程 DOM 中为 `.conversation-item` 元素，每个带 `data-conversation-id` 属性，值 = `session_id`（与 hook 的 `session_id` 一致）。
- 切换 = 定位 `data-conversation-id == session_id` 的元素，触发其 `.cb-agent-card` 的 `click()`。

> 前提：WorkBuddy 需以 CDP 模式启动（`start_workbuddy_cdp.bat`）。非 CDP 模式下 `select` 安全降级（日志提示失败，不崩溃）。

### 11.3 session_switch 模块

| 函数 | 说明 |
|---|---|
| `extract_session_id(task_id) -> str \| None` | 从 `hook:<session_id>` 提取 session_id；非 hook 返回 None |
| `switch_to(session_id) -> bool` | 连接 CDP 并点击对应会话项，成功返回 True；失败抛 `CdpError` |
| `list_conversations() -> list[dict]` | 枚举会话列表（`{id, title, selected}`） |
| `is_available() -> bool` | 探测 CDP 端口（`http://127.0.0.1:9222/json`）是否可达 |

- WebSocket 握手需 `suppress_origin`（去掉 Origin 头），否则 Chrome 返回 403。
- 依赖 `websocket-client`（可选依赖，缺失时模块仍可 import，IO 抛 `CdpError`）。

**本机回环探测绝不走代理（v2.14，重要）**：

- `/json` 探测与 target 枚举用 `http.client.HTTPConnection("127.0.0.1", 9222)` 直连，
  **不能用 `urllib`**——urllib 在 macOS 上会读系统代理（`scutil --proxy` 的
  `HTTPProxy`/`HTTPPort`，经由 `_scproxy`），也会读 `http_proxy` 环境变量，
  把发往 `127.0.0.1` 的请求交给代理。
- 踩过的坑：系统代理是 `127.0.0.1:3213` 且例外列表只有 `*.local`/`169.254/16`
  （**不含 127.0.0.1**）。终端里的进程有 `http_proxy=http://127.0.0.1:<workbuddy 代理>`，
  请求能通；而 launchd 启动的 daemon 没有任何 proxy 环境变量 → 落到系统代理 3213
  → 代理不处理回环地址直接关连接 → `Remote end closed connection without response`。
  症状极具误导性：**同一个脚本终端里 20/20 成功，daemon 里每次都失败**。
- 因此 target id 也要缓存（`_WS_URL_CACHE`，60s）：绝大多数调用不再触碰 HTTP 探测，
  只在连接失败时刷新（WorkBuddy 重启后 target id 会变）。
- 连接失败会清缓存重试一次（`_connect` 内两次尝试），偶发抖动可自愈；
  `/json` 请求失败也带一次重试。

### 11.4 与 daemon 的集成

- `InteractionMapper.handle_key` 返回 `Action("select", col)`（BLOCKED 之外的任务）。
- daemon 收到 `select`：调用 `handle_select(task)` → `extract_session_id` → 若 hook 来源则 `switch_to`。
- `select` **不回写状态文件**（不改变任务状态），仅触发会话切换。
- 终态任务（`DONE`/`ERROR`）按任意格子 → `select`（切回该会话查看结果）。

### 11.5 全部会话显示（CDP 会话同步）

monome 默认只显示「hook 触发的活跃会话」，但用户希望显示**全部会话**。daemon 定期通过 CDP 读会话列表并合并进状态文件：

| 函数 | 说明 |
|---|---|
| `merge_sessions(existing, sessions) -> (list[Task], bool)` | 纯函数：把会话列表合并进任务列表，返回 (新列表, 是否变化) |
| `sync_from_cdp(existing) -> (list[Task], bool)` | IO 封装：CDP 读会话 → merge_sessions；CDP 不可用返回 (existing, False) |

合并规则：

- 会话任务 id = `hook:<session_id>`（与 hook_sync 一致，避免重复登记）。
- 已存在的会话任务：**保留** state/progress/priority/paused（不覆盖 hook 已推进的状态），仅当 label 为空时用 title 填充。
- 新增会话：占位为 `THINKING`/progress=0（等待 hook 事件更新真实状态）。
- 非 hook 任务（MCP `t*`）原样保留。
- **空会话列表**（CDP 暂时不可用）：保留现有会话任务，不误删。
- **CDP 状态纠偏**（v1.4/v1.5）：侧边栏是 WorkBuddy 自渲染的真实状态，可信度高于 hook 事件流（并发短进程，Stop/PostToolUse 会乱序，曾致「用户结束后任务永卡 WORKING」）。`list_conversations` 读 `running`（卡片有 `.wb-icon--spin` 旋转菊花）、`tag`（`.cb-agent-card__status-tag` 文字）与 `unread`（卡片头部 `[class*=_unreadDot_]` 未读小绿点）：  - **unread=True（未读小绿点）→ `DONE`（呼吸灯）**：WorkBuddy 自维护的「完成未读」标记（前端反编译确认：会话卡片在 hasUnread 时渲染 `<span class="_unreadDot_...">`），是「任务正常跑完」最可靠的信号（v1.5；此前依赖「已完成」文字标签，实测该标签从不出现，呼吸灯从未触发）；
  - 任务 `DONE` 且 unread=False 且未运行 → 用户已查看，回 `QUEUED`（水波）；
  - tag 含「待确认」→ `BLOCKED`（慢闪）；
  - `running=False` 但状态是 `WORKING`/`THINKING` → 卡死，纠为 `QUEUED`（水波）；
  - `running=True` → 不动（等 hook 推进，避免抖动）；`ERROR` 不被纠偏。
- **收起文件夹过滤**（v1.6）：空间文件夹收起时，会话项 DOM 节点仍保留（外层 `.collapsible-section-motion` 容器加 `_collapsed_` class 做高度动画）。`list_conversations` 用 `closest('[class*=_collapsed_]')` 排除收起文件夹内的会话——收起的会话从 grid 消失（merge 时自然落选），展开后下一周期回归。

daemon 集成：

- 每 `MONOMEWB_SESSION_SYNC_INTERVAL`（默认 2s，v2.12 起；此前 5s）执行一次同步。
  该周期同时决定「选中列标记」（3.6）跟随侧边栏切换的速度。
- 选中态来源：会话卡片上 `data-selected="true"`（与 WorkBuddy 侧边栏高亮、主区 `.workbuddy-topbar-title` 一致）。
  grid 上按列切会话时先做本地乐观更新（`mark_selected`），随后由本同步以真实 DOM 纠偏。
- 合并前**重读状态文件**（拿到 hook/MCP 最新写入），避免覆盖并发更新。
- 写回走 `StateFile` 原子写；与 hook/MCP 的写竞争最坏丢一次增量，下次同步补回。

## 12. 朗读回答（第 9 步新增）

### 12.1 目标

monome 某列的「朗读」键，朗读该任务对应会话的**最新完整回答文本**，用 Windows 本地 SAPI 语音（Microsoft Huihui Desktop），零网络、零 Edge、即时发声。

### 12.2 文本提取（transcript）

WorkBuddy 每个会话的 transcript 是 `~/.workbuddy/projects/<project-dir>/<session_id>.jsonl`，文件名即 `session_id`（与任务 id 的 `hook:` 后缀一致）。

- 每条 `message` 行有 `role`（user/assistant）和 `content`（数组，文本块 `type` 为 `output_text` 或 `text`）。
- **提取规则（v2.20）**：找到最后一条 `user` 消息，取它之后**所有** `assistant` 文本，
  过滤掉「过渡引子」后拼接。引子判定见 `_is_lead_in()`：长度 <150 且（以 `：`/`:`/`…`
  结尾，或以「让我/我来/我先/接下来/现在/先看/先检查/好的，」开头）。
  - 为什么不再「只取最后一条」：WorkBuddy 一次回答常由多条 assistant 消息组成
    （实测一轮 12 段：11 段 24–78 字的引子 + 1 段 1595 字正文），
    旧规则在回答被拆成多条正文时**只读到结尾那段**。
  - 过滤引子而不是全量拼接：避免把「让我先看看…」这类碎碎念念出来。
  - 若全被过滤（回答还没生成完），退回最后一条，保证不为空。
- 无 `user` 消息时，退化为最后一条 `assistant` 消息的全部文本。
- **朗读前清理 markdown**（`clean_for_speech`）：去掉加粗/斜体/代码块/行内代码/标题/列表/链接/表格等语法，压缩空白，避免 SAPI 念出 `**`、`` ` ``、`#` 等符号。
- **尖括号必须先删掉（v2.20）**：macOS 的 `say` 把 `<...>` 当语音标记整段吞掉——
  实测「目录约定 ~/services/<服务名>/ …」朗读时长从 3.60s 降到 1.42s（丢 60%）。
  `clean_for_speech` 用 `re.sub(r"[<>]", "", text)` 只删括号、保留内容（`<服务名>` → `服务名`）。
  同时先做 `html.unescape`（transcript 里偶有 `&lt;服务名&gt;` 的存储形式）
  并把 `&nbsp;` 换回普通空格。

| 函数 | 说明 |
|---|---|
| `extract_latest_answer(lines) -> str` | 纯函数：从 jsonl 行提取最新一条回答文本 |
| `clean_for_speech(text) -> str` | 纯函数：清理 markdown 语法，适合语音朗读 |
| `get_latest_answer(session_id) -> str` | IO 封装：按 session_id 定位文件并提取 |
| `_find_transcript(session_id) -> str \| None` | 在 projects 目录浅层查找 `<session_id>.jsonl` |

### 12.3 朗读键映射

命令行新增一行：`y=4` 朗读（`ROW_SPEAK`），底标亮度 5。

| 行 y | 命令 | 动作 |
|---|---|---|
| `4` | **朗读 speak** | toggle：朗读该列会话的最新回答 / 停止当前朗读 |
| `5` | 暂停/恢复 | 切换 paused |
| `6` | 提优先级 | priority += 1 |
| `7` | 取消 | transition(ERROR) |

- 朗读键对**所有任务**有效，含终态（`DONE`/`ERROR`，仍可朗读其最终回答）。
- 朗读键是 **toggle**：无朗读时开始朗读，已在朗读时停止当前朗读。
- `Action.kind` 扩展 `"speak"`；`handle_key` 仍是纯查询，不改状态。

### 12.4 朗读实现（SAPI / say，跨平台）

| 函数 | 说明 |
|---|---|
| `speak(text, rate=10) -> bool` | 启动朗读（异步，立即返回）；成功启动返回 True |
| `stop() -> bool` | 停止当前朗读（kill 朗读子进程），返回是否有朗读被停止 |
| `is_speaking() -> bool` | 是否有朗读正在进行 |
| `get_latest_answer(session_id) -> str` | 从 transcript 提取最新回答文本 |

**后端按平台分发**（v2.7，`_TTS_AVAILABLE` 标记任一后端可用）：

| 平台 | 后端 | 语音 | 语速 |
|---|---|---|---|
| Windows | SAPI 子进程（win32com） | `Microsoft Huihui Desktop` | `rate=10`（SAPI -10..10 上限） |
| macOS | 系统自带 `say` 命令子进程 | `Meijia`（美嘉；不可用时依次回退 `Tingting`、系统默认语音；可用 `MONOMEWB_SAY_VOICE` 覆盖） | `-r 600`（= 默认 260 的约 2.3 倍，听感折中值；`say` 实际饱和上限是 900，900 实听偏赶。可用 `MONOMEWB_SAY_RATE` 覆盖） |

- **macOS 语音必须运行时探测（v2.8）**：`say -v '?'` 的列表里**不包含**按需下载的中文语音（美嘉/婷婷都不会列出），而 `say -v <不存在的名字>` **不报错**（exit 0），只会生成一个约 512 字节的空音频。因此仅在代码里写死语音名不够：必须试合成一次、按产物大小判断（正常单字音频 > 4KB）。探测结果进程内缓存，仅首次朗读付一次开销。

- **朗读走独立子进程**：每次 `speak` 启动一个子进程，停止 = kill 该子进程。这样「停止朗读」100% 可靠，且避免 SAPI 跨线程 COM marshaling 问题（`Speak('', purge)` / `Pause()` 在异步模式下不可靠）。
- Windows 子进程内 `pythoncom.CoInitialize()` 后 `Dispatch("SAPI.SpVoice")`（避免「尚未调用 CoInitialize」）。
- macOS 直接拉起 `/usr/bin/say`（文本走 stdin，避免命令行长度与转义问题）；`say` 是系统内置离线合成，零依赖、零网络，与 SAPI 定位一致。
- 后端依赖缺失时 `speak` 返回 False（安全降级，daemon 不崩溃）。

### 12.5 daemon 集成

- `apply_key_action` 识别 `speak` 动作 → 返回 `(task, "speak")`，不改任务状态。
- `handle_speak(task)`（toggle）：`extract_session_id` 取 session_id → 若 `is_speaking()` 则 `stop()`（"已停止朗读"）；否则 `get_latest_answer` 取文本 → `speak`（"开始朗读 N 字"）。
- 非 hook 任务（MCP `t*`）无 session_id → 返回（"非会话任务"）。
- `speak` 是异步的（子进程），主循环直接调用，无需后台线程。

## 14. monome arc 集成（v1.7 新增）

### 14.1 定位

- grid = 离散状态总览 + 点按；arc = 循环浏览 + 连续调节 + 环形进度，两者互补。
- arc 是**可选设备**：daemon 启动时尝试连接，未插入则静默跳过，不影响 grid 主链路。

### 14.2 硬件与协议

- 4 个无极旋钮（带按下），每旋钮 64 颗 LED（亮度 0-15）。
- 设备枚举：`/serialosc/list` 每设备一条回复；grid（"monome 128"）与 arc（"monome arc"）同时插着时**必须按 dev_type 区分**（`MonomeConnection.connect` 排除 "arc"，`ArcConnection.connect` 只挑 "arc"）。
- 环渲染：`/ring/map <n> <l0..l63>`；整环 `/ring/all <n> <l>`。
- 事件：`<prefix>/enc/delta <n> <delta>`（转动增量，正=顺时针）、`<prefix>/enc/key <n> <state>`（1=按下）。

### 14.3 会话巡航环（ring 0，本步交付）

- grid 的 16 列映射为环上 16 段（每段 4 颗 LED）；**段的 4 颗 LED 逐点镜像
  grid 该列状态区的 4 格**（v2.5）：段 seg 第 k 颗 LED =
  `grid.status_brightness(state, row=k, col=seg, t)`——水波/随机亮灭/跑马灯/
  慢闪/呼吸与 grid 完全同步同相，两块硬件是同一套语言；空列 = 灭 0。
  （v2.4 曾短暂改为静态三档常亮，同日被取代：用户要的"不烦"是与 grid
  一致的可预期变化，而非静止。）
- **与 grid 严格同源（v2.13）**：状态取 `grid.effective_state(task)` 而非
  `task.state`——否则暂停任务（grid 显示 QUEUED 弱静态）和空闲宽限期
  （grid 仍按 THINKING）会和 grid 不一致。
- **选中列标记（v2.13）**：选中段的**中间 2 颗**（k=1/k=2）= 15 恒亮，
  与 grid 3.6 的 y=1/y=2 完全一致，两块硬件指出同一列。
- **亮游标** = 焦点段**两端 2 颗**（k=0/k=3）15 满亮常亮；v2.13 起从中间 2 颗
  移到两端，因为中间 2 颗已被选中列标记占用（语义冲突）。
  焦点段同时被选中 → 该段 4 颗全亮 15。焦点与任务状态仍同时可见
  （中间 2 颗在非选中段保留段动画）。
  转动旋钮 0 移动焦点（增量累积制，满 16 delta 步进一格，环绕）；
  按下旋钮 0 = 切入焦点列会话（等价 grid 按列 select）；
  焦点列是空列 = 新建任务（等价 grid 空列 y0~3）。
- grid 按列 select 时巡航焦点跟随（`CruiseController.sync_focus`）。
- 巡航数据来源 = daemon 已有的 `store.tasks`（无需额外 CDP）；按下才走 CDP（后台 worker）。
- **环亮度曲线（v2.16）**：monome 硬件只有 16 级亮度，且**低段（1~4）在 LED 上的
  感知差异非常小**——而 monomewb 的水波恰好落在这个区间，用户实测「16 级差异没拉开，
  arc 上看不出起伏」。`arc.ring_level()` 做一次固定表重映射（`_RING_CURVE`）：
  低段斜率放大到 1.5 倍、高段压缩到 8..15，
  - `QUEUED`/`ERROR` 水波 1~4 → **2~6**（起伏明显）
  - `WORKING` 跑马灯 6~12 → 9~13（仍有 5 级对比）
  - `DONE` 呼吸 4~15 → 6~15（呼吸完整）
  - `BLOCKED` 闪烁 0/15 → 0/15（不变）
  端点与单调性保持不变（`ring_level(0)=0`、`ring_level(15)=15`、单调不减）。
  这层**只作用于 arc 环**，grid 仍是原始亮度（方灯感知本就好，且低段抬亮会削弱状态区分）。
  `MONOMEWB_RING_CURVE=linear` 可关闭，回到与 grid 逐格相同的线性值。
- **水波单独铺开（v2.17）**：对照实验（grid 与 arc 同时显示 0..15 梯度）确认
  **grid 的 16 级过渡正常，arc 不正常**，且用户反馈「刷固件前水波可见、刷后不可见」——
  定位为 **geekdynake v1.1.0 固件重写 RGB LED 驱动导致亮度表变化**：低段（0~2）
  **不单调**（最暗的反而比次暗的亮）、高段（9~15）饱和。
  `arc_test_levels()` 是固件内部函数，电脑侧无法修改；只能在发送端绕开。
  `arc_level(state, raw)` 作为**唯一换算入口**：水波走 `_wave_level()`
  把输入 1..4 **线性铺到 3..9**（避开固件的乱区与饱和区，对比度从 3 级提升到 6 级），
  其余状态走 `ring_level()` 的整表映射。渲染循环里不再散落 if/else。

### 14.4 回答滚轮（ring 1，v1.8）

- 转动旋钮 1 滚动**当前显示**的对话视图（容器 `.cr-message-list`，实测唯一大滚动区）；
  顺时针 = 向下。增量累积制（满 8 delta = 1 tick），1 tick ≈ 半个视口（`viewport_px`，
  由轮询校正）。
- 按下旋钮 1 = 跳到对话底部（`scrollTop = scrollHeight`）。
- 环渲染：亮窗 = 视口位置与比例（宽度 ∝ ch/sh，位置 ∝ st/(sh-ch)），亮度带 2s 呼吸；
  转动时本地乐观更新 fraction，2s 轮询（`read_view_state`）校正真实值。
- 滚动/跳底都走 cdp-worker；队列积压时滚动 tick 合并丢弃（宁可少滚不可堵）。

### 14.5 审批选择器（ring 2，v1.8）

- 屏幕上出现审批卡片时点亮点：选项是 `.conversation-high-credit-approval__option`
  （含浮层变体 `.high-credit-approval-floating__option`），文案取自 `__option-text`
  （如 允许 / 本次会话始终允许 / 拒绝，i18n key `tool.approval.*`）。
- 转动在选项间移动游标（环绕）；按下 = CDP 点击被选选项。确认后乐观清空，
  2s 轮询按真实 DOM 再填；CDP 熔断时不清空（避免误灭）。
- 环渲染：N 个选项均分 64 LED，选中段 9↔15 呼吸高亮，未选段常亮 3；无审批整环灭。
- 作用域 = **当前屏幕**的审批卡片（卡片只渲染在打开的会话里），不跨会话。

### 14.6 子 agent 监视环（ring 3，v1.8）

- 数据源 = 巡航**焦点会话**的 transcript（`~/.workbuddy/projects/<dir>/<sid>.jsonl`，
  与 tts 同文件，本地读取不走 CDP）。
- 解析（`subagents.parse_subagents`，纯函数）：Agent/Task 工具调用按 `callId` 配对。
  **真实格式**（v2.6 实测）：`function_call` / `function_call_result`（带
  `status:"completed"`），字段是驼峰 `callId`；兼容旧 Responses 风格
  （call_id / function_call_output）与 Anthropic 风格 tool_use/tool_result。
  工具名**精确匹配** {agent, task}——子串匹配会把 TaskCreate/TaskUpdate 等
  任务清单工具误判成子 agent（v2.6 修复：实测一个会话误判 57 个）。
- **只显示正在运行（running）的子 agent**（v2.6）：已结束的 done/error 不占段，
  没有运行中的子 agent = 整环灭。环渲染：running=追光（6-12），最多 8 段。
- 调试入口：`python -m monomewb.subagents <session_id>` 打印解析结果（真机验证用）。

### 14.6.1 横向滚动窗口（ring 3 转动，v2.2）

- 任务列表可超过 16 个，grid/巡航环一次只显示 16 列；`WindowController.offset`
  = 窗口左边缘在任务列表中的下标。
- **转动 ring 3**：满 step（默认 16，与巡航同灵敏度，`MONOMEWB_ARC_WINDOW_STEP`
  可调）窗口平移 1 列——顺时针右移、逆时针左移，两端钳制不环绕；
  任务总数变化时 offset 自动收敛（`set_total`）。
- **按下 ring 3**：窗口跳回第一页（offset=0）。
- **一致性约束**：grid 渲染、grid 按键映射、巡航环渲染、巡航确认、ring 3
  子 agent 数据源统一走 `windowed(tasks, offset)` 视图——窗口移动后移出
  范围的列立即熄灭，亮灯集合始终 = 当前窗口。
- 窗口是 daemon 本地视图状态，不回写状态文件，重启后回到第一页。

### 14.7 视图状态轮询（v1.8）

- daemon 每 2s（`MONOMEWB_VIEW_SYNC_INTERVAL`）在 cdp-worker 里执行
  `refresh_view_state`：一次 CDP `read_view_state`（滚动位置 + 审批选项）
  + 焦点会话 transcript 子 agent 解析。主循环保持零同步 IO（7.5 约束不变）。
- arc 未连接时该轮询整体跳过。

### 14.8 LED 颜色说明（硬件限制）

- arc（含 G 版）灯珠是**单色白光 LED**，serialosc/libmonome 协议只有亮度
  0-15（`/ring/map`），**没有颜色通道**，软件无法改成暖黄色。
- 老款 grid 的暖黄色来自灯珠硬件批次差异（2015 版暖白、2018 后换料偏冷白），
  同样是硬件决定。想要暖黄只能物理方案（如在环上贴暖色滤光片/CTO 膜）。

### 14.9 旋钮事件排空与合并（v2.3）

- **问题**：主循环每帧只取 1 条旋钮事件（30 FPS = 每秒消化 30 条），而快拧时
  编码器一秒报几十~上百条 → 事件在 socket 缓冲区积压，后续所有环操作排队
  延迟（"拧完好几秒还在动"、整个 arc 卡顿）。该缺陷自 v1.7 存在，被
  ring 3 窗口滚动（任务 ≤16 时无视觉反馈，诱导反复猛拧）引爆。
- **修复**：每帧**排空**缓冲区全部事件；同一环的多条 delta 求和后一次
  `apply_delta`（语义不变：控制器内部本来就按累积量循环步进）；press 事件
  一帧最多认一次（与 400ms 防抖叠加）。

### 14.10 热插拔与端口保活（v2.13）

- **热插拔**：daemon 启动时连不上 arc 不再"永久跳过"。主循环每
  `MONOMEWB_ARC_RETRY_INTERVAL`（默认 5s）重试一次发现与连接，成功后自动
  接管四个环并打印 `arc 已连接`。发现用短超时（0.35s，回环 UDP 通常 <10ms），
  避免拖慢渲染；重复失败只在首次打印一行日志。
- **端口保活**：与 grid 同源问题——`/sys/port` 注册会被设备重枚举 / serialoscd
  重启 / 其他客户端覆盖，失效后**环照常能画（发送不需要注册）但旋钮事件被丢弃**。
  每 `MONOMEWB_PORT_ASSERT_INTERVAL`（10s）随 grid 一起重发 `/sys/port` + `/sys/prefix`。
- **重连清场**：新连接建立后先 `ring/all 0` 清环并排空积压的 enc 事件，
  避免上一段会话的残留亮度与历史转动累积。

## 9. 变更记录

| 版本 | 日期 | 说明 |
|---|---|---|
| 0.1 | 2026-10-01 | 初版：领域模型 + 渲染规则，界定 MVP 范围 |
| 0.2 | 2026-10-01 | 新增第 4 章 serialosc 通信层契约（设备发现、LED 帧编码、GridClient 抽象） |
| 0.3 | 2026-10-01 | 新增第 5 章按键交互层契约（KeyEvent、InteractionMapper、审批/选中语义） |
| 0.4 | 2026-10-01 | 新增第 6 章 MCP Server 集成契约（TaskRegistry、工具定义、技术选型） |
| 0.5 | 2026-10-01 | 新增第 7 章运行循环契约（共享状态文件 + daemon + 按键审批回写） |
| 0.6 | 2026-10-01 | 新增工作空间维度（2.3 分区规则、Task.workspace 字段、register_task 加 workspace 参数、多工作空间读改写合并） |
| 0.7 | 2026-10-01 | 新增 3.5 动画契约（呼吸/闪烁，时间驱动 + render_frame）；新增 5.5 复杂命令映射（pause/resume/cancel/priority） |
| 0.8 | 2026-10-01 | 新增第 10 章 Hook 集成：WorkBuddy 会话生命周期事件 → monomewb 状态自动同步（不依赖模型），含事件映射、来源隔离、目录→workspace 可配置映射、可移植性 |
| 0.9 | 2026-10-01 | **布局行列转换（竖条布局）**：每任务从占一整行（16 格）改为占一整列（8 格高），16 列 = 16 个任务槽位；`progress` 上限 16→8（纵向）；命令键从列分区（x=13/14/15）改为行分区（y=5/6/7）；`assign_rows`→`assign_cols`；废弃 workspace 物理分区（改为全局 priority 排序）；registry 上限从「2 ws × 4」改为全局 16 |
| 0.10 | 2026-10-01 | 新增第 11 章 CDP 会话切换：monome 按键 select → 通过 Chrome DevTools Protocol 切换 WorkBuddy 主窗口焦点到对应会话（`.conversation-item[data-conversation-id=session_id]` 的 click）；新增 `session_switch.py`；`select` 动作从「无状态」变为「切换会话」（仅 hook 来源任务） |
| 0.11 | 2026-10-01 | 新增 11.5 全部会话显示：daemon 定期（默认 5s）通过 CDP 读会话列表并合并进状态文件，让 monome 显示「所有会话」而非仅「hook 触发的活跃会话」；新增 `session_sync.py`；合并保留现有会话状态、非 hook 任务，空会话列表不误删 |
| 0.12 | 2026-10-01 | 新增第 12 章朗读回答：monome `y=4` 朗读键 → 从 transcript（`~/.workbuddy/projects/<dir>/<session_id>.jsonl`）提取最新回答 → 用 SAPI `Microsoft Huihui Desktop` 朗读（零网络/零 Edge）；新增 `tts.py`；`Action.kind` 扩展 `speak`；daemon 后台线程朗读避免阻塞渲染 |
| 0.13 | 2026-10-02 | 朗读键改为 **toggle**：已在朗读时再按即停止。朗读改为**独立子进程**（speak 异步 + kill 停止），避免 SAPI 跨线程 COM 问题；`tts.py` 新增 `stop()`/`is_speaking()`；修复后台线程 `CoInitialize` 缺失；语速 `rate=10`；daemon 加 `_install_file_logging`（自己写日志，不依赖外部重定向） |
| 0.14 | 2026-10-02 | 修复朗读乱码：提取规则从「拼接所有 assistant」改为「只取最后一条 assistant」；新增 `clean_for_speech` 朗读前清理 markdown 语法（加粗/代码/标题/列表/链接等），避免 SAPI 念出符号和中间碎碎念 |
| 0.15 | 2026-10-02 | **状态灯布局**：`y=0` 固定为状态灯（重新设计 6 状态亮度+动画，清晰区分思考/回答/等待/完成/异常），`y=1~3` 进度条，`progress` 上限 8→3；修复 error 卡死 bug（终态任务在 SessionStart/UserPromptSubmit 时复活为 THINKING） |
| 0.16 | 2026-10-02 | **4 点状态区 + 移除 approve**：`y=0~3` 改为 4 点协同动画状态区（`status_brightness(state, row, t)`，呼吸态 4 点相位偏移波浪，替代单点状态灯+废进度条）；移除 approve（BLOCKED 任务按列主体=select，不再本地解除阻塞） |
| 0.17 | 2026-10-02 | **修复状态不更新 + 精简按钮 + perlin noise 动画 + 空列创建**：①修复 hook 配置缺 PreToolUse/PostToolUse（任务到不了 WORKING 的根因）；②列顺序改为按会话顺序（移除 priority 排序）；③移除 pause/priority 按钮（只留朗读/取消/select）；④空列按键 → 新建会话；⑤状态动画重设计（QUEUED=value noise 水波、THINKING=随机亮灭、WORKING=正弦跑马灯） |
| 1.0 | 2026-10-03 | **空列 = 新建任务输入区**（5.6）：空列 y=5 语音 / y=7 发送直接作用于新建区（先确保新建页签 `active` 并聚焦输入框），y=4 朗读 / y=6 停止禁用（返回 `None`）；`build_new_js` 点击后显式 focus 输入框（修复 Ctrl+D 不生效）；空列 LED 只画语音/发送低亮度底标；daemon 新增 `voice_new`/`send_new` 路由（`handle_voice_new`/`handle_send_new`） |
| 1.1 | 2026-10-03 | **修复 CDP 不可用导致的水波卡顿/按键卡死**（7.7）：所有 CDP 操作移入 daemon `cdp-worker` 后台线程（渲染主循环零阻塞，动画不再卡顿）；`session_switch._connect` 加 8s 熔断器（连接失败后冷却期内立即失败，不再每次等数秒超时）；cancel 保持主循环即时 ERROR 反馈 |
| 1.2 | 2026-10-07 | **ERROR 动画从 3Hz 快闪改为静态微光(2)**：ERROR 实际来源只有用户主动按停止（cancel），主动行为不需要急促告警；列仍在（可切会话/朗读），视觉退场；`_STATUS_BRIGHT[ERROR]` 8→2 |
| 1.3 | 2026-10-07 | **ERROR 渲染直接回到空闲水波**（取代 v1.2 的静态微光）：停止 = 回到待命，`_ANIMATION[ERROR]` 改为与 QUEUED 相同的 `("noise",1,4,1.1)`，`_STATUS_BRIGHT[ERROR]` 2→3；列仍在（可切会话/朗读/重新提问复活），无告警动画 |
| 1.4 | 2026-10-12 | **DONE 呼吸灯 + CDP 状态纠偏**（3.5/11.5）：①DONE 从静态全亮改为 4 点同步正弦呼吸（4↔15，2.4s 周期，顺畅无顿挫）；②`list_conversations` 增读 `running`（`.wb-icon--spin` 旋转菊花）与 `tag`（`.cb-agent-card__status-tag`），session sync 纠偏：tag「已完成」→DONE、「待确认」→BLOCKED、running=False 但卡 WORKING/THINKING → QUEUED——根治「用户结束任务后 hook 乱序致永卡跑马灯」 |
| 1.5 | 2026-10-12 | **DONE 检测换用未读小绿点**（11.5）：反编译 WorkBuddy 前端确认「已完成」文字标签实际从不渲染（呼吸灯从未触发的根因），真正的完成标记是卡片头部的 `_unreadDot_` 未读绿点；纠偏改为 unread→DONE、绿点消失→QUEUED，与 WorkBuddy 自身的已读/未读语义严格一致 |
| 1.6 | 2026-10-12 | **收起文件夹的会话从 grid 消失**（11.5）：反编译确认收起时会话项 DOM 保留、仅外层容器加 `_collapsed_` class；`list_conversations` 过滤收起文件夹内的会话，收起的列随 5s 同步消失、展开回归 |
| 1.7 | 2026-10-12 | **monome arc 集成：会话巡航环**（第 14 章）：ring 0 映射 16 列状态（段动画复刻列状态语义），转动旋钮移动亮游标、按下切入会话（空列=新建）；设备枚举按 dev_type 区分 grid/arc（防错连）；arc 为可选设备，未插入静默跳过；真机冒烟通过（M0152775 monome arc G） |
| 1.8 | 2026-10-12 | **arc ring 1/2/3 全量交付**（14.4-14.8）：①ring 1 回答滚轮——转动滚 `.cr-message-list`（1 tick≈半视口）、按下跳底，亮窗=视口位置/比例（乐观更新+2s 轮询校正，滚动真机实测通过）；②ring 2 审批选择器——`.conversation-high-credit-approval__option` 选项均分圆环、转动移游标、按下 CDP 点击（i18n 文案确认：允许/本次会话始终允许/拒绝）；③ring 3 子 agent 监视——焦点会话 transcript 的 Agent/Task function_call 配对（`subagents.py`，最近 8 个分段：追光/呼吸/慢闪）；④14.7 视图状态轮询（2s，cdp-worker，主循环零 IO）；⑤14.8 确认 arc 灯珠单色白光、协议无颜色通道，暖黄不可软件实现 |
| 1.9 | 2026-10-12 | **arc 转动灵敏度下调**：巡航/滚动/审批步进阈值 `_STEP` 8→16（用户反馈拧起来过于敏感）；`_STEP` 改为构造参数，巡航/滚动可用 `MONOMEWB_ARC_CRUISE_STEP` / `MONOMEWB_ARC_SCROLL_STEP` 环境变量微调 |
| 2.0 | 2026-10-13 | **巡航焦点游标改为中间 2 颗常亮**（14.3）：原 4 颗全亮会盖住焦点列的状态动画（聚焦到 WORKING 列反而看不见跑马灯）；改为焦点段中间 2 颗 15 常亮作选中标记、两侧 2 颗继续跑状态动画，焦点与任务状态同时可见 |
| 2.1 | 2026-10-13 | **修复重启后"自动新建任务+自动开语音"**（7.8）：根因是 serialosc 在 daemon 重启后把停机期间积压的按键/旋钮事件**流式重放**给新注册端口，而启动瞬时清空有竞态（清空跑完重放才到）。修复：①启动 1s 宽限期（`MONOMEWB_INPUT_GRACE_SEC`）内丢弃全部 grid/arc 输入事件；②arc 按下确认 400ms 防抖（`MONOMEWB_ARC_CONFIRM_DEBOUNCE_SEC`），免疫旋钮开关机械抖动 |
| 2.2 | 2026-10-13 | **ring 3 横向滚动窗口**（14.6.1）：任务超过 16 个时，转动 ring 3 平移 grid/巡航环的 16 列显示窗口（满 step 移 1 列、两端钳制不环绕、任务变少自动收敛），按下回第一页；grid 渲染、按键映射、巡航环、巡航确认、ring 3 子 agent 数据源统一走 `windowed(tasks, offset)` 视图，移出窗口的列立即熄灭；`MONOMEWB_ARC_WINDOW_STEP` 可调灵敏度 |
| 2.3 | 2026-10-13 | **修复 arc 旋钮事件积压导致整体卡顿**（14.9）：主循环原每帧只取 1 条旋钮事件（30/s），快拧时编码器报数远超消化速度 → 缓冲区积压、后续环操作排队延迟数秒。改为每帧排空全部事件、同环 delta 合并一次应用、press 一帧最多一次（叠加 400ms 防抖） |
| 2.4 | 2026-10-13 | **巡航环段显示改静态三档常亮**（14.3）：用户反馈逐状态动画"一会儿亮一会儿灭"既烦又不清晰。改为活跃（THINKING/WORKING/BLOCKED）=常亮 10 全环同步点亮、有任务不活跃（QUEUED/DONE/ERROR）=低亮 3、空段=灭 0；焦点游标保持中间 2 颗满亮 15（比活跃档高一档保持可见） |
| 2.5 | 2026-10-13 | **巡航环段改为逐点镜像 grid 状态区**（14.3，取代同日 v2.4）：段 seg 第 k 颗 LED = `grid.status_brightness(state, k, seg, t)`，水波/随机亮灭/跑马灯/慢闪/呼吸与 grid 完全同步同相——用户澄清"不烦"的标准是"与 grid 一致的可预期变化"而非静止；焦点游标仍盖中间 2 颗满亮 15；`segment_level`/静态档位常量移除 |
| 2.6 | 2026-10-13 | **修复 ring 3 子 agent 监视"无子 agent 却全亮"**（14.6）：三重 bug——①工具名子串匹配把 TaskCreate/TaskUpdate 等任务清单工具误判为子 agent（实测一个会话 57 个）；②结束记录类型实为 `function_call_result`（非 function_call_output）从未配上对；③配对字段实为驼峰 `callId`（非 call_id）。后果：误判记录全部卡 running、追光铺满整环。修复：工具名精确匹配 + 真实格式配对 + **只显示正在运行的子 agent**（done/error 不占段，无运行=整环灭）；真实 transcript 验证误判会话归零 |
| 2.7 | 2026-10-17 | **macOS 兼容**：①朗读后端按平台分发——macOS 用系统自带 `say`（婷婷离线中文语音，子进程+stdin，kill 停止），Windows 保持 SAPI，`_SAPI_AVAILABLE` 泛化为 `_TTS_AVAILABLE`；②`websocket-client` 依赖解除 win32 限制（CDP 跨平台通用，DOM 选择器与 Electron 版本绑定而非 OS）；③`install_hooks.sh` 跨平台（自动探测 `.venv/bin/python` 与 `.venv/Scripts/python.exe`，去掉 `pwd -W`）；④新增 macOS 启动脚本组（`*.command` + LaunchAgent 自启，替代 `.bat`）；tray（pystray）在 macOS 走菜单栏，代码无需改动 |
| 2.8 | 2026-10-17 | **macOS 朗读改美嘉 + 语速拉满**（12.4）：①默认语音 `Tingting`→`Meijia`（美嘉，用户偏好），并加**运行时可用性探测**——`say -v '?'` 不列出按需下载的中文语音、`say -v <未知名>` 又 exit 0 只生成 512 字节空音频，故必须试合成并按产物大小判定；不可用时依次回退 Tingting、系统默认。②语速 `-r 260`→`900`（实测 `say` 上限：900 与 1200 输出等长，已饱和；260→900 约快 3 倍） |
| 2.9 | 2026-10-17 | **修复 grid 按键全部无反应**（4.2/12.5）：根因是 serialosc-device 的按键目标端口注册（`/sys/port`）并非永久——设备重枚举、serialoscd 重启或其他客户端后注册都会覆盖它；失效后 **LED 仍正常（发送不需要注册）但按键被静默丢弃**，症状极具误导性。修复：`MonomeConnection.reassert_port()` + 主循环每 10s（`MONOMEWB_PORT_ASSERT_INTERVAL`）重发注册。同时 CDP 熔断冷却 8s→3s（WorkBuddy 重启后快速恢复） |
| 2.10 | 2026-10-17 | **朗读语速回调 900→600**（12.4）：900 是 `say` 的饱和上限，实听偏赶（信息密度过高、听着累）。600 为约 2.3 倍速，兼顾效率与可听性（用户选定）。语音仍为美嘉 |
| 2.11 | 2026-10-17 | **修复幽灵按键（自动新建任务 + 自动开语音）**（7.9）：症状精确对应「空列 y=5 的 voice_new」，成因是 serialosc 事件重放 / 老 grid 串口噪声**成串涌入**，而 daemon 每帧只取 1 条事件，把一串噪声摊成十几帧当"人类连点"逐条执行。新增 `KeyGate` 三层过滤：成串短路（≥3 条 / 间隔 <25ms 整串丢弃）、`/sys/port` 重发后 300ms 静默窗、同键 200ms 去抖；`MonomeConnection.poll_keys()` 改为一次取空缓冲并带到达时刻（成串检测的前提）；丢弃事件写 `monomewb-keys.log` 取证 |
| 2.12 | 2026-10-17 | **选中列标记**（3.6）：`Task` 新增 `selected`（bool），由 CDP `list_conversations()` 的 `selected` 同步进状态文件；渲染时选中列状态区中间两格（`y=1`/`y=2`）恒亮 15，用来标示「当前 WorkBuddy 侧边栏选中的是哪一个任务」。按列切换会话时做乐观更新（立刻亮），随后 CDP 同步纠偏；`merge_sessions` 把选中变化计入 changed，保证状态文件即时落盘 |
| 2.13 | 2026-10-18 | **修复 arc 与 grid 不同步**（14.3/14.10）：①**热插拔**——daemon 原来只在启动时探测一次 arc，启动时没插就永久跳过（本次实测日志从未出现 `arc 已连接`），改为每 5s 重试；②**状态同源**——ring 0 改用 `effective_state`（原先直接用 `task.state`，暂停/空闲宽限期与 grid 不一致）；③**选中标记**——选中段中间 2 颗恒亮 15（与 grid 3.6 一致），焦点游标因此从中间 2 颗移到**两端 2 颗**避免语义冲突；④**端口保活**——`/sys/port` 与 `/sys/prefix` 每 10s 重发，防旋钮事件静默丢失 |
| 2.14 | 2026-10-18 | **修复「grid/arc 控制 WorkBuddy 失效」**（11.3）：根因是 `urllib` 读系统代理——macOS 系统代理为 `127.0.0.1:3213` 且例外列表不含回环地址，终端进程有 `http_proxy` 环境变量而 launchd 启动的 daemon 没有，于是**同一脚本终端 20/20 成功、daemon 每次 `Remote end closed connection without response`**，daemon 卡在「CDP 熔断冷却中」。修复：`/json` 探测与 target 枚举改用 `http.client` 直连回环（彻底不碰代理），target id 缓存 60s（多数调用不再打 HTTP），连接失败清缓存重试一次；daemon 的会话同步不再用吞异常的 `sync_from_cdp`，改为直接调 `list_conversations` 并按 30s 限流打印真实错误（此前 CDP 挂掉时日志毫无线索） |
| 2.15 | 2026-10-18 | **修复水波纹帧率低（macOS 10.9fps）**（3.5）：①加帧率诊断（每 10s 打印 fps / 帧耗时 / 渲染+发送 / 睡眠超时）后实测 **10.9 fps / 目标 30**，帧耗时仅 15ms 但 **`sleep` 超出 58ms/帧**——launchd 启动的后台进程被内核 **timer coalescing** 合并定时器（终端里同代码只超 3~4ms）；`NSProcessInfo.beginActivity` 的 assertion 已注册（`pmset` 可见）仍无效，QoS 提到 USER_INTERACTIVE 也无效，只有忙等能打满。②主循环改自适应等待：默认 sleep + EMA 动态补偿系统超时；检测到单次超时 >20ms 自动切忙等并在日志提示；LaunchAgent 加 `ProcessType=Interactive` 从源头解除限制。③**grid/arc 事件 socket 改 `setblocking(False)`**——原来 `settimeout(0.005)` 让每帧排空固定白等 5ms×2，帧耗时 17.4ms 中只有 0.6ms 是真正渲染+发送。修复后帧耗时 5.2ms、帧率 **30.0fps** |
| 2.16 | 2026-10-18 | **修复 arc 上「16 级亮度差异没拉开」**（14.3）：硬件只有 16 级亮度，低段 1~4 的 LED 感知差异极小，而水波正好用这段，导致 arc 环上看不出起伏。新增 `arc.ring_level()` 固定表重映射（低段 ×1.5、高段压到 8..15）：QUEUED 水波 1~4→2~6、WORKING 6~12→9~13、DONE 4~15→6~15、BLOCKED 0/15 不变，端点与单调性保持。**只作用于 arc**（grid 保持原始亮度）；`MONOMEWB_RING_CURVE=linear` 可关闭 |
| 2.17 | 2026-10-18 | **arc 水波单独铺开**（14.3）：对照实验（grid/arc 同时显示 0..15 梯度）证实 grid 过渡正常、arc 不正常；用户指出「刷 geekdynake 固件前水波可见、刷后不可见」→ 定位为**固件重写 RGB LED 驱动后亮度表变化**：低段 0~2 **不单调**（最暗比次暗亮）、高段 9~15 饱和。`arc_test_levels()` 是固件函数无法修改，改在发送端绕开：水波改用 `_wave_level()` 把 1..4 线性铺到 **3..9**（对比度 3 级→6 级），其余状态仍走 `ring_level` |
| 2.18 | 2026-10-18 | **arc.py 清理**：删除死代码 `SEG_EMPTY_BRIGHT`（全项目零引用）；修正两处已过时的注释（`FOCUS_BRIGHT` 仍写"中间 2 颗"、`_RING_CURVE` 仍写"QUEUED 1~4→2~6"）；补模块与 `render_cruise_ring` 文档（亮度不再是逐点透传）；新增 `arc_level(state, raw)` 统一换算入口，把「哪个状态走哪条映射」从渲染循环里收拢；修 `MONOMEWB_RING_CURVE=linear` **不能关闭水波映射**的缺陷（设置形同虚设）。行为与 v2.17 一致，308 测试通过 |
| 2.19 | 2026-10-18 | **托盘显示设备连接状态**：daemon 每 5 秒把 grid/arc 的连接信息（id / type / dev_port）原子写入 `~/.workbuddy/monomewb-devices.json`（临时文件 + `os.replace`）；托盘读该文件，右键菜单顶部两行显示 `grid monome 128 ✓ :14381`、`arc monome arc G ✓ :12308`，tooltip 显示 `grid ✓ arc ✓`，**图标三态**（绿=齐全 / 琥珀=有设备断开 / 灰=daemon 未跑）。文件超过 12 秒没更新视为过期（daemon 卡死或退出），避免显示过期的“已连接”。两个进程通过文件通信而非 IPC，避免引入端口/协议负担 |
| 2.20 | 2026-10-31 | **修复朗读只读最后一段 + 尖括号内容被吞**（12.2）：①`extract_latest_answer` 从「只取最后一条 assistant」改为「取最后一条 user 之后所有 assistant 文本，过滤过渡引子后拼接」——实测一轮回答有 12 段 assistant（11 段 24–78 字引子 + 1 段 1595 字正文），旧规则在正文被拆成多条时只读到结尾；新增 `_is_lead_in()` 判定引子（<150 字且冒号结尾或特定开头词），全被过滤时退回最后一条。②`clean_for_speech` 新增尖括号剥离与 HTML 实体反转义——**macOS `say` 会把 `<...>` 当语音标记吞掉**，实测同一句 3.60s→1.42s（丢 60%），只删括号保留内容；同时 `html.unescape` 处理 transcript 里的 `&lt;服务名&gt;`。318 测试通过 |
