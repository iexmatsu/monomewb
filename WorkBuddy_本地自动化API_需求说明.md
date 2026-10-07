# WorkBuddy「本地自动化 API」需求说明

> 提交对象:WorkBuddy 产品/研发团队
> 提交人:houch(腾讯 · 音频设计岗)
> 日期:2026-10-07
> 主题:提供官方本地自动化接口(Loopback HTTP/WebSocket + Token),替代 CDP DOM 抓取
> 配套文档:《WorkBuddy「设置内 CDP 调试开关」需求说明》(P0,本文件为 P1/P2)

---

## 摘要

我用 monome grid 硬件给 WorkBuddy 做了一个「物理任务调度台」:16 列 LED 实时显示全部 agent 会话状态,按键完成切会话、语音输入、发送、停止、朗读回答。目前所有能力都建立在 **CDP DOM 抓取**之上——点击私有 class 的按钮、解析 hash 命名的选中态、每 5 秒轮询会话列表。**这些选择器是 WorkBuddy 的私有实现,每次 UI 改版都可能悄悄打碎外部工具。**

恳请提供一个**官方的本地自动化 API**:仅绑定 127.0.0.1、Token 鉴权、默认关闭。6 个 REST 端点 + 1 个事件流,即可覆盖硬件联动与自动化场景的全部核心诉求,并把外部工具的维护成本从 WorkBuddy 团队身上彻底摘掉。

## 一、背景与现状:外部工具现在在做什么

| 能力 | 现在的实现方式 | 脆弱点 |
|------|----------------|--------|
| 切换会话焦点 | CDP 点击 `.conversation-item[data-conversation-id]` 卡片 | DOM 结构变更即失效 |
| 读取会话列表 | CDP 枚举侧栏 DOM,每 5s 轮询一次 | 轮询开销 + 选中态 class 带构建 hash(`_selected_1ufy3_20`) |
| 语音输入 | CDP 点击 `cr-voice-trigger` / `cr-voice-pill__confirm` | 依赖按钮 class 与 aria-label 文案 |
| 发送消息 | CDP 点击 `cr-send-button`(aria-label="发送") | 同上;输入框聚焦状态影响快捷键 |
| 停止执行 | CDP 点击 `cr-send-button--sending`(aria-label="停止") | 同上 |
| 新建任务 | CDP 点击「新建任务」页签 + 手动 focus 输入框 | 页签 active 态靠 class 字符串匹配 |
| 感知会话状态 | hooks(SessionStart/PreToolUse/Stop 等)短进程拼事件,自行推断「思考中/工作中/空闲」 | 事件时序有竞态(Stop 迟到),需要宽限期等 hack 修正 |
| 朗读最新回答 | 解析 transcript jsonl 文件,自行提取最后一条 assistant 文本 | 文件格式无契约 |

**核心矛盾:需求是正当的(自动化/硬件联动),通道是私有的(CDP + DOM)。** 只要 WorkBuddy 提供官方通道,上述全部 hack 立即作废。

## 二、核心诉求

### P1:本地自动化 REST API(6 个端点)

仅在设置中显式开启后可用(与 P0 的 CDP 开关并列,或合并为「开发者模式」总开关)。

| # | 端点 | 方法 | 说明 | 替代的 hack |
|---|------|------|------|-------------|
| 1 | `/api/local/v1/sessions` | GET | 返回全部会话:`[{id, title, state, active}]`,state ∈ `idle/thinking/working/blocked/done/error`(官方状态机,而非外部猜测) | 5s 轮询 DOM + hook 状态推断 |
| 2 | `/api/local/v1/sessions/{id}/activate` | POST | 把主窗口焦点切到指定会话 | CDP 点击会话卡片 |
| 3 | `/api/local/v1/sessions/new` | POST | 打开新建任务输入区并聚焦输入框 | CDP 点击页签 + DOM focus |
| 4 | `/api/local/v1/input/send` | POST | 发送当前输入框内容(body 可带 `text` 直接写入并发送) | CDP 点击发送按钮 |
| 5 | `/api/local/v1/input/voice` | POST | 语音输入 toggle:未激活→开始录音;录音中→确认转写(返回 `{action: "started"|"confirmed"}`) | CDP 点击语音按钮/pill |
| 6 | `/api/local/v1/sessions/{id}/stop` | POST | 中断指定会话正在执行的 agent | CDP 点击停止按钮 |

可选(锦上添花):

| # | 端点 | 说明 |
|---|------|------|
| 7 | `/api/local/v1/sessions/{id}/latest_reply` | 返回该会话最新一条 assistant 回答的纯文本(供 TTS/外显) |

### P2:事件推送(WebSocket 事件流)

`GET /api/local/v1/events`(Upgrade: WebSocket),订阅后推送:

```json
{"type": "session.state_changed", "session_id": "...", "state": "working", "ts": 1759800000}
{"type": "session.reply_finished", "session_id": "...", "ts": 1759800012}
{"type": "session.created", "session_id": "...", "title": "..."}
{"type": "session.archived", "session_id": "..."}
```

**价值**:外部工具从「轮询 + 猜状态」变为「订阅 + 精确状态」,hooks 方案与 5s 轮询同时退役,时序竞态(如 Stop 事件迟到)由官方状态机根治。

## 三、安全设计(与 P0 文档一致并收紧)

1. **默认关闭**:设置 → 开发者 中显式开启,开启时弹确认框说明能力范围。
2. **仅绑定 127.0.0.1**:禁止局域网访问。
3. **Token 鉴权**:开启时生成随机 token,回显在设置页(可复制);所有请求需带 `Authorization: Bearer <token>`;支持一键轮换。
4. **端口可配置/自动分配**:避免固定端口被本机扫描;端口与 token 均在设置页可见。
5. **状态提示**:开启期间界面显式标识(状态栏角标),防止遗忘。
6. **能力收敛**:API 仅暴露「会话操作与输入控制」,不暴露文件系统、设置读写、账号信息——比裸 CDP(可读页面一切内容、可注入任意脚本)**显著收窄**。

## 四、与 P0(CDP 开关)的关系

| 方案 | 定位 | 维护成本(团队) | 稳定性(外部工具) | 安全面 |
|------|------|----------------|------------------|--------|
| P0 CDP 开关 | 通用调试能力,兜底方案 | 低 | 低(DOM 私有实现,随版本漂移) | 大(全页面读写) |
| **P1/P2 官方 API** | **面向自动化/硬件生态的契约** | 中(一次定义,长期稳定) | **高(语义化契约)** | **小(能力收敛 + token)** |

两者不冲突:P0 低成本可先落地;P1/P2 是长期正解。即便 P1 落地,P0 仍对通用调试有价值。

## 五、真实使用场景(需求佐证)

**monome grid × WorkBuddy 任务调度台**(已完整实现并日常使用):

- 16 列 LED = 16 个会话槽位,状态一目了然:水波=空闲、随机亮灭=思考、跑马灯=工作、慢闪=等待审批、常亮=完成;
- 按键操作:按列切会话、y=5 语音输入(再按确认转写)、y=7 发送、y=6 停止、y=4 朗读最新回答;
- 空列 = 新建任务输入区:按键 → 语音口述 → 发送,创建新任务全程不碰键盘;
- 任务完成时硬件提示音 + LED 常亮。

以上每一个按键,背后都是一次 CDP DOM 抓取。**这正是 P1 六个端点的现成验收场景**——API 落地后,我可以第一时间迁移并反馈完整测试报告。

## 六、期望收益

1. **对用户**:硬件/自动化工作流稳定可用,不再随版本漂移而失效;
2. **对团队**:外部集成有官方契约可依,收到的是 API 需求而非 DOM 依赖的 bug 报告;安全面从「裸 CDP」收敛为「最小能力 + token」;
3. **对生态**:为宏按键、Stream Deck、语音控制、无障碍操作等更多自动化场景打开官方通道。

## 待办清单(建议团队评估项)

- [ ] P0:设置内 CDP 开关(见配套文档)
- [ ] P1:6 个 REST 端点的可行性评审(会话模型、输入管线、语音模块的接口边界)
- [ ] P1:token 生成/轮换/存储方案
- [ ] P2:事件流的状态机定义(idle/thinking/working/blocked/done/error 是否覆盖真实生命周期)
- [ ] 试点:houch 提供 monome 场景作为首个外部集成方,输出验收报告

---

### 附:可提供的材料

- monome grid 联动演示视频/GIF(30 秒);
- 现有实现的技术拆解(CDP 调用清单、hook 事件映射表、状态推断逻辑),供团队评估 API 覆盖面;
- 首批内测反馈与兼容性测试。
