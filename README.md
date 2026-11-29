# Clash Verge Monitor

一个零第三方依赖的 **Clash Verge / Mihomo** 本地流量统计与监控 Companion 应用，提供原生 macOS 菜单栏速率显示、交互式多视图数据面板、节点多倍消耗统计以及订阅每日自动签到功能。

> Clash Verge 本身不提供公开插件系统，本工具作为独立的本地只读 Companion 运行，**不会修改 Clash Verge 配置文件，也不会接管代理流量**。

## 核心特性

### 流量监测与可视化
- **原生 macOS 菜单栏速率**：双行固定宽度实时显示上传 / 下载速率，数值变化时不抖动；关闭主窗口后自动常驻菜单栏，点击图标即可重新唤出。
- **总览仪表盘**：
  - 4 项核心 KPI 卡片：今日代理消耗、今日直连流量、今日合计 / 累计监控、活跃连接概览。
  - **多维用量统计图**：支持 `今日 / 24小时 / 7天 / 30天` 时间维度、`柱状图 / 折线图` 切换、`代理流量 / 全部流量` 筛选，以及按 `应用 / 节点 / 订阅 / 域名 / 上下行` 维度拆分并附带占比列表。
  - 侧边栏底部常驻实时吞吐迷你折线图，支持收起 / 展开侧边栏（快捷键 `⌘\`）与浅色 / 深色主题跟随系统或手动切换。
- **节点倍率计费统计**：
  - 自动从节点名称解析倍率（例如 `2x`、`0.5倍`、`5倍消耗`），也可在「节点倍率」视图手动覆盖并重算历史统计。
  - 默认以 **计费消耗** 展示，可在支持切换的视图顶部一键切回 **实际流量**。
- **流量排行与导出**：支持按 `应用 / 域名 / 订阅 / 节点 / 规则 / 目标地址 / ASN / 类型` 查看 `1h / 24h / 7d / 30d` 排行，并支持一键导出 CSV。
- **活动连接洞察**：展示进程、域名、目标、规则、代理链、上传/下载与实时速率，支持搜索、排序、暂停刷新及点击展开/复制连接分组详情。

### 订阅每日签到
- 支持自动识别常见订阅面板（Base64 JSON 接口面板及 `/api/?action=login` 表单面板），也可手动填写自定义签到接口。
- 支持 **内置浏览器登录**（独立无痕 `WKWebView` 会话，可手动通过验证码，支持同站点添加多个不同账号不串号）与账号密码登录。
- 凭证与登录 Cookie 仅存储在 **macOS 登录钥匙串（Keychain）** 中，不落盘明文 JSON。
- 支持单账号「自动签到」开关：App 启动及手动刷新签到列表时自动检查并签到尚未签到的启用账号。

### 零依赖与本地隐私
- 后端仅使用 macOS 自带 `/usr/bin/python3` 与标准库（`sqlite3`、`http.server` 等），无需安装任何 `pip` 包。
- 前端为纯原生 HTML/CSS/JavaScript，无外部 CDN 请求。
- 所有流量统计数据保存在本地 SQLite 数据库，仅访问本机 Mihomo 控制接口及用户主动添加的签到站点。

## 快速开始

### 方式一：下载预编译 macOS App（推荐）

前往 [Releases](https://github.com/wv-ce/Clash-Verge-Moniter/releases) 下载最新的 `Clash-Verge-Monitor-*-macOS-universal.zip`（支持 Apple Silicon 与 Intel，要求 macOS 13.0+），解压后拖入 `应用程序` 或 `~/Applications` 即可运行。

> **首次打开提示「已损坏」或「无法验证开发者」？**
> 由于独立开源项目未使用付费 Apple Developer 证书签名，首次下载解压后可在终端执行以下命令移除系统隔离属性后再打开：
> ```bash
> xattr -cr "/Applications/Clash Verge Monitor.app"
> ```
> （若放在 `~/Applications`，请将路径替换为 `~/Applications/Clash Verge Monitor.app`。）

### 方式二：从源码构建 macOS App

需要 macOS 13.0+ 及 Xcode Command Line Tools（`xcode-select --install`）：

```bash
git clone https://github.com/wv-ce/Clash-Verge-Moniter.git
cd Clash-Verge-Moniter

# 编译当前架构并安装到 ~/Applications/Clash Verge Monitor.app
./app/build-app.sh

# 如需构建 Universal（arm64 + x86_64）版本：
./app/build-app.sh --universal

# 启动应用
open "$HOME/Applications/Clash Verge Monitor.app"
```

> 仓库已内置渲染好的 `app/AppIcon.icns`，默认构建**无需**安装 Google Chrome。仅在修改 `app/icon.svg` 并传递 `--rebuild-icon` 参数重新生成图标时需要本机安装 Google Chrome。

### 方式三：仅运行 Web 面板 / 后台服务

```bash
git clone https://github.com/wv-ce/Clash-Verge-Moniter.git
cd Clash-Verge-Moniter
./run.sh
```

启动后访问 `http://127.0.0.1:8787/`。

如需安装为 macOS 登录自动启动后台服务（LaunchAgent）：

```bash
# 安装并启动
./install-launch-agent.sh

# 查看日志
tail -f ~/Library/Logs/ClashVergeTrafficMonitor.log

# 卸载 LaunchAgent（保留历史数据库）
./uninstall-launch-agent.sh
```

## 环境变量配置

应用会自动探测 Clash Verge Rev 的默认配置目录、Unix Socket / External Controller 以及本地代理端口；如果你的环境使用了自定义路径或端口，可通过环境变量覆盖：

| 环境变量 | 说明 | 默认值 |
| --- | --- | --- |
| `CVTM_PORT` | 本地 Web 服务监听端口 | `8787` |
| `CVTM_INTERVAL` | 轮询 Mihomo `/connections` 间隔（秒） | `1.0` |
| `CVTM_VERGE_DIR` | Clash Verge 配置目录路径 | `~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev` |
| `CVTM_SOCKET` | 指定 Mihomo Unix Socket 路径 | 自动探测 |
| `CVTM_CONTROLLER` | 指定 Mihomo HTTP Controller 地址（如 `127.0.0.1:9097`） | 自动探测 |
| `CVTM_SECRET` | Mihomo External Controller Secret | 自动读取配置 |
| `CVTM_PROXY` | 订阅签到请求使用的本地代理地址 | 自动读取 Clash Verge `mixed-port` / `port`（回退 `http://127.0.0.1:7897`） |

## 数据存储与保留策略

所有本地数据均位于：

```text
~/Library/Application Support/ClashVergeTrafficMonitor/
├── traffic.db      # SQLite 流量统计与节点倍率数据库
└── checkin.json    # 订阅签到账号元数据（不含密码和 Cookie）
```

默认采样与聚合策略：
- 每 1 秒轮询 Mihomo `/connections`
- 每 5 秒写入一条全局采样，保留 **90 天**
- 每 1 分钟按多维度聚合写入，保留 **30 天**

## 本地 HTTP API

<details>
<summary>点击展开完整 API 列表</summary>

- `GET /api/health`：后端健康检查
- `GET /api/summary`：实时速率、今日/累计流量、直连/代理流量、活动连接数、当前订阅
- `GET /api/connections`：当前活动连接明细
- `GET /api/tops?range=1h|24h|7d|30d&flow=proxy|all|direct&metric=billed|raw`：多维度流量排行
- `GET /api/usage?range=today|24h|7d|30d&flow=proxy|all|direct&split=app|node|subscription|domain|direction&metric=billed|raw`：用量趋势与维度拆分数据
- `GET /api/history`：近期实时速率与历史采样
- `GET /api/multipliers`：已知节点及自动/手动倍率列表
- `POST /api/multipliers/save`：保存节点手动倍率并重算历史消耗
- `POST /api/multipliers/reset`：清除手动倍率，恢复自动解析
- `GET /api/checkin/accounts`：签到账号列表
- `POST /api/checkin/detect`：根据站点 URL 自动探测面板类型
- `POST /api/checkin/save`：保存/更新账号配置
- `POST /api/checkin/session`：保存内置浏览器登录后的 Cookie 会话
- `POST /api/checkin/status`：刷新今日签到状态并自动签到未签到的启用账号
- `POST /api/checkin/toggle`：切换账号自动签到开关
- `POST /api/checkin/run`：立即执行签到
- `POST /api/checkin/delete`：删除签到账号及对应钥匙串凭证
- `GET /api/export`：导出排行 CSV

</details>

## 许可证

本项目基于 [MIT License](LICENSE) 开源。
