# arc 4 颜色调节 GUI

给 geekdynake 固件（v1.1.0）的 arc 4 用的调色界面：浏览器里拖动取色器，灯环实时变色。

## 文件

| 文件 | 作用 |
|---|---|
| `start_arc_color.command` | **双击这个**：起本地静态服务并用浏览器打开界面 |
| `arc_color_gui.html` | 界面本体（Web Serial，浏览器直接连串口，无后端） |
| `check_arc_mode.command` | 双击后按提示操作，实时告诉你有没有切到 iii 模式 |
| `flash_arc_firmware.command` | **原厂固件没刷过的话先跑这个**：自动检测 bootloader 磁盘并写入固件 |

## 第一次用：先刷固件

出厂固件没有 iii 模式，所以“按住编码器插 USB”不会有任何效果。需要先刷 `arc 4 firmware v1.1.0(geekdynake).uf2`：

**双击 `flash_arc_firmware.command`**，然后按它提示做：

1. 拔掉 arc 的 USB 线
2. 找到 arc **背面**的小按钮（有些批次是凹进去的针孔，需要笔尖或纸别针），**按住不放**
3. 保持按住，把 USB 线插回电脑
4. 电脑上出现一个 U 盘（`RPI-RP2` / `ARC4`）后松开

脚本检测到磁盘就自动写入，设备随后自动重启（U 盘消失是正常的）。macOS 如果弹「磁盘没有正确推出」，点忽略即可。

> 脚本只认带 `INFO_UF2.TXT` 的磁盘（RP2040 bootloader 的唯一标志），不会误写其它盘。
> 刷完默认回到 arc 模式，之前设置的颜色会保留。

刷完之后再做下面的步骤切 iii 模式。

## 用法

1. **把 arc 切到 iii 模式**：按住任意一个编码器（**按下去**，不是旋转）再插 USB，约 1 秒后松开。
   （开机动画：波纹 = iii 模式，彗星 = arc 模式）
2. 双击 `start_arc_color.command`，浏览器会打开调色界面。
3. 点「连接 arc」，在弹窗里选 `cu.usbmodemm01527751`（arc 的串口）。
4. 拖颜色/亮度，灯环即时变化。

关掉终端窗口就停止本地服务。

### 怎么确认已经是 iii 模式

最省事：双击 **`check_arc_mode.command`**，它会实时显示当前是哪个模式（USB 上出现 `CAFE:1101` 才是 iii），
切换成功会直接打印 ✓；失败还会列出常见原因。

界面连上后也会发一条 `print(iii_version)` 并显示设备回传：

- 日志里出现 `← v1.1.2`（或类似版本号）→ **iii 模式，可以调色**
- 2 秒内没有任何回传 → **还在 arc 模式**，界面会提示。此时串口能打开、命令发得出去，但设备根本不执行 Lua，表现就是“连上了但灯不动”

命令行也可以直接查：

```bash
ioreg -p IOUSB -l -w 0 | grep -c 51966   # 大于 0 就是 iii 模式
```

### 切换为什么可能失败

固件的判定是「**按住**编码器 → **再**插 USB → 约 1 秒后松开」，顺序不能反：

- 插线之前就要按住（插上后才按无效）
- 要按到底（编码器按下去有轻微咔哒感，不是旋转）
- 插上后保持约 1 秒再松，松太快会被当成普通开机
- 开机动画：**波纹 = iii**，彗星 = arc

如果反复都失败，先确认固件：**arc 模式下灯环如果只有单色（暖白/白）**，
说明还是原厂固件，需要先刷 `arc 4 firmware v1.1.0(geekdynake).uf2`
（按住 arc 背面按钮插入电脑 → 出现 U 盘 → 把 uf2 拖进去 → 自动重启）。

## 为什么不用 diii 网页

功能一样（都是往串口发 Lua），但这个界面是**专门为调色做的**：4 个环各自的取色器、亮度滑块、16 级梯度测试、一键保存主题色，不用改脚本重传。

## 底层命令（想手改脚本时的对照）

| 界面操作 | 发出的 Lua |
|---|---|
| 改某环颜色 | `arc_ring_color(n, 0xRRGGBB) arc_refresh_now()` |
| 改亮度（所有环） | `arc_led_all(level) arc_refresh_now()` |
| 16 级亮度测试 | `arc_test_levels()` |
| 保存为主题色（断电保留） | `arc_theme_color(r, g, b)` |
| 全灭 | `arc_led_all(0) arc_refresh_now()` |

## 常见问题

**点「连接 arc」没有任何弹窗**

说明页面不在安全上下文里。必须通过 `start_arc_color.command` 打开（地址是 `http://127.0.0.1:8787/...`）；
直接双击 HTML 打开（`file://`）或在 WorkBuddy 的内置预览面板里打开，Web Serial 都会被禁用。

**报错 `Access to the feature "serial" is disallowed by permissions policy`**

页面被嵌在 iframe 里（WorkBuddy 预览面板、各种内置浏览器面板都是），父页面的
Permissions Policy 把 `serial` 特性禁了，这与浏览器权限无关。

界面现在会自动检测：这种情况下顶部会出现红框提示并禁用「连接」按钮，点里面的
**「在独立窗口打开」**即可（或直接双击 `start_arc_color.command`）。

**弹窗里看不到设备 / 显示被拒绝**

- 端口被 serialosc 占着时，设备能选但打开会失败 → `brew services stop serialosc`
- 之前拒绝过权限：打开 `edge://settings/content/serialPorts`（Chrome 是 `chrome://settings/content/serialPorts`），把本地页面从"禁止"里删掉
- macOS 本身不需要给浏览器额外的串口授权（不像摄像头/麦克风），这一步没有系统弹窗是正常的

**连接时提示「无法打开」或端口不出现**

serialosc 会抢先占用 arc 的串口（它把设备当成 monome arc 认领了）。调色前先停掉它：

```bash
brew services stop serialosc
```

调完再恢复（注意：恢复后 grid 监控会自动接上，但 monomewb 的 daemon 可能需要重启一次才能重新拿到设备）：

```bash
brew services start serialosc
```

**颜色闪一下就变回去了**

说明设备上还跑着动画脚本（`rgb_showcase.lua` / `rgb_showcase2.lua` / 开机脚本 `init.lua`），它的 metro 每帧重绘会覆盖你的颜色。先在 diii 里停掉脚本（或换成静态脚本），再用这个界面调。

**界面打不开 / 取色器没反应**

Web Serial 只有 Chrome / Edge 支持，Safari 不行。

**低亮度偏色**

固件 v1.1.0 已经修过这个问题（暖黄在最低亮度不再变纯黄）。如果还偏，点「16 级亮度测试」逐级看，确认是哪一级出问题。
