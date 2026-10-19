#!/bin/bash
# flash_arc_firmware.command - 把 arc 4 固件刷进设备（RP2040 bootloader / UF2）
#
# 安全策略：只有当磁盘根目录存在 INFO_UF2.TXT（RP2040 bootloader 的唯一标志）
# 时才写入，绝不会碰其它磁盘。
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UF2="$(ls "$DIR"/*.uf2 2>/dev/null | head -1)"

if [ -z "${UF2:-}" ]; then
  echo "[ERROR] 当前目录找不到 .uf2 固件：$DIR"
  read -r -p "按回车关闭..." _
  exit 1
fi

echo "==============================================="
echo " 刷写 arc 4 固件"
echo "==============================================="
echo
echo "固件: $(basename "$UF2")"
echo "大小: $(du -h "$UF2" | cut -f1)"
echo
echo "请按以下步骤操作："
echo
echo "  1. 拔掉 arc 的 USB 线"
echo "  2. 找到 arc 背面的小按钮（可能需要笔尖/回形针），按住不放"
echo "  3. 保持按住，把 USB 线插回电脑"
echo "  4. 电脑上出现一个 U 盘（可能叫 RPI-RP2 / ARC4）后，松开按钮"
echo
echo "脚本会每 0.5 秒检查一次，检测到就自动写入。"
echo "（最多等 90 秒）"
echo

for _ in $(seq 1 180); do
  for vol in /Volumes/*; do
    # 只认 RP2040 bootloader：必须有 INFO_UF2.TXT
    if [ -f "$vol/INFO_UF2.TXT" ]; then
      echo
      echo "✓ 检测到 bootloader 磁盘: $vol"
      echo "  正在写入固件…"
      if cp "$UF2" "$vol/" 2>/dev/null; then
        echo
        echo "✓ 写入完成。设备会自动重启（几秒后 U 盘消失是正常的）。"
        echo
        echo "刷完后："
        echo "  · 开机默认是 arc 模式（灯环会显示彗星动画）"
        echo "  · 想调颜色：按住任意编码器 + 插 USB → 切到 iii 模式"
        echo "  · 然后双击 start_arc_color.command"
        echo
        echo "如果 macOS 弹出「磁盘没有正确推出」，直接点忽略即可。"
        read -r -p "按回车关闭..." _
        exit 0
      else
        echo "[ERROR] 写入失败（磁盘可能已只读或已重启）"
        read -r -p "按回车关闭..." _
        exit 1
      fi
    fi
  done
  sleep 0.5
done

echo
echo "✗ 90 秒内没有检测到 bootloader 磁盘。"
echo
echo "检查一下："
echo "  · 背面按钮是不是真的按住了（有些批次是凹进去的针孔，要塞进纸别针）"
echo "  · 是不是先按住再插线（顺序不能反）"
echo "  · 换一根 USB 数据线试试（充电线没有数据传输）"
echo "  · arc 现在插着的话，先拔掉再重来一次"
echo
read -r -p "按回车关闭..." _
