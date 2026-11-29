#!/bin/bash
set -euo pipefail
for LABEL in "io.github.wv-ce.clash-verge-monitor" "com.wv.clash-verge-traffic-monitor"; do
  PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
  if [ -f "$PLIST" ]; then
    launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
    rm -f "$PLIST"
  fi
done
echo "已停止并移除 Clash Verge 流量统计 LaunchAgent"
echo "历史数据库仍保留：$HOME/Library/Application Support/ClashVergeTrafficMonitor/traffic.db"
