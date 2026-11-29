#!/usr/bin/env python3
"""Subscription daily check-in support for Clash Verge Monitor.

Passwords are stored in the macOS login Keychain, not in checkin.json.
Only standard-library HTTP is used so the monitor stays dependency-free.
"""

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.cookiejar
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

KEYCHAIN_SERVICE = "io.github.wv-ce.clash-verge-monitor.checkin"
LEGACY_KEYCHAIN_SERVICE = "com.wv.clashverge.monitor.checkin"
VERGE_CONFIG_PATH = os.path.expanduser(
    os.path.join(
        os.environ.get(
            "CVTM_VERGE_DIR",
            "~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev",
        ),
        "config.yaml",
    )
)


def discover_default_proxy():
    env_proxy = (os.environ.get("CVTM_PROXY") or "").strip()
    if env_proxy:
        return env_proxy
    port = None
    try:
        if os.path.exists(VERGE_CONFIG_PATH):
            with open(VERGE_CONFIG_PATH, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if s.startswith("mixed-port:"):
                        val = s.split(":", 1)[1].strip().strip("'\"")
                        if val.isdigit():
                            port = int(val)
                            break
                    elif s.startswith("port:") and port is None:
                        val = s.split(":", 1)[1].strip().strip("'\"")
                        if val.isdigit():
                            port = int(val)
    except Exception:
        pass
    return f"http://127.0.0.1:{port or 7897}"


DEFAULT_PROXY = discover_default_proxy()
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)


class CheckinError(Exception):
    pass


def local_date_str():
    return datetime.now().strftime("%Y-%m-%d")


def parse_url(url):
    raw = (url or "").strip()
    if not raw:
        raise CheckinError("请输入订阅网址")
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    parsed = urllib.parse.urlsplit(raw)
    if not parsed.hostname:
        raise CheckinError("网址格式不正确")
    return parsed


def base_url(url):
    parsed = parse_url(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def site_key(url):
    parsed = parse_url(url)
    return f"{parsed.scheme}://{parsed.netloc}".lower()


def _b64_encode(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _b64_decode(text):
    return base64.b64decode(text.encode("ascii")).decode("utf-8")


def _compact_bytes(value):
    try:
        n = float(value or 0)
    except Exception:
        n = 0
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


class Keychain:
    def __init__(self, service=KEYCHAIN_SERVICE, fallback_service=LEGACY_KEYCHAIN_SERVICE):
        self.service = service
        self.fallback_service = fallback_service

    def set_password(self, account, password):
        if not password:
            raise CheckinError("密码不能为空")
        proc = subprocess.run(
            ["/usr/bin/security", "add-generic-password", "-U", "-a", account,
             "-s", self.service, "-w", password],
            capture_output=True, text=True, timeout=15,
        )
        if proc.returncode != 0:
            raise CheckinError(proc.stderr.strip() or "写入 macOS 钥匙串失败")

    def get_password(self, account):
        services = [self.service]
        if self.fallback_service and self.fallback_service != self.service:
            services.append(self.fallback_service)
        for svc in services:
            proc = subprocess.run(
                ["/usr/bin/security", "find-generic-password", "-a", account,
                 "-s", svc, "-w"],
                capture_output=True, text=True, timeout=15,
            )
            if proc.returncode == 0:
                return proc.stdout.rstrip("\n")
        raise CheckinError("钥匙串中没有找到凭据，请重新编辑该账号或重新浏览器登录")

    def delete_password(self, account):
        services = [self.service]
        if self.fallback_service and self.fallback_service != self.service:
            services.append(self.fallback_service)
        for svc in services:
            subprocess.run(
                ["/usr/bin/security", "delete-generic-password", "-a", account,
                 "-s", svc],
                capture_output=True, text=True, timeout=15,
            )


class HttpSession:
    def __init__(self, proxy=None):
        self.jar = http.cookiejar.CookieJar()
        if proxy:
            proxies = {"http": proxy, "https": proxy}
        else:
            proxies = {}
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar),
            urllib.request.ProxyHandler(proxies),
        )

    def request(self, method, url, data=None, headers=None, timeout=20):
        hdrs = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers

    def cookie_names(self):
        return {cookie.name for cookie in self.jar}


def apply_cookies(session, cookies, url):
    """Load serialized browser cookies into an HttpSession cookie jar."""
    host = parse_url(url).hostname or ""
    for item in cookies or []:
        try:
            name = str(item.get("name") or "")
            value = str(item.get("value") or "")
            if not name:
                continue
            domain = str(item.get("domain") or host)
            path = str(item.get("path") or "/")
            expires = item.get("expires")
            cookie = http.cookiejar.Cookie(
                version=0, name=name, value=value, port=None, port_specified=False,
                domain=domain, domain_specified=True, domain_initial_dot=domain.startswith("."),
                path=path, path_specified=True, secure=bool(item.get("secure")),
                expires=int(expires) if expires else None, discard=not bool(expires),
                comment=None, comment_url=None, rest={"HttpOnly": bool(item.get("http_only"))},
                rfc2109=False,
            )
            session.jar.set_cookie(cookie)
        except Exception:
            continue


def _status_body_text(status, body):
    try:
        return status, body.decode("utf-8", errors="replace")
    except Exception:
        return status, ""


def fetch_with_waf(session, url, attempts=5, wait_seconds=6):
    last_status = None
    last_text = ""
    for _ in range(attempts):
        status, body, headers = session.request("GET", url, timeout=25)
        status, text = _status_body_text(status, body)
        last_status, last_text = status, text
        if status == 503 and "Please wait 5 seconds" in text:
            time.sleep(wait_seconds)
            continue
        return status, text, headers
    raise CheckinError(f"站点验证未通过（HTTP {last_status}）")


class Base64PanelProvider:
    """Provider for panels using base64-wrapped JSON at /api/user/*."""

    provider_id = "base64-panel"
    display_name = "订阅面板"

    def __init__(self, account, password):
        self.account = account
        self.password = password
        self.base = base_url(account["url"])

    def run(self):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                return self._run_with_session(HttpSession(proxy=proxy))
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                if proxy is None:
                    continue
                raise CheckinError(f"网络连接失败：{exc}")
        raise CheckinError(f"网络连接失败：{last_error}")

    def _api(self, session, path, payload):
        wrapped = json.dumps({"data": _b64_encode(json.dumps(payload, separators=(",", ":")))}).encode("utf-8")
        status, body, headers = session.request(
            "POST", self.base + path, data=wrapped,
            headers={"Content-Type": "application/json", "Origin": self.base, "Referer": self.base + "/"},
            timeout=12,
        )
        if status != 200:
            raise CheckinError(f"接口 HTTP {status}")
        try:
            outer = json.loads(body.decode("utf-8"))
            inner = json.loads(_b64_decode(outer["data"]))
        except Exception:
            raise CheckinError("接口返回格式异常")
        return inner

    def _run_with_session(self, session):
        password_md5 = hashlib.md5(self.password.encode("utf-8")).hexdigest()
        login = self._api(session, "/api/user/login", {
            "email": self.account.get("username", ""),
            "password": password_md5,
        })
        if login.get("code") != 0:
            raise CheckinError(login.get("msg") or login.get("message") or "登录失败")
        return self._sign(session)

    def _userinfo(self, session):
        info = self._api(session, "/api/user/userinfo", {})
        if info.get("code") != 0:
            raise CheckinError(info.get("msg") or "登录状态已失效，请重新浏览器登录")
        return info.get("data") or {}

    def _sign(self, session):
        user = self._userinfo(session)
        if user.get("signUseToday"):
            return {"status": "already", "message": "今日已签到"}

        result = self._api(session, "/api/user/sign_use", {})
        if result.get("code") != 0:
            msg = str(result.get("msg") or result.get("message") or "签到失败")
            if "SIGN_USE_MULTY_TIMES" in msg.upper() or "MULTY" in msg.upper():
                return {"status": "already", "message": "今日已签到"}
            raise CheckinError(msg)
        data = result.get("data") or {}
        gained = data.get("addTraffic")
        days = data.get("haveContinueSignUseData")
        parts = ["签到成功"]
        if gained is not None:
            parts.append(f"获得 {_compact_bytes(gained)}")
        if days is not None:
            parts.append(f"连续 {days} 天")
        if data.get("extraReward"):
            parts.append("含额外奖励")
        return {"status": "success", "message": "，".join(parts), "data": data}

    def status_with_cookies(self, cookies):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                session = HttpSession(proxy=proxy)
                apply_cookies(session, cookies, self.account["url"])
                user = self._userinfo(session)
                signed = bool(user.get("signUseToday"))
                return {
                    "signed": signed,
                    "username": user.get("email"),
                    "message": "今日已签到" if signed else "今日未签到",
                }
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                continue
            except CheckinError:
                raise
        raise CheckinError(f"网络连接失败：{last_error}")

    def status_with_password(self):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                session = HttpSession(proxy=proxy)
                password_md5 = hashlib.md5(self.password.encode("utf-8")).hexdigest()
                login = self._api(session, "/api/user/login", {
                    "email": self.account.get("username", ""),
                    "password": password_md5,
                })
                if login.get("code") != 0:
                    raise CheckinError(login.get("msg") or "登录失败")
                user = self._userinfo(session)
                signed = bool(user.get("signUseToday"))
                return {
                    "signed": signed,
                    "username": user.get("email"),
                    "message": "今日已签到" if signed else "今日未签到",
                }
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                continue
            except CheckinError:
                raise
        raise CheckinError(f"网络连接失败：{last_error}")

    def run_with_cookies(self, cookies):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                session = HttpSession(proxy=proxy)
                apply_cookies(session, cookies, self.account["url"])
                return self._sign(session)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                continue
        raise CheckinError(f"网络连接失败：{last_error}")

    def validate_cookies(self, cookies):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                session = HttpSession(proxy=proxy)
                apply_cookies(session, cookies, self.account["url"])
                info = self._api(session, "/api/user/userinfo", {})
                if info.get("code") != 0:
                    raise CheckinError("登录状态无效，请重新登录")
                return info.get("data") or {}
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                continue
            except CheckinError:
                raise
        raise CheckinError(f"网络连接失败：{last_error}")


class ActionPanelProvider:
    """Login via the common /api/?action=login panel and discover check-in action."""

    provider_id = "action-panel"
    display_name = "订阅面板"

    KNOWN_ACTIONS = [
        "checkin", "check_in", "daily_checkin", "daily_check", "sign",
        "sign_in", "signin", "qiandao", "daily", "check",
        "get_checkin", "checkin_info", "sign_info", "daily_reward",
    ]

    def __init__(self, account, password):
        self.account = account
        self.password = password
        self.base = base_url(account["url"])
        self.custom_checkin_url = (account.get("checkin_url") or "").strip()

    def run(self):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                return self._run_with_session(HttpSession(proxy=proxy))
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                if proxy is None:
                    continue
                raise CheckinError(f"网络连接失败：{exc}")
            except CheckinError:
                raise
        raise CheckinError(f"网络连接失败：{last_error}")

    def _login(self, session):
        # Cloudflare's 5-second interstitial sets cookies on the first request.
        fetch_with_waf(session, self.base + "/login")
        query = urllib.parse.urlencode({
            "action": "login",
            "email": self.account.get("username", ""),
            "password": self.password,
        })
        status, body, headers = session.request("GET", self.base + "/api/?" + query, timeout=25)
        text = body.decode("utf-8", errors="replace")
        try:
            payload = json.loads(text)
        except Exception:
            # A redirect or HTML page may mean the login succeeded.
            if status == 200 and "Api Error!" not in text and "login" not in text.lower():
                return
            raise CheckinError(text.strip()[:200] or "登录失败")

        message = str(payload.get("message") or payload.get("msg") or "")
        if any(word in message for word in ("错误", "失败", "未登录", "登录失败")):
            raise CheckinError(message)
        if payload.get("error"):
            raise CheckinError(str(payload.get("error")))

    def _discover_actions(self, session, html):
        texts = [html]
        script_urls = re.findall(r'<script[^>]+src=["\']([^"\']+)["\']', html, re.I)
        for src in script_urls[:8]:
            try:
                full = urllib.parse.urljoin(self.base + "/", src)
                if urllib.parse.urlsplit(full).netloc != urllib.parse.urlsplit(self.base).netloc:
                    continue
                status, body, _ = session.request("GET", full, timeout=15)
                if status == 200 and len(body) < 2_000_000:
                    texts.append(body.decode("utf-8", errors="replace"))
            except Exception:
                continue

        scored = {}
        for text in texts:
            for m in re.finditer(r'(?:/api/\?action=|["\']action["\']\s*[:=]\s*["\']|action=)([A-Za-z0-9_]+)', text):
                action = m.group(1)
                around = text[max(0, m.start() - 180):m.end() + 180]
                score = 0
                low = action.lower()
                if any(k in low for k in ("checkin", "check_in", "sign", "daily", "qiandao", "reward")):
                    score += 5
                if any(k in around for k in ("签到", "领取", "每日")):
                    score += 10
                if score:
                    scored[action] = max(scored.get(action, 0), score)
        for action in self.KNOWN_ACTIONS:
            scored.setdefault(action, 1)
        return [a for a, _ in sorted(scored.items(), key=lambda item: (-item[1], item[0]))]

    @staticmethod
    def _is_error_text(text):
        low = text.lower()
        return (
            not text.strip()
            or "api error!" in low
            or "未登录" in text
            or "请先登录" in text
            or "登录过期" in text
            or "error" in low and "success" not in low
        )

    @staticmethod
    def _is_success_text(text):
        low = text.lower()
        return any(k in text for k in ("签到成功", "已签到", "已经签到", "领取成功", "签到完成")) or any(
            k in low for k in ("success", "already", "checked in", "checkin success")
        )

    def _try_endpoint(self, session, url, action_hint=""):
        headers = {
            "Referer": self.base + "/dashboard",
            "Origin": self.base,
            "Accept": "application/json, text/plain, */*",
        }
        # Some panels use GET for the check-in action and some use POST.
        for method in ("GET", "POST"):
            req_headers = dict(headers)
            data = None
            if method == "POST":
                data = b""
                req_headers["Content-Type"] = "application/x-www-form-urlencoded"
            status, body, _ = session.request(method, url, data=data, headers=req_headers, timeout=20)
            text = body.decode("utf-8", errors="replace").strip()
            if status != 200 or self._is_error_text(text):
                continue
            if "SIGN_USE_MULTY_TIMES" in text.upper() or "MULTY" in text.upper():
                return "今日已签到"

            parsed = None
            try:
                parsed = json.loads(text)
            except Exception:
                pass

            if isinstance(parsed, dict):
                message = str(parsed.get("message") or parsed.get("msg") or "")
                if "SIGN_USE_MULTY_TIMES" in message.upper() or "MULTY" in message.upper():
                    return "今日已签到"
                code = parsed.get("code")
                if any(word in message for word in ("错误", "失败", "未登录", "请先登录")):
                    continue
                if self._is_success_text(message) or parsed.get("success") is True or code in (0, 200):
                    return message or text[:200] or "签到成功"
                if not message and method == "POST":
                    return text[:200] or "签到成功"
                continue

            if self._is_success_text(text) or "签到" in action_hint:
                return text[:200] or "签到成功"
        return None

    def _checkin(self, session):
        fetch_with_waf(session, self.base + "/dashboard")
        try:
            status, dashboard_body, _ = session.request("GET", self.base + "/dashboard", timeout=25)
            dashboard = dashboard_body.decode("utf-8", errors="replace")
        except Exception:
            dashboard = ""

        candidates = []
        if self.custom_checkin_url:
            candidates.append(self.custom_checkin_url)
        for action in self._discover_actions(session, dashboard):
            candidates.append(f"{self.base}/api/?action={urllib.parse.quote(action)}")

        tried = set()
        for url in candidates:
            if url in tried:
                continue
            tried.add(url)
            message = self._try_endpoint(session, url, action_hint=url)
            if message:
                return {"status": "success" if "已签到" not in message else "already", "message": message}

        raise CheckinError("登录成功，但未发现可用的签到接口；请在编辑账号时填写签到接口地址")

    def _run_with_session(self, session):
        self._login(session)
        return self._checkin(session)

    @staticmethod
    def _is_login_page(status, text):
        low = text.lower()
        return (
            status != 200
            or 'id="login_submit"' in text
            or "id='login_submit'" in text
            or ("<form" in low and 'type="password"' in low and "签到" not in text)
        )

    def status_with_cookies(self, cookies):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                session = HttpSession(proxy=proxy)
                apply_cookies(session, cookies, self.account["url"])
                status, text, _ = fetch_with_waf(session, self.base + "/dashboard")
                if self._is_login_page(status, text):
                    raise CheckinError("登录状态已失效，请重新浏览器登录")
                compact = re.sub(r"\s+", "", text)
                if "今日已签到" in compact or "已签到" in compact:
                    return {"signed": True, "message": "今日已签到"}
                if "今日未签到" in compact or "未签到" in compact:
                    return {"signed": False, "message": "今日未签到"}
                return {"signed": None, "message": "未找到签到状态"}
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                continue
            except CheckinError:
                raise
        raise CheckinError(f"网络连接失败：{last_error}")

    def status_with_password(self):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                session = HttpSession(proxy=proxy)
                self._login(session)
                status, text, _ = fetch_with_waf(session, self.base + "/dashboard")
                if self._is_login_page(status, text):
                    raise CheckinError("登录状态已失效，请重新浏览器登录")
                compact = re.sub(r"\s+", "", text)
                if "今日已签到" in compact or "已签到" in compact:
                    return {"signed": True, "message": "今日已签到"}
                if "今日未签到" in compact or "未签到" in compact:
                    return {"signed": False, "message": "今日未签到"}
                return {"signed": None, "message": "未找到签到状态"}
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                continue
            except CheckinError:
                raise
        raise CheckinError(f"网络连接失败：{last_error}")

    def run_with_cookies(self, cookies):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                session = HttpSession(proxy=proxy)
                apply_cookies(session, cookies, self.account["url"])
                return self._checkin(session)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                continue
            except CheckinError:
                raise
        raise CheckinError(f"网络连接失败：{last_error}")

    def validate_cookies(self, cookies):
        last_error = None
        for proxy in (None, DEFAULT_PROXY):
            try:
                session = HttpSession(proxy=proxy)
                apply_cookies(session, cookies, self.account["url"])
                status, text, _ = fetch_with_waf(session, self.base + "/dashboard")
                if self._is_login_page(status, text):
                    raise CheckinError("登录状态无效，请重新登录")
                return {}
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
                continue
            except CheckinError:
                raise
        raise CheckinError(f"网络连接失败：{last_error}")


def provider_for(account, password):
    provider = account.get("provider")
    if provider in ("base64-panel", "wjkc"):
        return Base64PanelProvider(account, password)
    if provider == "action-panel":
        return ActionPanelProvider(account, password)
    raise CheckinError("暂不支持该订阅面板的自动签到")


def _safe_site_key(url):
    try:
        return site_key(url)
    except Exception:
        return ""


class CheckinManager:
    def __init__(self, app_dir):
        self.path = os.path.join(app_dir, "checkin.json")
        self.keychain = Keychain(KEYCHAIN_SERVICE, fallback_service=LEGACY_KEYCHAIN_SERVICE)
        self.session_keychain = Keychain(
            KEYCHAIN_SERVICE + ".session",
            fallback_service=LEGACY_KEYCHAIN_SERVICE + ".session",
        )
        self.lock = threading.RLock()
        self.accounts = []
        self._load()

    def _load(self):
        if not os.path.exists(self.path):
            self.accounts = []
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.accounts = data.get("accounts", []) if isinstance(data, dict) else []
        except Exception:
            self.accounts = []

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"accounts": self.accounts}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except Exception:
            pass

    @staticmethod
    def safe_account(account):
        out = dict(account)
        out.pop("password", None)
        out["password_saved"] = bool(account.get("password_saved"))
        out["session_saved"] = bool(account.get("session_saved"))
        return out

    def list_accounts(self):
        with self.lock:
            return [self.safe_account(a) for a in self.accounts]

    def find(self, account_id):
        for account in self.accounts:
            if account.get("id") == account_id:
                return account
        return None

    def find_for_save(self, data, resolved_username=""):
        account_id = (data.get("id") or "").strip()
        if account_id:
            return self.find(account_id)
        url = (data.get("url") or "").strip()
        if not url:
            return None
        site = _safe_site_key(url)
        if not site:
            return None
        candidates = [a for a in self.accounts if _safe_site_key(a.get("url", "")) == site]
        username = (resolved_username or data.get("username") or "").strip().lower()
        if username and username != "浏览器登录":
            for account in candidates:
                if (account.get("username") or "").strip().lower() == username:
                    return account
        return None

    @staticmethod
    def _extract_site_title(html, fallback_host):
        m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()
            title = re.sub(r"^(?:登录|登入|Sign\s*In|Login)\s*[-–—|·:]\s*", "", title, flags=re.I).strip()
            if title and len(title) <= 40:
                return title
        return fallback_host or "订阅面板"

    def detect_provider(self, url):
        parsed = parse_url(url)
        host = (parsed.hostname or "").lower()
        origin = f"{parsed.scheme}://{parsed.netloc}"

        def inspect(session):
            # 1. Probe base64-wrapped JSON API protocol (/api/user/userinfo).
            try:
                wrapped = json.dumps({"data": _b64_encode("{}")}).encode("utf-8")
                st, body, _ = session.request(
                    "POST", origin + "/api/user/userinfo", data=wrapped,
                    headers={"Content-Type": "application/json", "Origin": origin, "Referer": origin + "/"},
                    timeout=10,
                )
                if st == 200:
                    outer = json.loads(body.decode("utf-8"))
                    if isinstance(outer, dict) and isinstance(outer.get("data"), str):
                        inner = json.loads(_b64_decode(outer["data"]))
                        if isinstance(inner, dict) and "code" in inner:
                            st_home, home_body, _ = session.request("GET", origin + "/", timeout=10)
                            home_text = home_body.decode("utf-8", errors="replace") if st_home == 200 else ""
                            title = self._extract_site_title(home_text, host)
                            return {"provider": "base64-panel", "name": title, "host": host}
            except Exception:
                pass

            # 2. Inspect HTML signatures for common panel types.
            status, body, _ = session.request("GET", origin + "/", timeout=12)
            text = body.decode("utf-8", errors="replace")
            title = self._extract_site_title(text, host)
            if "/api/user/sign_use" in text or "/api/user/userinfo" in text:
                return {"provider": "base64-panel", "name": title, "host": host}
            if "/api/?action=login" in text or 'id="login_submit"' in text or "id='login_submit'" in text:
                return {"provider": "action-panel", "name": title, "host": host}
            # Also inspect /login for action-panel templates that redirect or render login separately.
            st_login, login_body, _ = session.request("GET", origin + "/login", timeout=12)
            login_text = login_body.decode("utf-8", errors="replace")
            if st_login == 200 and (
                "/api/?action=login" in login_text
                or 'id="login_submit"' in login_text
                or "id='login_submit'" in login_text
            ):
                login_title = self._extract_site_title(login_text, title)
                return {"provider": "action-panel", "name": login_title, "host": host}
            return None

        for proxy in (None, DEFAULT_PROXY):
            try:
                result = inspect(HttpSession(proxy=proxy))
                if result:
                    return result
            except Exception:
                continue
        raise CheckinError("暂未识别该订阅面板，请确认网址是否可访问或更新识别规则")

    def save_account(self, data):
        with self.lock:
            url = (data.get("url") or "").strip()
            if not url:
                raise CheckinError("请输入订阅网址")
            existing = self.find_for_save(data)
            if existing is None:
                account_id = base64.urlsafe_b64encode(os.urandom(12)).decode().rstrip("=")
                candidate = {
                    "id": account_id,
                    "created_at": int(time.time()),
                    "last_attempt_date": "",
                    "last_success_date": "",
                    "last_attempt_at": 0,
                    "last_status": "never",
                    "last_message": "尚未签到",
                }
            else:
                account_id = existing["id"]
                candidate = dict(existing)

            detected = self.detect_provider(url)
            candidate["url"] = url
            candidate["provider"] = detected["provider"]
            candidate["provider_name"] = detected["name"]
            candidate["name"] = (data.get("name") or detected["name"] or "订阅账号").strip()
            candidate["username"] = (data.get("username") or "").strip()
            candidate["enabled"] = bool(data.get("enabled", True))
            candidate["checkin_url"] = (data.get("checkin_url") or "").strip()
            if not candidate["username"]:
                raise CheckinError("请输入账号")

            password = data.get("password") or ""
            if password:
                self.keychain.set_password(account_id, password)
                candidate["password_saved"] = True
            if not candidate.get("password_saved"):
                raise CheckinError("请输入密码，或使用浏览器登录")
            candidate["auth_mode"] = "password"

            if existing is None:
                self.accounts.append(candidate)
            else:
                self.accounts = [candidate if a.get("id") == account_id else a for a in self.accounts]
            self._save()
            return self.safe_account(candidate)

    def save_session_account(self, data):
        with self.lock:
            url = (data.get("url") or "").strip()
            cookies = data.get("cookies") or []
            if not url:
                raise CheckinError("请输入订阅网址")
            if not cookies:
                raise CheckinError("没有捕获到登录 Cookie，请确认已经完成登录")

            detected = self.detect_provider(url)
            probe = {
                "url": url,
                "provider": detected["provider"],
                "checkin_url": (data.get("checkin_url") or "").strip(),
            }
            provider = provider_for(probe, "")
            validated = None
            if hasattr(provider, "validate_cookies"):
                validated = provider.validate_cookies(cookies)

            validated_email = ""
            if isinstance(validated, dict) and validated.get("email"):
                validated_email = str(validated.get("email")).strip()
            input_username = (data.get("username") or "").strip()
            resolved_username = validated_email or input_username

            existing = self.find_for_save(data, resolved_username=resolved_username)
            if existing is None:
                account_id = base64.urlsafe_b64encode(os.urandom(12)).decode().rstrip("=")
                candidate = {
                    "id": account_id,
                    "created_at": int(time.time()),
                    "last_attempt_date": "",
                    "last_success_date": "",
                    "last_attempt_at": 0,
                    "last_status": "never",
                    "last_message": "尚未签到",
                }
            else:
                account_id = existing["id"]
                candidate = dict(existing)

            candidate["url"] = url
            candidate["provider"] = detected["provider"]
            candidate["provider_name"] = detected["name"]
            candidate["name"] = (data.get("name") or candidate.get("name") or detected["name"] or "订阅账号").strip()
            if validated_email:
                candidate["username"] = validated_email
            elif input_username:
                candidate["username"] = input_username
            else:
                candidate["username"] = candidate.get("username") or "浏览器登录"
            candidate["enabled"] = bool(data.get("enabled", candidate.get("enabled", True)))
            candidate["checkin_url"] = (data.get("checkin_url") or candidate.get("checkin_url") or "").strip()
            candidate["auth_mode"] = "session"

            self.session_keychain.set_password(account_id, json.dumps(cookies, ensure_ascii=False))
            candidate["session_saved"] = True
            candidate["last_message"] = "浏览器登录信息已保存"

            if existing is None:
                self.accounts.append(candidate)
            else:
                self.accounts = [candidate if a.get("id") == account_id else a for a in self.accounts]
            self._save()
            return self.safe_account(candidate)

    def set_enabled(self, account_id, enabled):
        with self.lock:
            account = self.find(account_id)
            if not account:
                raise CheckinError("账号不存在")
            account["enabled"] = bool(enabled)
            self._save()
            return self.safe_account(account)

    def delete_account(self, account_id):
        with self.lock:
            account = self.find(account_id)
            if not account:
                raise CheckinError("账号不存在")
            self.accounts = [a for a in self.accounts if a.get("id") != account_id]
            self.keychain.delete_password(account_id)
            self.session_keychain.delete_password(account_id)
            self._save()
            return True

    def _query_status_unlocked(self, account, credential):
        if account.get("auth_mode") == "session" and account.get("session_saved"):
            cookies = json.loads(credential)
            provider = provider_for(account, "")
            return provider.status_with_cookies(cookies)
        provider = provider_for(account, credential)
        return provider.status_with_password()

    def _read_credential(self, account):
        if account.get("auth_mode") == "session" and account.get("session_saved"):
            return self.session_keychain.get_password(account["id"])
        return self.keychain.get_password(account["id"])

    def _apply_status(self, account, status):
        signed = status.get("signed")
        account["signed_today"] = signed
        account["status_checked_at"] = int(time.time())
        if status.get("username"):
            account["username"] = status["username"]
        if signed is True:
            account["last_status"] = "already"
            account["last_message"] = "今日已签到"
            account["last_success_date"] = local_date_str()
        elif signed is False:
            account["last_status"] = "pending"
            account["last_message"] = "今日未签到"
        else:
            account["last_message"] = status.get("message") or "未找到签到状态"

    def refresh_account(self, account_id, auto_checkin=True):
        with self.lock:
            account = self.find(account_id)
            if not account:
                raise CheckinError("账号不存在")
            acc_copy = dict(account)
            credential = self._read_credential(acc_copy)
        status = self._query_status_unlocked(acc_copy, credential)
        should_checkin = False
        with self.lock:
            account = self.find(account_id)
            if not account:
                raise CheckinError("账号不存在")
            self._apply_status(account, status)
            self._save()
            should_checkin = bool(auto_checkin and status.get("signed") is False and account.get("enabled", True))
            safe = self.safe_account(account)
        if should_checkin:
            run_res = self.run_account(account_id, allow_disabled=False, skip_status_check=True)
            return {
                "account": run_res["account"],
                "status": status,
                "auto_checkin": run_res["result"],
            }
        return {"account": safe, "status": status}

    def refresh_all(self, auto_checkin=True):
        with self.lock:
            snapshot = [dict(a) for a in self.accounts]
        if not snapshot:
            return []

        def _one(acc):
            try:
                return self.refresh_account(acc["id"], auto_checkin=auto_checkin)
            except Exception as exc:
                return {"account": self.safe_account(acc), "error": str(exc)}

        if len(snapshot) == 1:
            return [_one(snapshot[0])]
        with ThreadPoolExecutor(max_workers=min(4, len(snapshot))) as pool:
            return list(pool.map(_one, snapshot))

    def run_account(self, account_id, allow_disabled=False, skip_status_check=False):
        with self.lock:
            account = self.find(account_id)
            if not account:
                raise CheckinError("账号不存在")
            if not account.get("enabled") and not allow_disabled:
                raise CheckinError("该账号未启用自动签到")
            acc_copy = dict(account)
            credential = self._read_credential(acc_copy)

        if not skip_status_check:
            try:
                current = self._query_status_unlocked(acc_copy, credential)
                if current.get("signed") is True:
                    with self.lock:
                        account = self.find(account_id)
                        if account:
                            self._apply_status(account, current)
                            self._save()
                            safe = self.safe_account(account)
                        else:
                            safe = self.safe_account(acc_copy)
                    return {"account": safe, "result": {
                        "ok": True, "status": "already", "message": "今日已签到"
                    }}
            except Exception:
                # Signing itself will still report a useful network/login error.
                pass

        attempt_date = local_date_str()
        attempt_ts = int(time.time())
        err_msg = None
        result = None
        try:
            if acc_copy.get("auth_mode") == "session" and acc_copy.get("session_saved"):
                cookies = json.loads(credential)
                provider = provider_for(acc_copy, "")
                result = provider.run_with_cookies(cookies)
            else:
                provider = provider_for(acc_copy, credential)
                result = provider.run()
        except Exception as exc:
            message = str(exc)
            if acc_copy.get("auth_mode") == "session" and any(
                key in message for key in ("UNLOGIN", "未登录", "登录状态", "登录过期", "请先登录")
            ):
                message = "登录状态已失效，请重新浏览器登录"
            err_msg = message

        with self.lock:
            account = self.find(account_id)
            if not account:
                raise CheckinError("账号不存在")
            account["last_attempt_date"] = attempt_date
            account["last_attempt_at"] = attempt_ts
            account["status_checked_at"] = attempt_ts
            if err_msg is None:
                account["last_status"] = result.get("status", "success")
                account["last_message"] = result.get("message", "签到成功")
                if result.get("status") in ("success", "already"):
                    account["signed_today"] = True
                    account["last_success_date"] = local_date_str()
            else:
                account["last_status"] = "failed"
                account["last_message"] = err_msg
            self._save()
            return {"account": self.safe_account(account), "result": {
                "ok": account["last_status"] in ("success", "already"),
                "status": account["last_status"],
                "message": account["last_message"],
            }}

    def run_all(self, force=False):
        results = []
        with self.lock:
            snapshot = list(self.accounts)
        for account in snapshot:
            if not account.get("enabled"):
                continue
            if not force and account.get("last_success_date") == local_date_str():
                continue
            try:
                results.append(self.run_account(account["id"]))
            except Exception as exc:
                results.append({"account": self.safe_account(account), "result": {
                    "ok": False, "status": "failed", "message": str(exc)
                }})
        return results

    def run_due(self):
        results = []
        with self.lock:
            snapshot = list(self.accounts)
        for account in snapshot:
            if not account.get("enabled"):
                continue
            if account.get("last_attempt_date") == local_date_str():
                continue
            try:
                results.append(self.run_account(account["id"]))
            except Exception as exc:
                results.append({"account": self.safe_account(account), "result": {
                    "ok": False, "status": "failed", "message": str(exc)
                }})
        return results

    def auto_loop(self, stop_event):
        # Let the app and Clash backend fully start before the first check-in.
        if stop_event.wait(5):
            return
        while not stop_event.is_set():
            try:
                self.run_due()
            except Exception:
                pass
            if stop_event.wait(1800):
                return
