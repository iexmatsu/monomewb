# Windows 使用说明

> 这份文档的目标：确认在 Mac 上做的优化，PC 上直接拉取就能用。

## 一、结论：PC 上 git pull 即可，不需要移植

v2.13 – v2.19 的改动**绝大多数是平台无关的**，`git pull` + `uv sync` 后自动生效：

| 改动 | 版本 | 跨平台？ | 说明 |
|---|---|---|---|
| arc 热插拔（每 5s 重连） | v2.13 | ✅ | 纯 socket/UDP 逻辑 |
| ring 0 用 `effective_state` | v2.13 | ✅ | 纯计算 |
| 选中列标记 / 焦点游标移到两端 | v2.13 | ✅ | 纯计算 |
| `/sys/port` 保活 | v2.13 | ✅ | 纯 OSC |
| CDP 探测改 `http.client` 直连 | v2.14 | ✅ | **Windows 同样受益**（不再受代理影响） |
| 事件 socket 改非阻塞 | v2.15 | ✅ | 帧耗时从 17ms 降到 5ms |
| sleep 动态补偿 + 自适应忙等 | v2.15 | ✅ | Windows 的 sleep 本来就准，不会触发忙等 |
| arc 亮度曲线 / 水波铺开 | v2.16–2.18 | ✅ | 纯计算 |
| 托盘显示设备状态 | v2.19 | ✅ | 文件通信 + pystray，两侧 API 一致 |

**macOS 专属、Windows 会静默跳过的两项**（本来就是 mac 的问题，Windows 没有该机制）：

- `_prevent_app_nap()`：App Nap 抑制
- `_raise_thread_qos()`：线程 QoS 提升（已加 `sys.platform != "darwin"` 提前返回，不再打日志）

## 二、安装与启动

```bat
uv sync --extra dev
```

`pyproject.toml` 里 `pywin32` 带 `sys_platform == 'win32'` 标记，只在 Windows 安装；
macOS 的 `say` 后端零依赖。

启动方式（都在 `.bat` 里，用 `pythonw.exe` 无控制台）：

| 脚本 | 用途 |
|---|---|
| `start_tray.bat` | **推荐**：托盘常驻，自动拉起 daemon |
| `start_daemon.bat` | 前台调试（能看到日志） |
| `start_daemon_hidden.bat` | 后台跑 daemon（无托盘） |
| `stop_daemon.bat` | 停掉所有 monomewb 进程 |
| `install_tray_autostart.bat` | 注册开机自启（写入启动项） |
| `uninstall_tray_autostart.bat` | 取消自启 |

## 三、平台差异对照

| 项目 | macOS | Windows |
|---|---|---|
| 朗读 | `say`（系统自带，Meijia/Tingting 语音） | SAPI（`pywin32`，Huihui 语音） |
| 托盘 | pystray + NSStatusBar | pystray + Win32 托盘 |
| 开机自启 | LaunchAgent（`install_tray_autostart_mac.sh`） | 启动项（`install_tray_autostart.bat`） |
| 帧率控制 | 需要抑制 App Nap / 提 QoS | 无此机制，sleep 本来就准 |
| 设备发现 | serialosc（Homebrew） | serialosc for Windows |

## 四、PC 上第一次跑，检查这几项

1. **托盘图标**：右键菜单顶部应出现
   ```
   grid   monome 128  ✓  :14381
   arc    monome arc G  ✓  :12308
   ```
   如果是灰色的 `—（daemon 未运行）`，说明 daemon 没起来。

2. **设备枚举**（命令行验证）：
   ```bat
   .venv\Scripts\python -c "from monomewb.arc import ArcConnection; print(ArcConnection.discover(1.5))"
   ```
   应看到两个元组，`dev_type` 分别是 `monome 128` 和 `monome arc G`。

3. **CDP 连通**：WorkBuddy 必须以 `--remote-debugging-port=9222` 启动，
   `curl http://127.0.0.1:9222/json` 应返回 JSON。

4. **按键**：按 grid 的 y=0 行应切换会话；日志可见 `按键 (x=.., y=0) -> select`。

5. **朗读**：按 y=4 行，应听到中文朗读（SAPI Huihui）。

## 五、Windows 常见问题

**按键突然没反应，但灯亮着**

serialosc 给 grid 起的 `serialosc-device` 进程失联了。**拔插 USB 线**即可恢复。
不要用任务管理器去杀那个进程——serialosc 不会重建被 kill 的设备进程，只会等下一次真实的 USB 插拔事件。

判断方法：daemon 日志里完全没有 `按键 (x=..)` 记录，但帧率日志正常。

**CDP 一直报「熔断冷却中」**

WorkBuddy 没开调试端口，或者开着但 9222 被别的程序占了。检查：

```bat
curl http://127.0.0.1:9222/json
```

**托盘不出现**

`pystray` 依赖 `pillow`，确认 `uv sync --extra dev` 装好了；
用 `start_daemon.bat` 前台跑一次，看有没有报错。
