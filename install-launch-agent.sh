#!/bin/bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
LABEL="io.github.wv-ce.clash-verge-monitor"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
LOG_DIR="$HOME/Library/Logs"
mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>${DIR}/monitor.py</string>
    <string>--host</string>
    <string>127.0.0.1</string>
    <string>--port</string>
    <string>8787</string>
    <string>--no-open</string>
  </array>
  <key>WorkingDirectory</key>
  <string>${DIR}</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>5</integer>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/ClashVergeTrafficMonitor.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/ClashVergeTrafficMonitor.err.log</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>CVTM_PORT</key>
    <string>8787</string>
  </dict>
</dict>
</plist>
PLIST
launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
if launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null; then
  echo "已安装并启动 LaunchAgent：$PLIST"
else
  echo "LaunchAgent 自动加载失败（常见于沙盒/权限受限终端）。"
  echo "正在当前会话中用后台进程启动监控..."
  pkill -f "monitor.py .*--port 8787" >/dev/null 2>&1 || true
  sleep 2
  nohup /usr/bin/python3 "${DIR}/monitor.py" --host 127.0.0.1 --port 8787 --no-open \
    > "$LOG_DIR/ClashVergeTrafficMonitor.log" 2> "$LOG_DIR/ClashVergeTrafficMonitor.err.log" &
  echo "如果希望在普通 Terminal 中安装开机自启，请重新执行本脚本。"
  echo "也可以直接运行：cd \"$DIR\" && ./run.sh"
fi
echo "面板地址：http://127.0.0.1:8787/"
echo "日志：$LOG_DIR/ClashVergeTrafficMonitor.log"
