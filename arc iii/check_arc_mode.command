#!/bin/bash
# check_arc_mode.command - 监测 arc 是否切到 iii 模式
# 双击运行，然后按提示操作，脚本会实时告诉你结果。
set -uo pipefail

echo "==============================================="
echo " arc 模式监测（最多 30 秒）"
echo "==============================================="
echo
echo "现在请："
echo "  1. 拔掉 arc 的 USB 线"
echo "  2. 按住任意一个编码器（要按下去，不是旋转）"
echo "  3. 保持按住，把 USB 线插回去"
echo "  4. 心里数 1 秒，再松手"
echo
echo "切换成功时设备会重启一次，下面是实时状态："
echo

last=""
for i in $(seq 1 60); do
  cafe=$(ioreg -p IOUSB -l -w 0 2>/dev/null | grep -c "51966")
  if [ "$cafe" -gt 0 ]; then
    echo
    echo "✓ 检测到 iii 设备（VID CAFE:1101）—— 切换成功！"
    echo
    echo "  现在可以双击 start_arc_color.command 打开调色界面。"
    echo "  （注意：iii 模式下 serialosc 不会占用它，直接连接即可）"
    exit 0
  fi

  port=$(ls /dev/cu.usbmodem* 2>/dev/null | head -1)
  if [ -z "$port" ]; then
    state="设备未连接（USB 已拔出）"
  else
    holder=$(lsof "$port" 2>/dev/null | awk 'NR==2 {print $1}')
    if [ -n "${holder:-}" ]; then
      state="$port 被 $holder 占用 → arc 模式"
    else
      state="$port 已就绪，但 VID 不是 CAFE → arc 模式"
    fi
  fi

  if [ "$state" != "$last" ]; then
    printf "[%2ds] %s\n" $((i / 2)) "$state"
    last="$state"
  fi
  sleep 0.5
done

echo
echo "✗ 30 秒内没有检测到 iii 模式，当前仍是 arc 模式。"
echo
echo "常见原因："
echo "  · 编码器没按到底 —— 要按下去（有轻微咔哒感），不是旋转"
echo "  · 插线之后才按 —— 必须在插线之前就按住"
echo "  · 松手太快 —— 插上后保持约 1 秒再松"
echo "  · 固件没刷 —— 如果 arc 模式下灯环只有单色（暖白/白），"
echo "    说明还是原厂固件，需要先刷 arc 4 firmware v1.1.0(geekdynake).uf2"
echo
echo "固件刷法（见更新说明第五节）："
echo "  1. 按住 arc 背面按钮，插入电脑 → 出现 U 盘"
echo "  2. 把 .uf2 拖进去 → 设备自动重启"
echo
read -r -p "按回车关闭..." _
