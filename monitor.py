#!/usr/bin/env python3
"""
Clash Verge Traffic Monitor
A dependency-free companion collector + web dashboard for Clash Verge / Mihomo.

It reads Mihomo's local control API via its Unix socket (or HTTP controller),
tracks live connections and per-minute traffic dimensions, and stores history
in SQLite. The dashboard is served on http://127.0.0.1:8787 by default.
"""

import argparse
import csv
import datetime as dt
import glob
import http.client
import http.server
import io
import json
import mimetypes
import os
import re
import signal
import socket
import sqlite3
import sys
import threading
import time
import traceback
import urllib.parse

from checkin import CheckinManager, CheckinError

APP_DIR = os.path.expanduser("~/Library/Application Support/ClashVergeTrafficMonitor")
DB_PATH = os.path.join(APP_DIR, "traffic.db")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")
VERGE_DIR = os.path.expanduser(
    os.environ.get(
        "CVTM_VERGE_DIR",
        "~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev",
    )
)
VERGE_CONFIG = os.path.join(VERGE_DIR, "config.yaml")
VERGE_PROFILES_CONFIG = os.path.join(VERGE_DIR, "profiles.yaml")
VERGE_PROFILES_DIR = os.path.dirname(VERGE_PROFILES_CONFIG)
DEFAULT_PORT = int(os.environ.get("CVTM_PORT", "8787"))
POLL_INTERVAL = float(os.environ.get("CVTM_INTERVAL", "1.0"))
SAMPLE_BUCKET = 5
AGG_BUCKET = 60
SAMPLE_RETENTION_DAYS = 90
AGG_RETENTION_DAYS = 30

APP_HINTS = [
    (("wechat", "weixin", "xwechat"), "微信"),
    (("qqlive", "tenvideo"), "腾讯视频"),
    (("bilibili",), "哔哩哔哩"),
    (("youku",), "优酷"),
    (("douyin", "aweme"), "抖音"),
    (("deepseek",), "DeepSeek"),
    (("onedrive",), "OneDrive"),
    (("feishu", "lark"), "飞书"),
    (("baidunetdisk",), "百度网盘"),
    (("tencentmeeting", "wemeet"), "腾讯会议"),
    (("wpsoffice", "wps"), "WPS"),
    (("doubao", "volces"), "豆包"),
    (("qoder",), "Qoder"),
    (("codebuddy",), "CodeBuddy"),
    (("workbuddy",), "WorkBuddy"),
    (("tailscale",), "Tailscale"),
    (("easyconnect", "sangfor"), "EasyConnect"),
    (("chatgpt", "openai"), "ChatGPT"),
    (("claude", "anthropic"), "Claude"),
    (("gemini", "google"), "Google"),
    (("telegram",), "Telegram"),
    (("spotify",), "Spotify"),
    (("docker",), "Docker"),
    (("code helper", "visual studio code"), "VS Code"),
    (("intellij",), "IntelliJ IDEA"),
]

HOST_APP_HINTS = [
    (("weixin.qq.com", "wechat.com", "servicewechat.com"), "微信"),
    (("qqlive", "v.qq.com", "video.qq.com", "tenvideo", "qqvideo"), "腾讯视频"),
    (("bilibili.com", "bilivideo", "hdslb.com", "b23.tv"), "哔哩哔哩"),
    (("youku.com", "ykimg.com", "tudou.com"), "优酷"),
    (("douyin.com", "iesdouyin", "douyinvod", "douyinpic", "amemv.com"), "抖音"),
    (("deepseek.com", "deepseek.cn", "deepseek.ai"), "DeepSeek"),
    (("onedrive", "sharepoint.com", "1drv.ms", "svc.ms"), "OneDrive"),
    (("feishu.cn", "larkoffice.com", "larksuite.com"), "飞书"),
    (("pan.baidu.com", "baidupcs.com", "baidunetdisk"), "百度网盘"),
    (("meeting.tencent.com", "wemeet.qq.com", "voovmeeting"), "腾讯会议"),
    (("wps.cn", "kdocs.cn", "kingsoft.com"), "WPS"),
    (("doubao.com", "volces.com"), "豆包"),
    (("qoder.",), "Qoder"),
    (("codebuddy",), "CodeBuddy"),
    (("workbuddy",), "WorkBuddy"),
    (("tailscale", "ts.net"), "Tailscale"),
    (("sangfor",), "EasyConnect"),
    (("openai.com", "chatgpt.com", "oaistatic.com"), "ChatGPT"),
    (("anthropic.com", "claude.ai"), "Claude"),
    (("google.com", "googleapis.com", "gstatic.com", "youtube.com"), "Google"),
    (("qq.com",), "腾讯 / QQ"),
    (("tencent.com", "tencent.com.cn"), "腾讯"),
    (("baidu.com",), "百度"),
    (("github.com", "githubusercontent.com"), "GitHub"),
    (("docker.io", "docker.com"), "Docker"),
]


def now_ts():
    return int(time.time())


def local_day_start(ts=None):
    d = dt.datetime.fromtimestamp(ts or time.time()).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def safe_int(v, default=0):
    try:
        return int(v or 0)
    except Exception:
        return default


def norm_text(v):
    return str(v or "").strip()


def infer_app(conn):
    meta = conn.get("metadata") or {}
    path = norm_text(meta.get("processPath"))
    if path:
        m = re.search(r"/([^/]+)\.app(?:/|$)", path)
        if m:
            return m.group(1)
    proc = norm_text(meta.get("process"))
    low = (proc + " " + path).lower()
    for needles, label in APP_HINTS:
        if any(n in low for n in needles):
            return label
    if proc:
        return proc

    host = norm_text(meta.get("host") or meta.get("sniffHost")).lower()
    for needles, label in HOST_APP_HINTS:
        if any(n in host for n in needles):
            return label
    if host:
        return host.split(".")[0]
    return "未识别"


def infer_domain(conn):
    meta = conn.get("metadata") or {}
    host = norm_text(meta.get("host") or meta.get("sniffHost"))
    if host:
        return host
    ip = norm_text(meta.get("destinationIP"))
    port = norm_text(meta.get("destinationPort"))
    if ip:
        return f"{ip}:{port}" if port else ip
    return "未知"


def infer_proxy(conn):
    chains = conn.get("chains") or []
    if not chains:
        return "未知"
    return norm_text(chains[0]) or "未知"


def infer_rule(conn):
    p = norm_text(conn.get("rulePayload"))
    return p or norm_text(conn.get("rule")) or "未知"


def infer_destination(conn):
    meta = conn.get("metadata") or {}
    ip = norm_text(meta.get("destinationIP"))
    port = norm_text(meta.get("destinationPort"))
    if ip:
        return f"{ip}:{port}" if port else ip
    host = norm_text(meta.get("host") or meta.get("sniffHost"))
    if host:
        return f"{host}:{port}" if port else host
    return "未知"


def infer_inbound(conn):
    meta = conn.get("metadata") or {}
    return norm_text(meta.get("inboundName") or meta.get("type") or "未知")


SPECIAL_NON_PROXY_NODES = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "PASS-RULE"}

_MULT_CN_RE = re.compile(r"(?<![0-9.])(\d+(?:\.\d+)?)\s*倍(?:消耗|率|流量|计费)?")
_MULT_CN_PREFIX_RE = re.compile(r"倍率\s*[:：=×xX*]?\s*(\d+(?:\.\d+)?)")
_MULT_X_SUFFIX_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*[xX×](?![A-Za-z0-9])")
_MULT_X_PREFIX_RE = re.compile(r"(?<![A-Za-z0-9.])[xX×]\s*(\d+(?:\.\d+)?)(?![A-Za-z0-9.])")


def normalize_multiplier(value):
    try:
        v = float(value)
    except Exception:
        raise ValueError("倍率必须是数字")
    if v != v or v < 0.0 or v > 1000.0:
        raise ValueError("倍率必须在 0 到 1000 之间")
    return round(v, 4)


def parse_node_multiplier(node):
    """Extract billing multiplier from a proxy node name.

    Returns (multiplier, matched) where matched indicates whether the node name
    explicitly contained a multiplier pattern (e.g. "5倍消耗", "2x", "0.5倍").
    """
    name = norm_text(node)
    if not name or name.upper() in SPECIAL_NON_PROXY_NODES:
        return 1.0, False
    for pattern, max_val in (
        (_MULT_CN_RE, 1000.0),
        (_MULT_CN_PREFIX_RE, 1000.0),
        (_MULT_X_SUFFIX_RE, 100.0),
        (_MULT_X_PREFIX_RE, 100.0),
    ):
        m = pattern.search(name)
        if m:
            try:
                val = round(float(m.group(1)), 4)
                if 0.0 <= val <= max_val:
                    return val, True
            except Exception:
                pass
    return 1.0, False


def infer_route_type(conn, node, subscription):
    """Classify a connection as 直连 / 代理 / 阻断.

    Important: proxy node names may contain the word 直连 (for example
    "美国住宅·直连·5倍消耗"); those are still proxy nodes. Only an exact
    chain value DIRECT means direct traffic.
    """
    chains = [norm_text(x).upper() for x in (conn.get("chains") or [])]
    if any(c in ("REJECT", "REJECT-DROP") for c in chains):
        return "阻断"
    if chains and all(c in ("DIRECT", "PASS", "PASS-RULE") for c in chains):
        return "直连"
    if norm_text(node).upper() == "DIRECT" or subscription == "直连":
        return "直连"
    if not chains:
        return "未知"
    return "代理"


def parse_start_ts(start):
    s = norm_text(start)
    if not s:
        return None
    try:
        return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except Exception:
        return None


def make_connection_view(conn, up_rate=0.0, down_rate=0.0, now=None):
    meta = conn.get("metadata") or {}
    start_ts = parse_start_ts(conn.get("start"))
    now = now or time.time()
    up = safe_int(conn.get("upload"))
    down = safe_int(conn.get("download"))
    chains = conn.get("chains") or []
    return {
        "id": norm_text(conn.get("id")),
        "app": infer_app(conn),
        "process": norm_text(meta.get("process")),
        "process_path": norm_text(meta.get("processPath")),
        "host": norm_text(meta.get("host") or meta.get("sniffHost")),
        "domain": infer_domain(conn),
        "destination": infer_destination(conn),
        "destination_ip": norm_text(meta.get("destinationIP")),
        "destination_port": norm_text(meta.get("destinationPort")),
        "source": f'{norm_text(meta.get("sourceIP"))}:{norm_text(meta.get("sourcePort"))}'.rstrip(":"),
        "network": norm_text(meta.get("network") or "tcp"),
        "inbound": infer_inbound(conn),
        "rule": norm_text(conn.get("rule")),
        "rule_payload": norm_text(conn.get("rulePayload")),
        "chains": chains,
        "proxy": infer_proxy(conn),
        "chain_text": " → ".join(chains) if chains else "未知",
        "upload": up,
        "download": down,
        "total": up + down,
        "up_rate": max(0.0, float(up_rate or 0)),
        "down_rate": max(0.0, float(down_rate or 0)),
        "start": norm_text(conn.get("start")),
        "duration_sec": max(0, int(now - start_ts)) if start_ts else 0,
        "asn": norm_text(meta.get("destinationIPASN")),
        "geo": norm_text(meta.get("destinationGeoIP")),
        "dns_mode": norm_text(meta.get("dnsMode")),
        "remote_destination": norm_text(meta.get("remoteDestination")),
    }


def aggregate_dimensions(conn, app, domain, destination, proxy, rule, node, subscription, route_type):
    meta = conn.get("metadata") or {}
    return {
        "app": app,
        "domain": domain,
        "destination": destination,
        "proxy": proxy,
        "node": node,
        "subscription": subscription,
        "route": route_type,
        "rule": rule,
        "network": norm_text(meta.get("network") or "tcp"),
        "inbound": infer_inbound(conn),
        "asn": norm_text(meta.get("destinationIPASN")) or "未知",
    }


class SubscriptionRegistry:
    """Map Mihomo node names to Clash Verge subscriptions by reading profile files."""

    def __init__(self):
        self.lock = threading.RLock()
        self.last_refresh = 0.0
        self.current_uid = ""
        self.current_subscription = ""
        self.subscriptions = []
        self.node_to_subs = {}
        self.current_nodes = set()

    @staticmethod
    def _scalar(value):
        v = norm_text(value)
        if v in ("", "null", "~"):
            return ""
        if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
            v = v[1:-1]
        return v

    def _parse_items(self):
        items = []
        current = ""
        item = None
        in_items = False
        if not os.path.exists(VERGE_PROFILES_CONFIG):
            return current, items
        try:
            with open(VERGE_PROFILES_CONFIG, "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("current:"):
                        current = self._scalar(line.split(":", 1)[1])
                        continue
                    if line.startswith("items:"):
                        in_items = True
                        continue
                    if not in_items:
                        continue
                    m = re.match(r"^- uid:\s*(.*)$", line)
                    if m:
                        item = {"uid": self._scalar(m.group(1))}
                        items.append(item)
                        continue
                    if item is not None:
                        m = re.match(r"^  ([A-Za-z_][\w-]*):\s*(.*)$", line)
                        if m and m.group(1) in ("type", "name", "file", "url"):
                            item[m.group(1)] = self._scalar(m.group(2))
        except Exception:
            pass
        return current, items

    @staticmethod
    def _parse_node_names(path):
        names = []
        if not path or not os.path.exists(path):
            return names
        in_proxies = False
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("proxies:"):
                        in_proxies = True
                        continue
                    if in_proxies:
                        if line and not line.startswith((" ", "-", "#")):
                            in_proxies = False
                            continue
                        m = re.match(r"^\s*- name:\s*(.+?)\s*$", line)
                        if m:
                            name = SubscriptionRegistry._scalar(m.group(1))
                            if name:
                                names.append(name)
        except Exception:
            pass
        return names

    def refresh(self, force=False, now=None):
        now = time.time() if now is None else now
        with self.lock:
            if not force and now - self.last_refresh < 30:
                return
            current_uid, items = self._parse_items()
            node_to_subs = {}
            subscriptions = []
            current_nodes = set()
            current_sub = ""
            for item in items:
                if item.get("type") != "remote":
                    continue
                name = item.get("name") or item.get("uid") or "未命名订阅"
                subscriptions.append({"uid": item.get("uid", ""), "name": name, "file": item.get("file", "")})
                file_name = item.get("file", "")
                path = os.path.join(VERGE_PROFILES_DIR, "profiles", file_name) if file_name else ""
                nodes = self._parse_node_names(path)
                if item.get("uid") == current_uid:
                    current_sub = name
                    current_nodes = set(nodes)
                for node in nodes:
                    node_to_subs.setdefault(node, [])
                    if name not in node_to_subs[node]:
                        node_to_subs[node].append(name)
            self.current_uid = current_uid
            self.current_subscription = current_sub
            self.subscriptions = subscriptions
            self.node_to_subs = node_to_subs
            self.current_nodes = current_nodes
            self.last_refresh = now

    def subscription_for_node(self, node):
        node = norm_text(node)
        if not node:
            return "未知订阅"
        upper = node.upper()
        if upper in ("DIRECT", "REJECT", "REJECT-DROP", "PASS", "PASS-RULE"):
            return "直连"
        with self.lock:
            subs = self.node_to_subs.get(node) or []
            if self.current_subscription and self.current_subscription in subs:
                return self.current_subscription
            if len(subs) == 1:
                return subs[0]
            if len(subs) > 1:
                return "多个订阅"
        return "未知订阅"

    def subscription_for_connection(self, conn):
        chains = conn.get("chains") or []
        for chain in chains:
            sub = self.subscription_for_node(chain)
            if sub not in ("未知订阅", "直连"):
                return sub
        for chain in chains:
            if norm_text(chain).upper() in ("DIRECT", "REJECT", "REJECT-DROP"):
                return "直连"
        return "未知订阅"

    def snapshot(self):
        with self.lock:
            return {
                "current_uid": self.current_uid,
                "current_subscription": self.current_subscription,
                "subscriptions": list(self.subscriptions),
                "node_count": len(self.node_to_subs),
            }

    def all_nodes(self):
        with self.lock:
            out = {}
            for node, subs in self.node_to_subs.items():
                if self.current_subscription and self.current_subscription in subs:
                    out[node] = self.current_subscription
                elif len(subs) == 1:
                    out[node] = subs[0]
                elif len(subs) > 1:
                    out[node] = "多个订阅"
                else:
                    out[node] = "未知订阅"
            return out


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, unix_path, timeout=5):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = unix_path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.unix_path)


class MihomoClient:
    def __init__(self, socket_path=None, controller=None, secret=None):
        self.socket_path = socket_path
        self.controller = controller
        self.secret = secret or ""

    @classmethod
    def discover(cls):
        env_socket = norm_text(os.environ.get("CVTM_SOCKET"))
        env_controller = norm_text(os.environ.get("CVTM_CONTROLLER"))
        env_secret = norm_text(os.environ.get("CVTM_SECRET"))
        if env_socket and os.path.exists(env_socket):
            return cls(socket_path=env_socket, controller=env_controller or None, secret=env_secret)
        if env_controller:
            return cls(socket_path=None, controller=env_controller, secret=env_secret)

        uid = os.getuid()
        sockets = [
            f"/var/run/clash-verge-service/users/{uid}/verge-mihomo.sock",
            "/var/run/clash-verge-service/verge-mihomo.sock",
        ]
        sockets.extend(glob.glob("/var/run/clash-verge-service/users/*/verge-mihomo.sock"))
        sockets.extend(glob.glob("/var/folders/*/*/T/verge-mihomo.sock"))

        controller = None
        secret = env_secret
        try:
            if os.path.exists(VERGE_CONFIG):
                with open(VERGE_CONFIG, "r", encoding="utf-8") as f:
                    for line in f:
                        s = line.strip()
                        if s.startswith("external-controller-unix:"):
                            p = s.split(":", 1)[1].strip().strip("'\"")
                            if p:
                                sockets.insert(0, p)
                        elif s.startswith("external-controller:"):
                            p = s.split(":", 1)[1].strip().strip("'\"")
                            if p and p not in ("''", '""'):
                                controller = p
                        elif s.startswith("secret:") and not secret:
                            secret = s.split(":", 1)[1].strip().strip("'\"")
        except Exception:
            pass

        for path in sockets:
            if path and os.path.exists(path):
                return cls(socket_path=path, controller=controller, secret=secret)
        if controller:
            return cls(socket_path=None, controller=controller, secret=secret)
        return cls(socket_path=None, controller=None, secret=secret)

    def _connection(self, timeout=5):
        if self.socket_path:
            return UnixHTTPConnection(self.socket_path, timeout=timeout), "/"
        if not self.controller:
            raise RuntimeError("未找到 Mihomo 控制接口")
        hostport = self.controller
        if hostport.startswith("http://"):
            hostport = hostport[7:]
        elif hostport.startswith("https://"):
            hostport = hostport[8:]
        if ":" in hostport:
            host, port = hostport.rsplit(":", 1)
            port = int(port)
        else:
            host, port = hostport, 9090
        return http.client.HTTPConnection(host, port, timeout=timeout), ""

    def request(self, method, path, timeout=5):
        conn, _ = self._connection(timeout=timeout)
        headers = {"Accept": "application/json"}
        if self.secret:
            headers["Authorization"] = f"Bearer {self.secret}"
        try:
            conn.request(method, path, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            if resp.status < 200 or resp.status >= 300:
                raise RuntimeError(f"Mihomo API {path} -> HTTP {resp.status}")
            return data
        finally:
            conn.close()

    def get_json(self, path, timeout=5):
        data = self.request("GET", path, timeout=timeout)
        return json.loads(data.decode("utf-8"))


class Store:
    def __init__(self, path):
        self.path = path
        self.write_lock = threading.RLock()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.writer = sqlite3.connect(path, timeout=5, check_same_thread=False)
        self.writer.execute("PRAGMA journal_mode=WAL")
        self.writer.execute("PRAGMA synchronous=NORMAL")
        self.writer.executescript(
            """
            CREATE TABLE IF NOT EXISTS samples (
                ts INTEGER PRIMARY KEY,
                delta_up INTEGER NOT NULL,
                delta_down INTEGER NOT NULL,
                avg_up_rate REAL NOT NULL,
                avg_down_rate REAL NOT NULL,
                active_connections INTEGER NOT NULL,
                memory INTEGER NOT NULL,
                core_up_total INTEGER NOT NULL,
                core_down_total INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS traffic_agg (
                bucket INTEGER NOT NULL,
                dimension TEXT NOT NULL,
                key TEXT NOT NULL,
                upload INTEGER NOT NULL DEFAULT 0,
                download INTEGER NOT NULL DEFAULT 0,
                connections INTEGER NOT NULL DEFAULT 0,
                billed_upload INTEGER NOT NULL DEFAULT 0,
                billed_download INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (bucket, dimension, key)
            );
            CREATE INDEX IF NOT EXISTS idx_traffic_agg_dim_bucket
                ON traffic_agg(dimension, bucket);
            CREATE TABLE IF NOT EXISTS traffic_agg_routed (
                bucket INTEGER NOT NULL,
                route TEXT NOT NULL,
                dimension TEXT NOT NULL,
                key TEXT NOT NULL,
                upload INTEGER NOT NULL DEFAULT 0,
                download INTEGER NOT NULL DEFAULT 0,
                connections INTEGER NOT NULL DEFAULT 0,
                billed_upload INTEGER NOT NULL DEFAULT 0,
                billed_download INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (bucket, route, dimension, key)
            );
            CREATE INDEX IF NOT EXISTS idx_traffic_agg_routed_lookup
                ON traffic_agg_routed(route, dimension, bucket);
            CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts);
            CREATE TABLE IF NOT EXISTS node_multipliers (
                node TEXT PRIMARY KEY,
                multiplier REAL NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        self.writer.commit()
        self._migrate_billed_columns()

    def _table_columns(self, table):
        rows = self.writer.execute(f"PRAGMA table_info({table})").fetchall()
        return {r[1] for r in rows}

    def _migrate_billed_columns(self):
        with self.write_lock:
            for table in ("traffic_agg", "traffic_agg_routed"):
                cols = self._table_columns(table)
                if "billed_upload" not in cols:
                    self.writer.execute(f"ALTER TABLE {table} ADD COLUMN billed_upload INTEGER NOT NULL DEFAULT 0")
                if "billed_download" not in cols:
                    self.writer.execute(f"ALTER TABLE {table} ADD COLUMN billed_download INTEGER NOT NULL DEFAULT 0")
            self.writer.commit()

            row = self.writer.execute("SELECT value FROM meta WHERE key='billed_migrated_v1'").fetchone()
            if row and row[0] == "1":
                return

            # Backfill existing raw values as default 1x billed values.
            self.writer.execute(
                """UPDATE traffic_agg
                   SET billed_upload = upload, billed_download = download
                   WHERE billed_upload = 0 AND billed_download = 0 AND (upload != 0 OR download != 0)"""
            )
            self.writer.execute(
                """UPDATE traffic_agg_routed
                   SET billed_upload = upload, billed_download = download
                   WHERE billed_upload = 0 AND billed_download = 0 AND (upload != 0 OR download != 0)"""
            )

            manual = {
                r[0]: float(r[1])
                for r in self.writer.execute("SELECT node, multiplier FROM node_multipliers").fetchall()
            }
            node_rows = self.writer.execute(
                "SELECT DISTINCT key FROM traffic_agg WHERE dimension='node'"
            ).fetchall()
            for (node,) in node_rows:
                node_name = norm_text(node)
                if not node_name or node_name.upper() in SPECIAL_NON_PROXY_NODES:
                    continue
                if node_name in manual:
                    mult = manual[node_name]
                else:
                    mult, _ = parse_node_multiplier(node_name)
                if abs(mult - 1.0) > 1e-9:
                    self.writer.execute(
                        """UPDATE traffic_agg
                           SET billed_upload = CAST(ROUND(upload * ?) AS INTEGER),
                               billed_download = CAST(ROUND(download * ?) AS INTEGER)
                           WHERE dimension='node' AND key=?""",
                        (mult, mult, node),
                    )
                    self.writer.execute(
                        """UPDATE traffic_agg_routed
                           SET billed_upload = CAST(ROUND(upload * ?) AS INTEGER),
                               billed_download = CAST(ROUND(download * ?) AS INTEGER)
                           WHERE route='代理' AND dimension='node' AND key=?""",
                        (mult, mult, node),
                    )

            # Recompute proxy route billed totals per bucket from per-node billed totals.
            self._recompute_proxy_route_billed_locked()
            self.writer.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('billed_migrated_v1', '1')"
            )
            self.writer.commit()

    def _recompute_proxy_route_billed_locked(self, node=None):
        if node is not None:
            bucket_filter = """
                AND bucket IN (
                    SELECT DISTINCT bucket FROM traffic_agg_routed
                    WHERE route='代理' AND dimension='node' AND key=?
                )
            """
            params = (node,)
        else:
            bucket_filter = """
                AND bucket IN (
                    SELECT DISTINCT bucket FROM traffic_agg_routed
                    WHERE route='代理' AND dimension='node'
                )
            """
            params = ()

        self.writer.execute(
            f"""UPDATE traffic_agg
                SET billed_upload = COALESCE((
                        SELECT SUM(billed_upload) FROM traffic_agg_routed
                        WHERE route='代理' AND dimension='node' AND bucket=traffic_agg.bucket
                    ), billed_upload),
                    billed_download = COALESCE((
                        SELECT SUM(billed_download) FROM traffic_agg_routed
                        WHERE route='代理' AND dimension='node' AND bucket=traffic_agg.bucket
                    ), billed_download)
                WHERE dimension='route' AND key='代理' {bucket_filter}""",
            params,
        )
        self.writer.execute(
            f"""UPDATE traffic_agg_routed
                SET billed_upload = COALESCE((
                        SELECT SUM(billed_upload) FROM traffic_agg_routed AS n
                        WHERE n.route='代理' AND n.dimension='node' AND n.bucket=traffic_agg_routed.bucket
                    ), billed_upload),
                    billed_download = COALESCE((
                        SELECT SUM(billed_download) FROM traffic_agg_routed AS n
                        WHERE n.route='代理' AND n.dimension='node' AND n.bucket=traffic_agg_routed.bucket
                    ), billed_download)
                WHERE route='代理' AND dimension='route' AND key='代理' {bucket_filter}""",
            params,
        )

    def get_node_multipliers(self):
        conn = self.read_connection()
        try:
            rows = conn.execute("SELECT node, multiplier FROM node_multipliers").fetchall()
            return {r["node"]: float(r["multiplier"]) for r in rows}
        finally:
            conn.close()

    def set_node_multiplier(self, node, multiplier):
        node = norm_text(node)
        if not node:
            raise ValueError("节点名称不能为空")
        if node.upper() in SPECIAL_NON_PROXY_NODES:
            raise ValueError("直连或阻断规则不能修改倍率")
        mult = normalize_multiplier(multiplier)
        ts = now_ts()
        with self.write_lock:
            self.writer.execute(
                """INSERT INTO node_multipliers (node, multiplier, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(node) DO UPDATE SET
                     multiplier=excluded.multiplier,
                     updated_at=excluded.updated_at""",
                (node, mult, ts),
            )
            self._apply_node_multiplier_to_history_locked(node, mult)
            self.writer.commit()
        return mult

    def delete_node_multiplier(self, node):
        node = norm_text(node)
        if not node:
            raise ValueError("节点名称不能为空")
        auto_mult, _ = parse_node_multiplier(node)
        with self.write_lock:
            self.writer.execute("DELETE FROM node_multipliers WHERE node=?", (node,))
            self._apply_node_multiplier_to_history_locked(node, auto_mult)
            self.writer.commit()
        return auto_mult

    def _apply_node_multiplier_to_history_locked(self, node, mult):
        self.writer.execute(
            """UPDATE traffic_agg
               SET billed_upload = CAST(ROUND(upload * ?) AS INTEGER),
                   billed_download = CAST(ROUND(download * ?) AS INTEGER)
               WHERE dimension='node' AND key=?""",
            (mult, mult, node),
        )
        self.writer.execute(
            """UPDATE traffic_agg_routed
               SET billed_upload = CAST(ROUND(upload * ?) AS INTEGER),
                   billed_download = CAST(ROUND(download * ?) AS INTEGER)
               WHERE route='代理' AND dimension='node' AND key=?""",
            (mult, mult, node),
        )
        self._recompute_proxy_route_billed_locked(node=node)

    def node_usage_totals(self):
        conn = self.read_connection()
        try:
            rows = conn.execute(
                """SELECT key,
                          SUM(upload) up, SUM(download) down,
                          SUM(billed_upload) billed_up, SUM(billed_download) billed_down
                   FROM traffic_agg_routed
                   WHERE route='代理' AND dimension='node'
                   GROUP BY key"""
            ).fetchall()
            return {
                r["key"]: {
                    "raw_total": int((r["up"] or 0) + (r["down"] or 0)),
                    "billed_total": int((r["billed_up"] or 0) + (r["billed_down"] or 0)),
                }
                for r in rows
                if r["key"]
            }
        finally:
            conn.close()

    def close(self):
        with self.write_lock:
            try:
                self.writer.commit()
                self.writer.close()
            except Exception:
                pass

    def add_sample(self, ts, delta_up, delta_down, avg_up_rate, avg_down_rate,
                   active_connections, memory, core_up_total, core_down_total):
        with self.write_lock:
            self.writer.execute(
                """INSERT INTO samples
                   (ts, delta_up, delta_down, avg_up_rate, avg_down_rate,
                    active_connections, memory, core_up_total, core_down_total)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(ts) DO UPDATE SET
                     delta_up=delta_up+excluded.delta_up,
                     delta_down=delta_down+excluded.delta_down,
                     avg_up_rate=excluded.avg_up_rate,
                     avg_down_rate=excluded.avg_down_rate,
                     active_connections=excluded.active_connections,
                     memory=excluded.memory,
                     core_up_total=excluded.core_up_total,
                     core_down_total=excluded.core_down_total""",
                (ts, int(delta_up), int(delta_down), float(avg_up_rate), float(avg_down_rate),
                 int(active_connections), int(memory), int(core_up_total), int(core_down_total)),
            )
            self.writer.commit()

    def add_aggregates(self, rows):
        if not rows:
            return
        with self.write_lock:
            self.writer.executemany(
                """INSERT INTO traffic_agg
                   (bucket, dimension, key, upload, download, connections, billed_upload, billed_download)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(bucket, dimension, key) DO UPDATE SET
                     upload=upload+excluded.upload,
                     download=download+excluded.download,
                     connections=connections+excluded.connections,
                     billed_upload=billed_upload+excluded.billed_upload,
                     billed_download=billed_download+excluded.billed_download""",
                rows,
            )
            self.writer.commit()

    def add_aggregates_routed(self, rows):
        if not rows:
            return
        with self.write_lock:
            self.writer.executemany(
                """INSERT INTO traffic_agg_routed
                   (bucket, route, dimension, key, upload, download, connections, billed_upload, billed_download)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(bucket, route, dimension, key) DO UPDATE SET
                     upload=upload+excluded.upload,
                     download=download+excluded.download,
                     connections=connections+excluded.connections,
                     billed_upload=billed_upload+excluded.billed_upload,
                     billed_download=billed_download+excluded.billed_download""",
                rows,
            )
            self.writer.commit()

    def cleanup(self, now):
        sample_cutoff = now - SAMPLE_RETENTION_DAYS * 86400
        agg_cutoff = now - AGG_RETENTION_DAYS * 86400
        with self.write_lock:
            self.writer.execute("DELETE FROM samples WHERE ts < ?", (sample_cutoff,))
            self.writer.execute("DELETE FROM traffic_agg WHERE bucket < ?", (agg_cutoff,))
            self.writer.execute("DELETE FROM traffic_agg_routed WHERE bucket < ?", (agg_cutoff,))
            self.writer.commit()

    def read_connection(self):
        uri = f"file:{self.path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=3)
        conn.row_factory = sqlite3.Row
        return conn

    def period_totals(self, since_ts):
        conn = self.read_connection()
        try:
            row = conn.execute(
                "SELECT COALESCE(SUM(delta_up),0) up, COALESCE(SUM(delta_down),0) down FROM samples WHERE ts>=?",
                (since_ts,),
            ).fetchone()
            return {"up": int(row["up"]), "down": int(row["down"])}
        finally:
            conn.close()

    def history(self, since_ts, bucket):
        bucket = max(1, int(bucket))
        conn = self.read_connection()
        try:
            rows = conn.execute(
                """SELECT (ts / ?) * ? AS bucket_ts,
                          SUM(delta_up) up, SUM(delta_down) down,
                          AVG(avg_up_rate) up_rate, AVG(avg_down_rate) down_rate,
                          MAX(active_connections) active_connections
                   FROM samples WHERE ts>=?
                   GROUP BY bucket_ts ORDER BY bucket_ts""",
                (bucket, bucket, since_ts),
            ).fetchall()
            return [
                {
                    "ts": int(r["bucket_ts"]),
                    "up": int(r["up"] or 0),
                    "down": int(r["down"] or 0),
                    "up_rate": float(r["up_rate"] or 0),
                    "down_rate": float(r["down_rate"] or 0),
                    "active_connections": int(r["active_connections"] or 0),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def hourly(self, hours=24, now=None, flow="all"):
        """Return local-hour buckets, including empty hours, for the last N hours.

        flow="all" uses exact global samples; flow="proxy"/"direct" uses the
        route dimension so only that traffic class is included.
        """
        hours = max(1, min(24 * 365, int(hours)))
        flow = flow if flow in ("all", "proxy", "direct") else "all"
        now = int(now or time.time())
        end_hour = (now // 3600) * 3600
        start_hour = end_hour - (hours - 1) * 3600
        conn = self.read_connection()
        proxy_delta_by_hour = {}
        try:
            if flow == "all":
                rows = conn.execute(
                    """SELECT (ts / 3600) * 3600 AS hour_ts,
                              SUM(delta_up) up, SUM(delta_down) down,
                              MAX(active_connections) active_connections
                       FROM samples WHERE ts>=?
                       GROUP BY hour_ts ORDER BY hour_ts""",
                    (start_hour,),
                ).fetchall()
                by_hour = {int(r["hour_ts"]): r for r in rows}
                prows = conn.execute(
                    """SELECT (bucket / 3600) * 3600 AS hour_ts,
                              SUM(upload) up, SUM(download) down,
                              SUM(billed_upload) billed_up, SUM(billed_download) billed_down
                       FROM traffic_agg
                       WHERE dimension='route' AND key='代理' AND bucket>=?
                       GROUP BY hour_ts""",
                    (start_hour,),
                ).fetchall()
                proxy_delta_by_hour = {
                    int(r["hour_ts"]): (
                        int(r["billed_up"] or 0) - int(r["up"] or 0),
                        int(r["billed_down"] or 0) - int(r["down"] or 0),
                    )
                    for r in prows
                }
            else:
                route_key = "代理" if flow == "proxy" else "直连"
                rows = conn.execute(
                    """SELECT (bucket / 3600) * 3600 AS hour_ts,
                              SUM(upload) up, SUM(download) down,
                              SUM(billed_upload) billed_up, SUM(billed_download) billed_down,
                              SUM(connections) connections
                       FROM traffic_agg
                       WHERE dimension='route' AND key=? AND bucket>=?
                       GROUP BY hour_ts ORDER BY hour_ts""",
                    (route_key, start_hour),
                ).fetchall()
                by_hour = {int(r["hour_ts"]): r for r in rows}
        finally:
            conn.close()
        result = []
        for ts in range(start_hour, end_hour + 3600, 3600):
            r = by_hour.get(ts)
            up = int(r["up"] or 0) if r else 0
            down = int(r["down"] or 0) if r else 0
            if r is None:
                billed_up = 0
                billed_down = 0
                connections = 0
            elif flow == "all":
                du, dd = proxy_delta_by_hour.get(ts, (0, 0))
                billed_up = max(0, up + du)
                billed_down = max(0, down + dd)
                connections = int(r["active_connections"] or 0)
            else:
                billed_up = int(r["billed_up"] or 0)
                billed_down = int(r["billed_down"] or 0)
                connections = int(r["connections"] or 0)
            result.append({
                "ts": ts,
                "label": dt.datetime.fromtimestamp(ts).strftime("%H:00"),
                "date": dt.datetime.fromtimestamp(ts).strftime("%m-%d"),
                "up": up,
                "down": down,
                "total": up + down,
                "billed_up": billed_up,
                "billed_down": billed_down,
                "billed_total": billed_up + billed_down,
                "active_connections": connections,
                "connections": connections,
                "flow": flow,
            })
        return result

    def daily(self, days=7, now=None, flow="all"):
        """Return local-day buckets, including empty days, for the last N days."""
        days = max(1, min(366, int(days)))
        flow = flow if flow in ("all", "proxy", "direct") else "all"
        now_dt = dt.datetime.fromtimestamp(now or time.time())
        today = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        start_day = today - dt.timedelta(days=days - 1)
        start_ts = int(start_day.timestamp())
        conn = self.read_connection()
        proxy_delta_by_day = {}
        try:
            if flow == "all":
                rows = conn.execute(
                    """SELECT date(ts, 'unixepoch', 'localtime') day_key,
                              SUM(delta_up) up, SUM(delta_down) down,
                              MAX(active_connections) active_connections
                       FROM samples WHERE ts>=?
                       GROUP BY day_key ORDER BY day_key""",
                    (start_ts,),
                ).fetchall()
                by_day = {r["day_key"]: r for r in rows}
                prows = conn.execute(
                    """SELECT date(bucket, 'unixepoch', 'localtime') day_key,
                              SUM(upload) up, SUM(download) down,
                              SUM(billed_upload) billed_up, SUM(billed_download) billed_down
                       FROM traffic_agg
                       WHERE dimension='route' AND key='代理' AND bucket>=?
                       GROUP BY day_key""",
                    (start_ts,),
                ).fetchall()
                proxy_delta_by_day = {
                    r["day_key"]: (
                        int(r["billed_up"] or 0) - int(r["up"] or 0),
                        int(r["billed_down"] or 0) - int(r["down"] or 0),
                    )
                    for r in prows
                }
            else:
                route_key = "代理" if flow == "proxy" else "直连"
                rows = conn.execute(
                    """SELECT date(bucket, 'unixepoch', 'localtime') day_key,
                              SUM(upload) up, SUM(download) down,
                              SUM(billed_upload) billed_up, SUM(billed_download) billed_down,
                              SUM(connections) connections
                       FROM traffic_agg
                       WHERE dimension='route' AND key=? AND bucket>=?
                       GROUP BY day_key ORDER BY day_key""",
                    (route_key, start_ts),
                ).fetchall()
                by_day = {r["day_key"]: r for r in rows}
        finally:
            conn.close()
        weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        result = []
        for offset in range(days):
            day = start_day + dt.timedelta(days=offset)
            key = day.strftime("%Y-%m-%d")
            r = by_day.get(key)
            up = int(r["up"] or 0) if r else 0
            down = int(r["down"] or 0) if r else 0
            if r is None:
                billed_up = 0
                billed_down = 0
                connections = 0
            elif flow == "all":
                du, dd = proxy_delta_by_day.get(key, (0, 0))
                billed_up = max(0, up + du)
                billed_down = max(0, down + dd)
                connections = int(r["active_connections"] or 0)
            else:
                billed_up = int(r["billed_up"] or 0)
                billed_down = int(r["billed_down"] or 0)
                connections = int(r["connections"] or 0)
            result.append({
                "ts": int(day.timestamp()),
                "label": day.strftime("%m-%d"),
                "date": key,
                "weekday": weekdays[day.weekday()],
                "up": up,
                "down": down,
                "total": up + down,
                "billed_up": billed_up,
                "billed_down": billed_down,
                "billed_total": billed_up + billed_down,
                "active_connections": connections,
                "connections": connections,
                "flow": flow,
            })
        return result

    def key_totals(self, dimension, since_ts):
        conn = self.read_connection()
        try:
            rows = conn.execute(
                """SELECT key,
                          SUM(upload) up, SUM(download) down,
                          SUM(billed_upload) billed_up, SUM(billed_download) billed_down
                   FROM traffic_agg WHERE dimension=? AND bucket>=?
                   GROUP BY key""",
                (dimension, int(since_ts)),
            ).fetchall()
            return {
                (r["key"] or "未知"): {
                    "up": int(r["up"] or 0),
                    "down": int(r["down"] or 0),
                    "billed_up": int(r["billed_up"] or 0),
                    "billed_down": int(r["billed_down"] or 0),
                }
                for r in rows
            }
        finally:
            conn.close()

    def top(self, dimension, since_ts, limit=20, metric="billed"):
        order_expr = "(SUM(billed_upload)+SUM(billed_download))" if metric == "billed" else "(SUM(upload)+SUM(download))"
        conn = self.read_connection()
        try:
            rows = conn.execute(
                f"""SELECT key,
                           SUM(upload) up, SUM(download) down,
                           SUM(billed_upload) billed_up, SUM(billed_download) billed_down,
                           SUM(connections) conns
                    FROM traffic_agg WHERE dimension=? AND bucket>=?
                    GROUP BY key ORDER BY {order_expr} DESC LIMIT ?""",
                (dimension, since_ts, int(limit)),
            ).fetchall()
            return [
                {
                    "key": r["key"] or "未知",
                    "up": int(r["up"] or 0),
                    "down": int(r["down"] or 0),
                    "total": int((r["up"] or 0) + (r["down"] or 0)),
                    "billed_up": int(r["billed_up"] or 0),
                    "billed_down": int(r["billed_down"] or 0),
                    "billed_total": int((r["billed_up"] or 0) + (r["billed_down"] or 0)),
                    "connections": int(r["conns"] or 0),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def top_routed(self, dimension, route, since_ts, limit=20, metric="billed"):
        if route not in ("proxy", "direct"):
            return self.top(dimension, since_ts, limit, metric=metric)
        route_key = "代理" if route == "proxy" else "直连"
        order_expr = "(SUM(billed_upload)+SUM(billed_download))" if metric == "billed" else "(SUM(upload)+SUM(download))"
        conn = self.read_connection()
        try:
            rows = conn.execute(
                f"""SELECT key,
                           SUM(upload) up, SUM(download) down,
                           SUM(billed_upload) billed_up, SUM(billed_download) billed_down,
                           SUM(connections) conns
                    FROM traffic_agg_routed
                    WHERE route=? AND dimension=? AND bucket>=?
                    GROUP BY key ORDER BY {order_expr} DESC LIMIT ?""",
                (route_key, dimension, int(since_ts), int(limit)),
            ).fetchall()
            return [
                {
                    "key": r["key"] or "未知",
                    "up": int(r["up"] or 0),
                    "down": int(r["down"] or 0),
                    "total": int((r["up"] or 0) + (r["down"] or 0)),
                    "billed_up": int(r["billed_up"] or 0),
                    "billed_down": int(r["billed_down"] or 0),
                    "billed_total": int((r["billed_up"] or 0) + (r["billed_down"] or 0)),
                    "connections": int(r["conns"] or 0),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def hourly_today(self, now=None, flow="all"):
        """Return 24 local-hour buckets (00:00-23:00) for the current local day."""
        flow = flow if flow in ("all", "proxy", "direct") else "all"
        now = int(now or time.time())
        day_start = local_day_start(now)
        day_end = day_start + 86400
        conn = self.read_connection()
        proxy_delta_by_hour = {}
        try:
            if flow == "all":
                rows = conn.execute(
                    """SELECT (ts / 3600) * 3600 AS hour_ts,
                              SUM(delta_up) up, SUM(delta_down) down,
                              MAX(active_connections) active_connections
                       FROM samples WHERE ts>=? AND ts<?
                       GROUP BY hour_ts ORDER BY hour_ts""",
                    (day_start, day_end),
                ).fetchall()
                by_hour = {int(r["hour_ts"]): r for r in rows}
                prows = conn.execute(
                    """SELECT (bucket / 3600) * 3600 AS hour_ts,
                              SUM(upload) up, SUM(download) down,
                              SUM(billed_upload) billed_up, SUM(billed_download) billed_down
                       FROM traffic_agg
                       WHERE dimension='route' AND key='代理' AND bucket>=? AND bucket<?
                       GROUP BY hour_ts""",
                    (day_start, day_end),
                ).fetchall()
                proxy_delta_by_hour = {
                    int(r["hour_ts"]): (
                        int(r["billed_up"] or 0) - int(r["up"] or 0),
                        int(r["billed_down"] or 0) - int(r["down"] or 0),
                    )
                    for r in prows
                }
            else:
                route_key = "代理" if flow == "proxy" else "直连"
                rows = conn.execute(
                    """SELECT (bucket / 3600) * 3600 AS hour_ts,
                              SUM(upload) up, SUM(download) down,
                              SUM(billed_upload) billed_up, SUM(billed_download) billed_down,
                              SUM(connections) connections
                       FROM traffic_agg
                       WHERE dimension='route' AND key=? AND bucket>=? AND bucket<?
                       GROUP BY hour_ts ORDER BY hour_ts""",
                    (route_key, day_start, day_end),
                ).fetchall()
                by_hour = {int(r["hour_ts"]): r for r in rows}
        finally:
            conn.close()
        result = []
        for offset in range(24):
            ts = day_start + offset * 3600
            r = by_hour.get(ts)
            up = int(r["up"] or 0) if r else 0
            down = int(r["down"] or 0) if r else 0
            if r is None:
                billed_up = 0
                billed_down = 0
                connections = 0
            elif flow == "all":
                du, dd = proxy_delta_by_hour.get(ts, (0, 0))
                billed_up = max(0, up + du)
                billed_down = max(0, down + dd)
                connections = int(r["active_connections"] or 0)
            else:
                billed_up = int(r["billed_up"] or 0)
                billed_down = int(r["billed_down"] or 0)
                connections = int(r["connections"] or 0)
            d = dt.datetime.fromtimestamp(ts)
            result.append({
                "ts": ts,
                "label": d.strftime("%H:00"),
                "date": d.strftime("%m-%d"),
                "up": up,
                "down": down,
                "total": up + down,
                "billed_up": billed_up,
                "billed_down": billed_down,
                "billed_total": billed_up + billed_down,
                "active_connections": connections,
                "connections": connections,
                "flow": flow,
            })
        return result

    def usage_breakdown(self, range_name="24h", flow="proxy", split="app", metric="billed", top_n=5, now=None):
        """Return time buckets plus per-dimension stacked segments and series summary."""
        range_name = range_name if range_name in ("today", "24h", "7d", "30d") else "24h"
        flow = flow if flow in ("all", "proxy", "direct") else "proxy"
        split = split if split in ("app", "node", "subscription", "domain", "direction") else "app"
        metric = metric if metric in ("billed", "raw") else "billed"
        now = int(now or time.time())

        if split == "direction":
            if range_name == "today":
                buckets = self.hourly_today(now=now, flow=flow)
                bucket_type = "hour"
            elif range_name == "24h":
                buckets = self.hourly(24, now=now, flow=flow)
                bucket_type = "hour"
            else:
                buckets = self.daily(7 if range_name == "7d" else 30, now=now, flow=flow)
                bucket_type = "day"
            total_up = sum(b["up"] for b in buckets)
            total_down = sum(b["down"] for b in buckets)
            total_billed_up = sum(b["billed_up"] for b in buckets)
            total_billed_down = sum(b["billed_down"] for b in buckets)
            total_conns = sum(int(b.get("connections") or 0) for b in buckets)
            sum_raw = total_up + total_down
            sum_billed = total_billed_up + total_billed_down
            for b in buckets:
                b["segments"] = [
                    {
                        "key": "下行",
                        "up": 0,
                        "down": b["down"],
                        "total": b["down"],
                        "billed_up": 0,
                        "billed_down": b["billed_down"],
                        "billed_total": b["billed_down"],
                        "connections": b["connections"],
                    },
                    {
                        "key": "上行",
                        "up": b["up"],
                        "down": 0,
                        "total": b["up"],
                        "billed_up": b["billed_up"],
                        "billed_down": 0,
                        "billed_total": b["billed_up"],
                        "connections": b["connections"],
                    },
                ]
            series = [
                {
                    "key": "下行",
                    "up": 0,
                    "down": total_down,
                    "total": total_down,
                    "billed_up": 0,
                    "billed_down": total_billed_down,
                    "billed_total": total_billed_down,
                    "connections": total_conns,
                    "share_raw": round(total_down / sum_raw * 100, 1) if sum_raw else 0.0,
                    "share_billed": round(total_billed_down / sum_billed * 100, 1) if sum_billed else 0.0,
                    "is_other": False,
                },
                {
                    "key": "上行",
                    "up": total_up,
                    "down": 0,
                    "total": total_up,
                    "billed_up": total_billed_up,
                    "billed_down": 0,
                    "billed_total": total_billed_up,
                    "connections": total_conns,
                    "share_raw": round(total_up / sum_raw * 100, 1) if sum_raw else 0.0,
                    "share_billed": round(total_billed_up / sum_billed * 100, 1) if sum_billed else 0.0,
                    "is_other": False,
                },
            ]
            return bucket_type, buckets, series

        weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        slots = []
        end_ts = None
        if range_name == "today":
            bucket_type = "hour"
            start_ts = local_day_start(now)
            end_ts = start_ts + 86400
            for offset in range(24):
                ts = start_ts + offset * 3600
                d = dt.datetime.fromtimestamp(ts)
                slots.append({
                    "slot_key": ts,
                    "ts": ts,
                    "label": d.strftime("%H:00"),
                    "date": d.strftime("%m-%d"),
                    "weekday": "",
                })
            slot_expr = "(bucket / 3600) * 3600"
        elif range_name == "24h":
            bucket_type = "hour"
            end_hour = (now // 3600) * 3600
            start_ts = end_hour - 23 * 3600
            for ts in range(start_ts, end_hour + 3600, 3600):
                d = dt.datetime.fromtimestamp(ts)
                slots.append({
                    "slot_key": ts,
                    "ts": ts,
                    "label": d.strftime("%H:00"),
                    "date": d.strftime("%m-%d"),
                    "weekday": "",
                })
            slot_expr = "(bucket / 3600) * 3600"
        else:
            bucket_type = "day"
            days = 7 if range_name == "7d" else 30
            now_dt = dt.datetime.fromtimestamp(now)
            today = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
            start_day = today - dt.timedelta(days=days - 1)
            start_ts = int(start_day.timestamp())
            for offset in range(days):
                day = start_day + dt.timedelta(days=offset)
                key = day.strftime("%Y-%m-%d")
                slots.append({
                    "slot_key": key,
                    "ts": int(day.timestamp()),
                    "label": day.strftime("%m-%d"),
                    "date": key,
                    "weekday": weekdays[day.weekday()],
                })
            slot_expr = "date(bucket, 'unixepoch', 'localtime')"

        conn = self.read_connection()
        try:
            time_cond = "bucket>=? AND bucket<?" if end_ts is not None else "bucket>=?"
            time_params = (start_ts, end_ts) if end_ts is not None else (start_ts,)
            if flow == "all":
                rows = conn.execute(
                    f"""SELECT {slot_expr} AS slot_key, key,
                               SUM(upload) up, SUM(download) down,
                               SUM(billed_upload) billed_up, SUM(billed_download) billed_down,
                               SUM(connections) conns
                        FROM traffic_agg
                        WHERE dimension=? AND {time_cond}
                        GROUP BY slot_key, key""",
                    (split, *time_params),
                ).fetchall()
            else:
                route_key = "代理" if flow == "proxy" else "直连"
                rows = conn.execute(
                    f"""SELECT {slot_expr} AS slot_key, key,
                               SUM(upload) up, SUM(download) down,
                               SUM(billed_upload) billed_up, SUM(billed_download) billed_down,
                               SUM(connections) conns
                        FROM traffic_agg_routed
                        WHERE route=? AND dimension=? AND {time_cond}
                        GROUP BY slot_key, key""",
                    (route_key, split, *time_params),
                ).fetchall()
        finally:
            conn.close()

        totals_by_key = {}
        cell_map = {}
        for r in rows:
            sk = int(r["slot_key"]) if bucket_type == "hour" else str(r["slot_key"])
            k = norm_text(r["key"]) or "未知"
            up = int(r["up"] or 0)
            down = int(r["down"] or 0)
            bu = int(r["billed_up"] or 0)
            bd = int(r["billed_down"] or 0)
            conns = int(r["conns"] or 0)
            agg = totals_by_key.get(k)
            if agg is None:
                agg = [0, 0, 0, 0, 0]
                totals_by_key[k] = agg
            agg[0] += up
            agg[1] += down
            agg[2] += bu
            agg[3] += bd
            agg[4] += conns
            cell_map[(sk, k)] = (up, down, bu, bd, conns)

        sort_idx = (lambda item: item[1][2] + item[1][3]) if metric == "billed" else (lambda item: item[1][0] + item[1][1])
        ranked = sorted(totals_by_key.items(), key=sort_idx, reverse=True)
        top_keys = [k for k, _ in ranked[:top_n]]
        top_set = set(top_keys)
        other_keys = [k for k, _ in ranked[top_n:]]

        sum_raw = sum(v[0] + v[1] for v in totals_by_key.values())
        sum_billed = sum(v[2] + v[3] for v in totals_by_key.values())

        series = []
        for k in top_keys:
            up, down, bu, bd, conns = totals_by_key[k]
            tot = up + down
            btot = bu + bd
            series.append({
                "key": k,
                "up": up,
                "down": down,
                "total": tot,
                "billed_up": bu,
                "billed_down": bd,
                "billed_total": btot,
                "connections": conns,
                "share_raw": round(tot / sum_raw * 100, 1) if sum_raw else 0.0,
                "share_billed": round(btot / sum_billed * 100, 1) if sum_billed else 0.0,
                "is_other": False,
            })

        if other_keys:
            ou = sum(totals_by_key[k][0] for k in other_keys)
            od = sum(totals_by_key[k][1] for k in other_keys)
            obu = sum(totals_by_key[k][2] for k in other_keys)
            obd = sum(totals_by_key[k][3] for k in other_keys)
            oc = sum(totals_by_key[k][4] for k in other_keys)
            otot = ou + od
            obtot = obu + obd
            series.append({
                "key": f"其他（{len(other_keys)} 项）",
                "up": ou,
                "down": od,
                "total": otot,
                "billed_up": obu,
                "billed_down": obd,
                "billed_total": obtot,
                "connections": oc,
                "share_raw": round(otot / sum_raw * 100, 1) if sum_raw else 0.0,
                "share_billed": round(obtot / sum_billed * 100, 1) if sum_billed else 0.0,
                "is_other": True,
            })

        buckets = []
        for slot in slots:
            sk = slot["slot_key"]
            segs = []
            b_up = b_down = b_bu = b_bd = b_conns = 0
            for k in top_keys:
                up, down, bu, bd, conns = cell_map.get((sk, k), (0, 0, 0, 0, 0))
                b_up += up
                b_down += down
                b_bu += bu
                b_bd += bd
                b_conns += conns
                segs.append({
                    "key": k,
                    "up": up,
                    "down": down,
                    "total": up + down,
                    "billed_up": bu,
                    "billed_down": bd,
                    "billed_total": bu + bd,
                    "connections": conns,
                })
            if other_keys:
                ou = od = obu = obd = oc = 0
                for k in other_keys:
                    cell = cell_map.get((sk, k))
                    if cell:
                        ou += cell[0]
                        od += cell[1]
                        obu += cell[2]
                        obd += cell[3]
                        oc += cell[4]
                b_up += ou
                b_down += od
                b_bu += obu
                b_bd += obd
                b_conns += oc
                segs.append({
                    "key": f"其他（{len(other_keys)} 项）",
                    "up": ou,
                    "down": od,
                    "total": ou + od,
                    "billed_up": obu,
                    "billed_down": obd,
                    "billed_total": obu + obd,
                    "connections": oc,
                })
            buckets.append({
                "ts": slot["ts"],
                "label": slot["label"],
                "date": slot["date"],
                "weekday": slot["weekday"],
                "up": b_up,
                "down": b_down,
                "total": b_up + b_down,
                "billed_up": b_bu,
                "billed_down": b_bd,
                "billed_total": b_bu + b_bd,
                "connections": b_conns,
                "active_connections": b_conns,
                "flow": flow,
                "segments": segs,
            })

        return bucket_type, buckets, series

    def totals_all(self):
        conn = self.read_connection()
        try:
            row = conn.execute(
                "SELECT COALESCE(SUM(delta_up),0) up, COALESCE(SUM(delta_down),0) down FROM samples"
            ).fetchone()
            return {"up": int(row["up"]), "down": int(row["down"])}
        finally:
            conn.close()


class MonitorService:
    def __init__(self, store, interval=1.0, parent_pid=None):
        self.store = store
        self.parent_pid = parent_pid
        self.interval = max(0.2, float(interval))
        self.stop_event = threading.Event()
        self.started_at = time.time()
        self.lock = threading.RLock()
        self.client = MihomoClient.discover()
        self.subs = SubscriptionRegistry()
        self.subs.refresh(force=True)
        self.core_version = ""
        self.last_core_totals = None
        self.last_poll_ts = None
        self.sample_bucket_ts = None
        self.sample_up = 0
        self.sample_down = 0
        self.sample_rate_up_sum = 0.0
        self.sample_rate_down_sum = 0.0
        self.sample_rate_count = 0
        self.sample_active_max = 0
        self.sample_memory = 0
        self.pending_agg = {}
        self.pending_agg_routed = {}
        self.last_agg_flush = 0.0
        self.last_cleanup = 0.0
        self.conn_last = {}
        self.cumulative_up = 0
        self.cumulative_down = 0
        self.today_up = 0
        self.today_down = 0
        self.today_day = local_day_start()
        self.latest = self._empty_latest()
        self.last_error = ""
        self.last_success = None
        self.manual_multipliers = self.store.get_node_multipliers()
        self._load_initial_totals()

    def resolve_multiplier(self, node, route_type="代理"):
        name = norm_text(node)
        if route_type in ("直连", "阻断") or not name or name.upper() in SPECIAL_NON_PROXY_NODES:
            return 1.0, "default", 1.0, None
        auto_mult, matched = parse_node_multiplier(name)
        with self.lock:
            manual = self.manual_multipliers.get(name)
        if manual is not None:
            return float(manual), "manual", auto_mult, float(manual)
        return auto_mult, ("auto" if matched else "default"), auto_mult, None

    def list_multipliers(self):
        self.subs.refresh(now=time.time())
        profile_nodes = self.subs.all_nodes()
        usage_map = self.store.node_usage_totals()
        with self.lock:
            manual_map = dict(self.manual_multipliers)
            active_nodes = [
                norm_text(c.get("node") or c.get("proxy"))
                for c in (self.latest.get("connections") or [])
                if c.get("route") == "代理"
            ]
        all_names = set(profile_nodes.keys()) | set(usage_map.keys()) | set(manual_map.keys()) | set(active_nodes)
        items = []
        for name in all_names:
            name = norm_text(name)
            if not name or name == "未知" or name.upper() in SPECIAL_NON_PROXY_NODES:
                continue
            mult, source, auto_mult, manual_mult = self.resolve_multiplier(name, "代理")
            usage = usage_map.get(name) or {}
            items.append({
                "node": name,
                "subscription": profile_nodes.get(name) or self.subs.subscription_for_node(name),
                "auto_multiplier": auto_mult,
                "manual_multiplier": manual_mult,
                "multiplier": mult,
                "source": source,
                "raw_total": int(usage.get("raw_total") or 0),
                "billed_total": int(usage.get("billed_total") or 0),
                "in_profile": name in profile_nodes,
            })
        items.sort(
            key=lambda x: (
                0 if x["source"] == "manual" else (1 if abs(x["multiplier"] - 1.0) > 1e-6 else 2),
                -(x["billed_total"] or 0),
                x["node"],
            )
        )
        return items

    def _refresh_live_connection_multipliers(self):
        with self.lock:
            conns = self.latest.get("connections") or []
            for view in conns:
                node = view.get("node") or view.get("proxy") or ""
                route = view.get("route") or "未知"
                mult, source, _, _ = self.resolve_multiplier(node, route)
                up = safe_int(view.get("upload"))
                down = safe_int(view.get("download"))
                billed_up = int(round(up * mult))
                billed_down = int(round(down * mult))
                view["multiplier"] = mult
                view["multiplier_source"] = source
                view["billed_upload"] = billed_up
                view["billed_download"] = billed_down
                view["billed_total"] = billed_up + billed_down

    def set_node_multiplier(self, node, multiplier):
        with self.lock:
            self._flush_aggregates()
        mult = self.store.set_node_multiplier(node, multiplier)
        node = norm_text(node)
        with self.lock:
            self.manual_multipliers[node] = mult
        self._refresh_live_connection_multipliers()
        eff, source, auto_mult, manual_mult = self.resolve_multiplier(node, "代理")
        return {
            "node": node,
            "multiplier": eff,
            "source": source,
            "auto_multiplier": auto_mult,
            "manual_multiplier": manual_mult,
        }

    def reset_node_multiplier(self, node):
        with self.lock:
            self._flush_aggregates()
        self.store.delete_node_multiplier(node)
        node = norm_text(node)
        with self.lock:
            self.manual_multipliers.pop(node, None)
        self._refresh_live_connection_multipliers()
        eff, source, auto_mult, manual_mult = self.resolve_multiplier(node, "代理")
        return {
            "node": node,
            "multiplier": eff,
            "source": source,
            "auto_multiplier": auto_mult,
            "manual_multiplier": manual_mult,
        }

    def _empty_latest(self):
        return {
            "status": "starting",
            "now": now_ts(),
            "rate_up": 0.0,
            "rate_down": 0.0,
            "active_connections": 0,
            "memory": 0,
            "core_up_total": 0,
            "core_down_total": 0,
            "connections": [],
            "socket": "",
            "version": "",
            "last_error": "",
        }

    def _load_initial_totals(self):
        # initialise session totals from persisted data so the dashboard isn't empty
        try:
            all_totals = self.store.totals_all()
            self.cumulative_up = all_totals["up"]
            self.cumulative_down = all_totals["down"]
            today = self.store.period_totals(local_day_start())
            self.today_up = today["up"]
            self.today_down = today["down"]
        except Exception:
            pass

    def snapshot(self):
        with self.lock:
            data = dict(self.latest)
            data["connections"] = list(self.latest.get("connections") or [])
            return data

    def _rediscover(self):
        self.client = MihomoClient.discover()

    def run(self):
        while not self.stop_event.is_set():
            if self.parent_pid:
                try:
                    os.kill(self.parent_pid, 0)
                except OSError:
                    # The app owns this backend process. If the app disappears,
                    # exit the whole process (the HTTP server runs on the main thread).
                    self.stop_event.set()
                    try:
                        self._flush_sample(now_ts())
                        self._flush_aggregates()
                        self.store.close()
                    except Exception:
                        pass
                    os._exit(0)
            cycle_start = time.time()
            try:
                if self.client is None or not (self.client.socket_path or self.client.controller):
                    self._rediscover()
                if not (self.client and (self.client.socket_path or self.client.controller)):
                    raise RuntimeError("未找到正在运行的 Mihomo / Clash Verge 控制接口")

                data = self.client.get_json("/connections", timeout=4)
                if not self.core_version:
                    try:
                        v = self.client.get_json("/version", timeout=3)
                        self.core_version = norm_text(v.get("version"))
                    except Exception:
                        self.core_version = ""
                self._process_snapshot(data, time.time())
                self.subs.refresh(now=time.time())
                with self.lock:
                    self.latest["status"] = "online"
                    self.latest["socket"] = self.client.socket_path or self.client.controller or ""
                    self.latest["version"] = self.core_version
                    self.latest["last_error"] = ""
                self.last_error = ""
                self.last_success = time.time()
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                with self.lock:
                    self.latest["status"] = "offline"
                    self.latest["last_error"] = self.last_error
                    self.latest["socket"] = (self.client.socket_path or self.client.controller or "") if self.client else ""
                self.client = None
                try:
                    self.stop_event.wait(2.0)
                except Exception:
                    pass
                continue

            elapsed = time.time() - cycle_start
            wait = max(0.2, self.interval - elapsed)
            self.stop_event.wait(wait)

        self._flush_sample(now_ts())
        self._flush_aggregates()
        self.store.close()

    def _process_snapshot(self, data, ts):
        core_up = safe_int(data.get("uploadTotal"))
        core_down = safe_int(data.get("downloadTotal"))
        memory = safe_int(data.get("memory"))
        conns = data.get("connections") or []
        active_count = len(conns)

        if self.last_core_totals is None or self.last_poll_ts is None:
            delta_up = delta_down = 0
            rate_up = rate_down = 0.0
            dt_sec = max(1e-6, ts - (self.last_success or ts))
        else:
            prev_up, prev_down = self.last_core_totals
            if core_up >= prev_up:
                delta_up = core_up - prev_up
            else:
                delta_up = 0  # core restarted
            if core_down >= prev_down:
                delta_down = core_down - prev_down
            else:
                delta_down = 0
            dt_sec = max(1e-6, ts - self.last_poll_ts)
            rate_up = delta_up / dt_sec
            rate_down = delta_down / dt_sec

        # update day/session counters
        day_start = local_day_start(ts)
        if day_start != self.today_day:
            self.today_day = day_start
            self.today_up = 0
            self.today_down = 0
        self.today_up += delta_up
        self.today_down += delta_down
        self.cumulative_up += delta_up
        self.cumulative_down += delta_down

        agg = {}
        agg_routed = {}
        new_conns = {}
        for c in conns:
            cid = norm_text(c.get("id"))
            if not cid:
                cid = "|".join([
                    norm_text((c.get("metadata") or {}).get("sourceIP")),
                    norm_text((c.get("metadata") or {}).get("sourcePort")),
                    norm_text((c.get("metadata") or {}).get("destinationIP")),
                    norm_text((c.get("metadata") or {}).get("destinationPort")),
                    norm_text(c.get("start")),
                ])
            up = safe_int(c.get("upload"))
            down = safe_int(c.get("download"))
            prev = self.conn_last.get(cid)
            if prev is None:
                dup, ddown = up, down  # first sighting: include bytes already seen by core
                conn_rate_up = conn_rate_down = 0.0
                is_new = True
            else:
                dup = max(0, up - prev["up"])
                ddown = max(0, down - prev["down"])
                pdt = max(1e-6, ts - prev["ts"])
                conn_rate_up = dup / pdt
                conn_rate_down = ddown / pdt
                is_new = False

            app = infer_app(c)
            domain = infer_domain(c)
            destination = infer_destination(c)
            proxy = infer_proxy(c)
            node = proxy
            subscription = self.subs.subscription_for_connection(c)
            route_type = infer_route_type(c, node, subscription)
            rule = infer_rule(c)
            mult, mult_source, _, _ = self.resolve_multiplier(node, route_type)
            billed_up_total = int(round(up * mult))
            billed_down_total = int(round(down * mult))
            billed_dup = dup * mult
            billed_ddown = ddown * mult
            view = make_connection_view(c, conn_rate_up, conn_rate_down, ts)
            view["node"] = node
            view["subscription"] = subscription
            view["route"] = route_type
            view["multiplier"] = mult
            view["multiplier_source"] = mult_source
            view["billed_upload"] = billed_up_total
            view["billed_download"] = billed_down_total
            view["billed_total"] = billed_up_total + billed_down_total
            view["seen"] = ts
            new_conns[cid] = {"up": up, "down": down, "ts": ts, "view": view}

            if dup or ddown or is_new:
                dims = aggregate_dimensions(c, app, domain, destination, proxy, rule, node, subscription, route_type)
                bucket = AGG_BUCKET * int(ts // AGG_BUCKET)
                for dim, key in dims.items():
                    key = norm_text(key) or "未知"
                    k = (bucket, dim, key)
                    slot = agg.get(k)
                    if slot is None:
                        slot = [0, 0, 0, 0.0, 0.0]
                        agg[k] = slot
                    slot[0] += dup
                    slot[1] += ddown
                    if is_new:
                        slot[2] += 1
                    slot[3] += billed_dup
                    slot[4] += billed_ddown

                    rk = (bucket, route_type, dim, key)
                    rslot = agg_routed.get(rk)
                    if rslot is None:
                        rslot = [0, 0, 0, 0.0, 0.0]
                        agg_routed[rk] = rslot
                    rslot[0] += dup
                    rslot[1] += ddown
                    if is_new:
                        rslot[2] += 1
                    rslot[3] += billed_dup
                    rslot[4] += billed_ddown

        self.conn_last = new_conns
        self.last_core_totals = (core_up, core_down)
        self.last_poll_ts = ts

        # memory/active sample
        with self.lock:
            self.latest.update({
                "now": int(ts),
                "rate_up": rate_up,
                "rate_down": rate_down,
                "active_connections": active_count,
                "memory": memory,
                "core_up_total": core_up,
                "core_down_total": core_down,
                "connections": sorted(
                    [v["view"] for v in new_conns.values()],
                    key=lambda x: (x.get("billed_total") or 0),
                    reverse=True,
                ),
                "session_up": self.cumulative_up,
                "session_down": self.cumulative_down,
                "today_up": self.today_up,
                "today_down": self.today_down,
                "started_at": int(self.started_at),
                "uptime": int(ts - self.started_at),
            })

            # Accumulate per-minute dimension rows in memory; flush every 5 seconds.
            for k, v in agg.items():
                old = self.pending_agg.get(k)
                if old is None:
                    self.pending_agg[k] = v
                else:
                    old[0] += v[0]
                    old[1] += v[1]
                    old[2] += v[2]
                    old[3] += v[3]
                    old[4] += v[4]
            for k, v in agg_routed.items():
                old = self.pending_agg_routed.get(k)
                if old is None:
                    self.pending_agg_routed[k] = v
                else:
                    old[0] += v[0]
                    old[1] += v[1]
                    old[2] += v[2]
                    old[3] += v[3]
                    old[4] += v[4]

        # Every 5 seconds write one sample row; rates are averaged.
        bucket = int(ts // SAMPLE_BUCKET) * SAMPLE_BUCKET
        if self.sample_bucket_ts is None:
            self.sample_bucket_ts = bucket
        if bucket != self.sample_bucket_ts:
            self._flush_sample(self.sample_bucket_ts)
            self.sample_bucket_ts = bucket
            self.sample_up = self.sample_down = 0
            self.sample_rate_up_sum = self.sample_rate_down_sum = 0.0
            self.sample_rate_count = 0
            self.sample_active_max = 0
            self.sample_memory = 0
        self.sample_up += delta_up
        self.sample_down += delta_down
        self.sample_rate_up_sum += rate_up
        self.sample_rate_down_sum += rate_down
        self.sample_rate_count += 1
        self.sample_active_max = max(self.sample_active_max, active_count)
        self.sample_memory = memory

        if ts - self.last_agg_flush >= 5:
            self._flush_aggregates()
            self.last_agg_flush = ts
        if ts - self.last_cleanup >= 600:
            try:
                self.store.cleanup(int(ts))
            except Exception:
                pass
            self.last_cleanup = ts

    def _flush_sample(self, bucket_ts):
        if not bucket_ts:
            return
        if self.sample_rate_count <= 0:
            up_rate = down_rate = 0.0
        else:
            up_rate = self.sample_rate_up_sum / self.sample_rate_count
            down_rate = self.sample_rate_down_sum / self.sample_rate_count
        try:
            self.store.add_sample(
                int(bucket_ts), self.sample_up, self.sample_down,
                up_rate, down_rate, self.sample_active_max, self.sample_memory,
                self.last_core_totals[0] if self.last_core_totals else 0,
                self.last_core_totals[1] if self.last_core_totals else 0,
            )
        except Exception as exc:
            print(f"sample flush error: {exc}", flush=True)

    def _flush_aggregates(self):
        with self.lock:
            if not self.pending_agg and not self.pending_agg_routed:
                return
            pending_agg = self.pending_agg
            pending_agg_routed = self.pending_agg_routed
            self.pending_agg = {}
            self.pending_agg_routed = {}
        rows = []
        for (bucket, dim, key), v in pending_agg.items():
            rows.append((int(bucket), dim, key, int(v[0]), int(v[1]), int(v[2]), int(round(v[3])), int(round(v[4]))))
        routed_rows = []
        for (bucket, route, dim, key), v in pending_agg_routed.items():
            routed_rows.append((int(bucket), route, dim, key, int(v[0]), int(v[1]), int(v[2]), int(round(v[3])), int(round(v[4]))))
        try:
            self.store.add_aggregates(rows)
            self.store.add_aggregates_routed(routed_rows)
        except Exception as exc:
            # avoid an infinite memory leak on transient DB lock issues
            print(f"aggregate flush error: {exc}", flush=True)


class DashboardHandler(http.server.BaseHTTPRequestHandler):
    server_version = "ClashVergeTrafficMonitor/1.0"

    def log_message(self, fmt, *args):
        # keep launchd logs quiet for normal requests
        pass

    def _send(self, code, body, content_type="application/json; charset=utf-8", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _service(self):
        return self.server.service

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        svc = self._service()
        store = svc.store

        if path in ("/", "/index.html"):
            return self._serve_file(os.path.join(WEB_DIR, "index.html"), "text/html; charset=utf-8")
        if path.startswith("/static/"):
            name = os.path.basename(path[len("/static/"):])
            fp = os.path.join(WEB_DIR, name)
            if not os.path.abspath(fp).startswith(os.path.abspath(WEB_DIR) + os.sep):
                return self._send(403, {"error": "forbidden"})
            return self._serve_file(fp)
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")

        try:
            if path == "/api/health":
                return self._send(200, {"ok": True, "ts": now_ts()})
            if path == "/api/summary":
                return self._send(200, self._summary(svc, store))
            if path == "/api/connections":
                limit = max(1, min(1000, int(qs.get("limit", ["500"])[0])))
                data = svc.snapshot()
                conns = data.get("connections") or []
                return self._send(200, {
                    "ts": now_ts(),
                    "status": data.get("status", "unknown"),
                    "total": len(conns),
                    "connections": conns[:limit],
                })
            if path == "/api/tops":
                return self._send(200, self._tops(svc, store, qs))
            if path == "/api/history":
                return self._send(200, self._history(store, qs))
            if path == "/api/hourly":
                hours = max(1, min(24 * 365, int(qs.get("hours", ["24"])[0])))
                return self._send(200, {
                    "hours": hours,
                    "buckets": store.hourly(hours),
                })
            if path == "/api/usage":
                range_name = norm_text(qs.get("range", ["24h"])[0]).lower()
                flow = norm_text(qs.get("flow", ["proxy"])[0]).lower()
                split = norm_text(qs.get("split", ["app"])[0]).lower()
                metric = norm_text(qs.get("metric", ["billed"])[0]).lower()
                if range_name not in ("today", "24h", "7d", "30d"):
                    return self._send(400, {"error": "range must be today, 24h, 7d or 30d"})
                if flow not in ("all", "proxy", "direct"):
                    flow = "proxy"
                if split not in ("app", "node", "subscription", "domain", "direction"):
                    split = "app"
                if metric not in ("billed", "raw"):
                    metric = "billed"
                bucket_type, buckets, series = store.usage_breakdown(
                    range_name=range_name, flow=flow, split=split, metric=metric, top_n=5
                )
                if split == "node":
                    for item in series:
                        if not item.get("is_other"):
                            mult, source, _, _ = svc.resolve_multiplier(item["key"], "代理")
                            item["multiplier"] = mult
                            item["multiplier_source"] = source
                title_map = {
                    ("today", "all"): "今日每小时全部流量",
                    ("today", "proxy"): "今日每小时代理流量",
                    ("today", "direct"): "今日每小时直连流量",
                    ("24h", "all"): "最近 24 小时全部流量",
                    ("24h", "proxy"): "最近 24 小时代理流量",
                    ("24h", "direct"): "最近 24 小时直连流量",
                    ("7d", "all"): "最近 7 天全部流量",
                    ("7d", "proxy"): "最近 7 天代理流量",
                    ("7d", "direct"): "最近 7 天直连流量",
                    ("30d", "all"): "最近 30 天全部流量",
                    ("30d", "proxy"): "最近 30 天代理流量",
                    ("30d", "direct"): "最近 30 天直连流量",
                }
                return self._send(200, {
                    "range": range_name,
                    "flow": flow,
                    "split": split,
                    "metric": metric,
                    "bucket": bucket_type,
                    "title": title_map[(range_name, flow)],
                    "buckets": buckets,
                    "series": series,
                })
            if path == "/api/multipliers":
                return self._send(200, {"items": svc.list_multipliers()})
            if path == "/api/checkin/accounts":
                manager = getattr(self.server, "checkin_manager", None)
                if manager is None:
                    return self._send(503, {"error": "签到服务未初始化"})
                return self._send(200, {"accounts": manager.list_accounts()})
            if path == "/api/export":
                return self._export(svc, store, qs)
            if path == "/api/config":
                return self._send(200, {
                    "db": DB_PATH,
                    "socket": svc.snapshot().get("socket", ""),
                    "version": svc.snapshot().get("version", ""),
                    "poll_interval": svc.interval,
                    "sample_bucket_sec": SAMPLE_BUCKET,
                    "agg_bucket_sec": AGG_BUCKET,
                    "sample_retention_days": SAMPLE_RETENTION_DAYS,
                    "agg_retention_days": AGG_RETENTION_DAYS,
                })
            return self._send(404, {"error": "not found"})
        except Exception as exc:
            return self._send(500, {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc(limit=3)})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        svc = self._service()
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")

            if path == "/api/multipliers/save":
                item = svc.set_node_multiplier(data.get("node", ""), data.get("multiplier"))
                return self._send(200, {"ok": True, "item": item})
            if path == "/api/multipliers/reset":
                item = svc.reset_node_multiplier(data.get("node", ""))
                return self._send(200, {"ok": True, "item": item})

            manager = getattr(self.server, "checkin_manager", None)
            if manager is None:
                return self._send(503, {"error": "签到服务未初始化"})

            if path == "/api/checkin/detect":
                return self._send(200, {"ok": True, "provider": manager.detect_provider(data.get("url", ""))})
            if path == "/api/checkin/save":
                account = manager.save_account(data)
                return self._send(200, {"ok": True, "account": account})
            if path == "/api/checkin/session":
                account = manager.save_session_account(data)
                return self._send(200, {"ok": True, "account": account})
            if path == "/api/checkin/toggle":
                account = manager.set_enabled(data.get("id", ""), data.get("enabled", False))
                return self._send(200, {"ok": True, "account": account})
            if path == "/api/checkin/delete":
                manager.delete_account(data.get("id", ""))
                return self._send(200, {"ok": True})
            if path == "/api/checkin/status":
                account_id = (data.get("id") or "").strip()
                if account_id:
                    return self._send(200, {"ok": True, "results": [manager.refresh_account(account_id)]})
                return self._send(200, {"ok": True, "results": manager.refresh_all()})
            if path == "/api/checkin/run":
                account_id = (data.get("id") or "").strip()
                if account_id:
                    return self._send(200, {"ok": True, "results": [manager.run_account(account_id, allow_disabled=True)]})
                return self._send(200, {"ok": True, "results": manager.run_all(force=True)})
            return self._send(404, {"error": "not found"})
        except (CheckinError, ValueError) as exc:
            return self._send(400, {"error": str(exc)})
        except Exception as exc:
            return self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

    def _serve_file(self, fp, content_type=None):
        if not os.path.exists(fp):
            return self._send(404, {"error": "not found"})
        if content_type is None:
            content_type = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        with open(fp, "rb") as f:
            data = f.read()
        return self._send(200, data, content_type)

    def _summary(self, svc, store):
        n = now_ts()
        data = svc.snapshot()
        all_totals = store.totals_all()
        today = store.period_totals(local_day_start(n))
        h24 = store.period_totals(n - 86400)
        today_routes = store.key_totals("route", local_day_start(n))
        h24_routes = store.key_totals("route", n - 86400)
        all_routes = store.key_totals("route", 0)

        def route_quad(routes, key):
            v = routes.get(key) or {}
            return (
                int(v.get("up") or 0),
                int(v.get("down") or 0),
                int(v.get("billed_up") or 0),
                int(v.get("billed_down") or 0),
            )

        direct_today_up, direct_today_down, _, _ = route_quad(today_routes, "直连")
        proxy_today_up, proxy_today_down, proxy_today_billed_up, proxy_today_billed_down = route_quad(today_routes, "代理")
        direct_24h_up, direct_24h_down, _, _ = route_quad(h24_routes, "直连")
        proxy_24h_up, proxy_24h_down, proxy_24h_billed_up, proxy_24h_billed_down = route_quad(h24_routes, "代理")
        direct_all_up, direct_all_down, _, _ = route_quad(all_routes, "直连")
        proxy_all_up, proxy_all_down, proxy_all_billed_up, proxy_all_billed_down = route_quad(all_routes, "代理")

        today_up = int(today["up"])
        today_down = int(today["down"])
        all_up = int(all_totals["up"])
        all_down = int(all_totals["down"])
        today_billed_up = max(0, today_up + (proxy_today_billed_up - proxy_today_up))
        today_billed_down = max(0, today_down + (proxy_today_billed_down - proxy_today_down))
        all_billed_up = max(0, all_up + (proxy_all_billed_up - proxy_all_up))
        all_billed_down = max(0, all_down + (proxy_all_billed_down - proxy_all_down))

        return {
            "now": n,
            "status": data.get("status", "unknown"),
            "version": data.get("version", ""),
            "socket": data.get("socket", ""),
            "last_error": data.get("last_error", ""),
            "rate_up": float(data.get("rate_up") or 0),
            "rate_down": float(data.get("rate_down") or 0),
            "session_up": int(data.get("session_up") or 0),
            "session_down": int(data.get("session_down") or 0),
            "today_up": today_up,
            "today_down": today_down,
            "today_billed_up": today_billed_up,
            "today_billed_down": today_billed_down,
            "last24h_up": int(h24["up"]),
            "last24h_down": int(h24["down"]),
            "all_up": all_up,
            "all_down": all_down,
            "all_billed_up": all_billed_up,
            "all_billed_down": all_billed_down,
            "core_up_total": int(data.get("core_up_total") or 0),
            "core_down_total": int(data.get("core_down_total") or 0),
            "active_connections": int(data.get("active_connections") or 0),
            "memory": int(data.get("memory") or 0),
            "uptime": int(data.get("uptime") or 0),
            "started_at": int(data.get("started_at") or 0),
            "direct_today_up": direct_today_up,
            "direct_today_down": direct_today_down,
            "proxy_today_up": proxy_today_up,
            "proxy_today_down": proxy_today_down,
            "proxy_today_billed_up": proxy_today_billed_up,
            "proxy_today_billed_down": proxy_today_billed_down,
            "direct_24h_up": direct_24h_up,
            "direct_24h_down": direct_24h_down,
            "proxy_24h_up": proxy_24h_up,
            "proxy_24h_down": proxy_24h_down,
            "proxy_24h_billed_up": proxy_24h_billed_up,
            "proxy_24h_billed_down": proxy_24h_billed_down,
            "direct_all_up": direct_all_up,
            "direct_all_down": direct_all_down,
            "proxy_all_up": proxy_all_up,
            "proxy_all_down": proxy_all_down,
            "proxy_all_billed_up": proxy_all_billed_up,
            "proxy_all_billed_down": proxy_all_billed_down,
            "current_subscription": svc.subs.current_subscription or "未知",
            "subscription_count": len(svc.subs.subscriptions),
            "known_node_count": svc.subs.snapshot().get("node_count", 0),
        }

    def _tops(self, svc, store, qs):
        hours = max(1, min(24 * 365, int(qs.get("hours", ["24"])[0])))
        limit = max(1, min(100, int(qs.get("limit", ["15"])[0])))
        flow = norm_text(qs.get("flow", ["proxy"])[0]).lower()
        if flow not in ("all", "proxy", "direct"):
            flow = "proxy"
        metric = norm_text(qs.get("metric", ["billed"])[0]).lower()
        if metric not in ("billed", "raw"):
            metric = "billed"
        since = now_ts() - hours * 3600

        def ranked(dimension):
            if flow == "all":
                rows = store.top(dimension, since, limit, metric=metric)
            else:
                rows = store.top_routed(dimension, flow, since, limit, metric=metric)
            if dimension == "node":
                for r in rows:
                    mult, source, _, _ = svc.resolve_multiplier(r["key"], "代理")
                    r["multiplier"] = mult
                    r["multiplier_source"] = source
            return rows

        return {
            "hours": hours,
            "flow": flow,
            "metric": metric,
            "since": since,
            "app": ranked("app"),
            "domain": ranked("domain"),
            "proxy": ranked("proxy"),
            "node": ranked("node"),
            "subscription": ranked("subscription"),
            "route": ranked("route"),
            "rule": ranked("rule"),
            "destination": ranked("destination"),
            "network": ranked("network"),
            "inbound": ranked("inbound"),
            "asn": ranked("asn"),
        }

    def _history(self, store, qs):
        minutes = max(1, min(24 * 60 * 365, int(qs.get("minutes", ["60"])[0])))
        bucket = max(1, int(qs.get("bucket", ["5"])[0]))
        since = now_ts() - minutes * 60
        return {
            "minutes": minutes,
            "bucket": bucket,
            "points": store.history(since, bucket),
        }

    def _export(self, svc, store, qs):
        dim = qs.get("dimension", ["app"])[0]
        if dim not in ("app", "domain", "proxy", "node", "subscription", "route", "rule", "destination", "network", "inbound", "asn"):
            return self._send(400, {"error": "invalid dimension"})
        hours = max(1, min(24 * 365, int(qs.get("hours", ["24"])[0])))
        limit = max(1, min(10000, int(qs.get("limit", ["5000"])[0])))
        flow = norm_text(qs.get("flow", ["all"])[0]).lower()
        if flow not in ("all", "proxy", "direct"):
            flow = "all"
        metric = norm_text(qs.get("metric", ["billed"])[0]).lower()
        if metric not in ("billed", "raw"):
            metric = "billed"
        since = now_ts() - hours * 3600
        if flow == "all":
            rows = store.top(dim, since, limit, metric=metric)
        else:
            rows = store.top_routed(dim, flow, since, limit, metric=metric)
        out = io.StringIO()
        w = csv.writer(out)
        if dim == "node":
            w.writerow([dim, "multiplier", "upload_bytes", "download_bytes", "total_bytes",
                        "billed_upload_bytes", "billed_download_bytes", "billed_total_bytes", "connections"])
            for r in rows:
                mult, _, _, _ = svc.resolve_multiplier(r["key"], "代理")
                w.writerow([r["key"], mult, r["up"], r["down"], r["total"],
                            r["billed_up"], r["billed_down"], r["billed_total"], r["connections"]])
        else:
            w.writerow([dim, "upload_bytes", "download_bytes", "total_bytes",
                        "billed_upload_bytes", "billed_download_bytes", "billed_total_bytes", "connections"])
            for r in rows:
                w.writerow([r["key"], r["up"], r["down"], r["total"],
                            r["billed_up"], r["billed_down"], r["billed_total"], r["connections"]])
        body = "\ufeff" + out.getvalue()
        filename = f"clash-verge-traffic-{dim}-{hours}h.csv"
        return self._send(
            200, body, "text/csv; charset=utf-8",
            {"Content-Disposition": f'attachment; filename="{filename}"'},
        )


class ThreadingHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    parser = argparse.ArgumentParser(description="Clash Verge 流量统计面板")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--interval", type=float, default=POLL_INTERVAL)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--parent-pid", type=int, default=None,
                        help="exit automatically when this parent process disappears")
    args = parser.parse_args()

    os.makedirs(APP_DIR, exist_ok=True)
    store = Store(DB_PATH)
    service = MonitorService(store, interval=args.interval, parent_pid=args.parent_pid)
    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    server.service = service
    checkin_manager = CheckinManager(APP_DIR)
    server.checkin_manager = checkin_manager

    thread = threading.Thread(target=service.run, name="monitor", daemon=True)
    thread.start()
    checkin_thread = threading.Thread(
        target=checkin_manager.auto_loop, args=(service.stop_event,),
        name="checkin", daemon=True
    )
    checkin_thread.start()

    url = f"http://{args.host}:{args.port}/"
    print(f"Clash Verge Traffic Monitor: {url}")
    print(f"DB: {DB_PATH}")
    print(f"Socket: {service.client.socket_path or service.client.controller or '未发现'}")
    sys.stdout.flush()

    if not args.no_open:
        try:
            import subprocess
            subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    def shutdown(signum, frame):
        service.stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        service.stop_event.set()
        server.server_close()
        thread.join(timeout=3)


if __name__ == "__main__":
    main()
