"""Official Oura code flow. No OAuth credentials in argv, files, stdout or error messages."""
from __future__ import annotations

import base64
import ctypes as C
import hashlib
import http.client
import http.server
import json
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

AUTHORIZE_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
REDIRECT_URI = "http://localhost:8765/callback"
USER_AGENT = "LocalRingDaily/1.0"
SERVICE = b"local.oura-tracker-agent"
ACCOUNT = b"daily"


PAGES = {
    "/": """个人戒指日报

仅供本人查看 Oura 睡眠、准备度和活动趋势。此页面仅在本机授权期间可用。
隐私说明 http://localhost:8765/privacy
使用条款 http://localhost:8765/terms
""",
    "/privacy": """隐私说明

仅申请 Oura daily 权限，读取睡眠时长与评分、夜间心率和 HRV、准备度、温度偏差及活动汇总等数据，用于计算个人基线、生成日报、看板和周报。
所需记录存入本机 SQLite，日报、看板与周报保存在本机文件中。应用密钥和授权令牌存入 macOS 钥匙串。脚本默认不发送报告。若另行配置推送，内容可能经过所选平台及模型服务，也可能显示在通知中。
本机数据保留至本人删除。停用后可删除数据库、报告和专用钥匙串条目，并在 Oura 的已连接应用中撤销授权。撤销不会自动删除已有记录。
""",
    "/terms": """使用条款

仅供本人自用，与 Oura 无隶属关系，未经其官方背书。数据仅供个人观察，无医疗用途，不能作为诊断或治疗依据。
更新依赖戒指与 Oura App 同步、有效会员和授权、官方接口、网络及本机运行状态，数据可能延迟、缺失或修订。
如已设置定时任务，可在相应平台停用。可在 Oura 撤销授权。已有本机数据需另行删除。
""",
}


class Problem(Exception):
    """Only fixed, safe-to-display messages belong here."""
    def __init__(self, message, status=4, category="exchange"):
        super().__init__(message)
        self.status = status
        self.category = category


class Keychain:
    """One non-synchronizing, generic password in the user's default macOS keychain."""
    def __init__(self, interactive=False):
        if sys.platform != "darwin":
            raise Problem("请在已授权的 Mac 上运行。", 2)
        self.sec = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
        self.cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.cf.CFRelease.argtypes = [C.c_void_p]
        self.cf.CFRelease.restype = None
        u, p, s = C.c_uint32, C.c_void_p, C.c_char_p
        common = [p, u, s, u, s]
        self.sec.SecKeychainFindGenericPassword.argtypes = common + [C.POINTER(u), C.POINTER(p), C.POINTER(p)]
        self.sec.SecKeychainAddGenericPassword.argtypes = common + [u, p, C.POINTER(p)]
        self.sec.SecKeychainItemModifyAttributesAndData.argtypes = [p, p, u, p]
        self.sec.SecKeychainItemFreeContent.argtypes = [p, p]
        self.sec.SecKeychainSetUserInteractionAllowed.argtypes = [C.c_ubyte]
        if not interactive:
            self.check(self.sec.SecKeychainSetUserInteractionAllowed(0))
        self.args = (None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT)

    @staticmethod
    def check(code):
        if code:
            raise Problem("无法访问本机钥匙串，请解锁 Mac 并检查访问权限。", 2, "keychain")

    def read(self):
        size, data = C.c_uint32(), C.c_void_p()
        rc = self.sec.SecKeychainFindGenericPassword(*self.args, C.byref(size), C.byref(data), None)
        if rc == -25300:
            return None
        self.check(rc)
        try:
            value = json.loads(C.string_at(data, size.value))
        finally:
            self.sec.SecKeychainItemFreeContent(None, data)
        required = ["client_id", "client_secret"]
        if not isinstance(value, dict) or value.get("stage") != "client":
            required += ["access_token", "refresh_token"]
        if not isinstance(value, dict) or not all(isinstance(value.get(k), str) and value[k] for k in required):
            raise Problem("钥匙串授权信息不完整，请重新授权。", 2, "keychain")
        return value

    def save(self, value):
        blob = json.dumps(value, separators=(",", ":")).encode()
        item = C.c_void_p()
        rc = self.sec.SecKeychainFindGenericPassword(*self.args, None, None, C.byref(item))
        if rc == -25300:
            self.check(self.sec.SecKeychainAddGenericPassword(*self.args, len(blob), blob, None))
        else:
            self.check(rc)
            try:
                self.check(self.sec.SecKeychainItemModifyAttributesAndData(item, None, len(blob), blob))
            finally:
                self.cf.CFRelease(item)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_json(url, *, token=None, form=None):
    # Never forward Authorization or the client secret through an HTTP redirect.
    if urllib.parse.urlsplit(url).netloc != "api.ouraring.com" or not url.startswith("https://"):
        raise Problem("已停止非官方接口请求。")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = None
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        body = urllib.parse.urlencode(form).encode()
    request = urllib.request.Request(url, data=body, headers=headers)
    opener = urllib.request.build_opener(NoRedirect())
    for attempt in range(3):
        try:
            with opener.open(request, timeout=15) as response:
                if response.status != 200:
                    raise Problem("Oura 响应不完整，请稍后重试。")
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise Problem("Oura 响应过大，本次同步已停止。")
                obj = json.loads(raw)
                if not isinstance(obj, dict):
                    raise ValueError
                return obj
        except urllib.error.HTTPError as error:
            code = error.code
            delay = error.headers.get("Retry-After", "") if error.headers else ""
            error.close()
            if code == 401 or (form is not None and code in (400, 422)):
                raise Problem("Oura 授权无效或已过期，请在本机重新授权。", 2, "exchange" if form is not None else "expired") from None
            if code in (403, 426):
                raise Problem("Oura 拒绝访问，请核对会员状态、daily 权限和网络。", 2, "denied") from None
            if code == 429 and (not delay.isdigit() or int(delay) > 8 or attempt == 2):
                raise Problem("Oura 请求受限，请稍后重试。") from None
            if form is not None or attempt == 2 or (code != 429 and code < 500):
                raise Problem(f"Oura 请求失败（HTTP {code}），请稍后重试。") from None
            time.sleep(int(delay) if code == 429 else 2 ** attempt)
        except (OSError, http.client.HTTPException):
            # Refresh tokens are single-use. Do not retry a potentially consumed grant.
            if attempt == 2 or form is not None:
                raise Problem("无法连接 Oura，请检查网络后重试。", 4, "network") from None
            time.sleep(2 ** attempt)
        except ValueError:
            raise Problem("Oura 返回格式异常，未使用本地旧数据。") from None


# Fixed messages only. The callback never echoes query strings or OAuth responses.
FINISH_MESSAGES = {
    "callback": "Oura 未同意本次授权，或回调信息无效。",
    "exchange": "Oura 换取或续期令牌失败，请检查应用资料与回调设置。",
    "network": "连接 Oura 失败，请检查网络再试。",
    "denied": "Oura 拒绝访问，请检查会员、应用权限及网络。",
    "scope_missing": "授权结果没有包含 daily，请在官方页面确认每日汇总权限。",
    "scope_extra": "授权结果包含额外权限，已停止。请在 Oura 确认仅选择 daily。",
    "scope_format": "Oura 权限返回格式无法确认，已停止。",
    "keychain": "无法在本机钥匙串保存或核验授权，请检查钥匙串访问权限。",
    "unknown": "本机处理异常，未能确认授权。",
}


def finish_message(result):
    if result is True:
        return "Oura 授权已保存至本机钥匙串，可关闭此页。"
    return FINISH_MESSAGES.get(result.category, FINISH_MESSAGES["unknown"])


def validate_scope(value):
    # A missing scope parameter is permitted when identical to the requested grant.
    # Explicitly present, empty grants must fail. Only daily can grant access to data.
    if value is None:
        return
    if isinstance(value, str):
        value = value.strip()
        if value.startswith("["):
            try:
                value = json.loads(value)
            except ValueError:
                raise Problem(FINISH_MESSAGES["scope_format"], 2, "scope_format") from None
        else:
            value = value.replace(",", " ").split()
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise Problem(FINISH_MESSAGES["scope_format"], 2, "scope_format")
    # Oura can namespace the same grant in responses. Never strip arbitrary prefixes.
    names = {"daily" if v.strip() == "extapi:daily" else v.strip() for v in value}
    if "daily" not in names:
        raise Problem(FINISH_MESSAGES["scope_missing"], 2, "scope_missing")
    if names != {"daily"}:
        raise Problem(FINISH_MESSAGES["scope_extra"], 2, "scope_extra")


def exchange(store, client, grant):
    form = {key: client[key] for key in ("client_id", "client_secret")}
    response = request_json(TOKEN_URL, form={**form, **grant})
    for field in ("scope", "scopes"):
        if field in response:
            validate_scope(response[field])
    if (not all(isinstance(response.get(k), str) and response[k] for k in ("access_token", "refresh_token"))
            or not str(response.get("expires_in", "")).isdigit() or int(response["expires_in"]) <= 0
            or str(response.get("token_type", "bearer")).lower() != "bearer"):
        raise Problem("Oura 未返回有效的自动续期授权，请重新授权。", 2)
    entry = dict(form, access_token=response["access_token"], refresh_token=response["refresh_token"],
                 expires_at=int(time.time()) + int(response["expires_in"]))
    store.save(entry)
    if store.read() != entry:
        raise Problem(FINISH_MESSAGES["keychain"], 2, "keychain")
    return entry


class Session:
    def __init__(self, store):
        self.store = store
        self.entry = store.read()
        if not self.entry or self.entry.get("stage") == "client":
            raise Problem("尚未完成 Oura 授权，请在本机打开「连接 Oura.command」。", 2)
        self.renewed = False

    def renew(self):
        self.entry = exchange(self.store, self.entry, {
            "grant_type": "refresh_token", "refresh_token": self.entry["refresh_token"]})
        self.renewed = True

    def get(self, url):
        if time.time() >= self.entry.get("expires_at", 0) - 300:
            self.renew()
        try:
            return request_json(url, token=self.entry["access_token"])
        except Problem as exc:
            if self.renewed or exc.category != "expired":
                raise
            self.renew()
            return request_json(url, token=self.entry["access_token"])


def hidden_input(label):
    # macOS hidden input, captured only in-process. No shell interpolation, clipboard read or logs.
    script = ('text returned of (display dialog "请从本人 Oura 开发者应用复制 ' + label +
              '，只在此处粘贴。" default answer "" with title "连接 Oura · 本机钥匙串" '
              'buttons {"取消", "继续"} default button "继续" cancel button "取消" with hidden answer)')
    r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, timeout=600)
    v = r.stdout.decode().strip()
    if r.returncode != 0 or not v or len(v) > 1024 or not v.isascii() or any(c.isspace() for c in v):
        raise Problem("已取消或未输入有效的应用资料。", 2)
    return v


def authorization_url(client_id, state, verifier):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT_URI, "scope": "daily",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})


def callback(path, state):
    uri = urllib.parse.urlsplit(path)
    if uri.path != "/callback" or uri.netloc or uri.scheme:
        return None
    params = urllib.parse.parse_qs(uri.query, keep_blank_values=True)
    if len(params.get("state", [])) != 1 or not secrets.compare_digest(params["state"][0].encode(), state.encode()):
        return None
    if "error" in params:
        raise Problem(FINISH_MESSAGES["callback"], 2, "callback")
    for scope in params.get("scope", []) + params.get("scopes", []):
        validate_scope(scope)
    codes = params.get("code", [])
    return codes[0] if len(codes) == 1 and codes[0] else None


def authorize(store, replace=False):
    current = store.read()
    client = current if current and not replace else {
        "client_id": hidden_input("Client ID"), "client_secret": hidden_input("Client Secret")}
    # Keep only app credentials if consent fails so the owner need not paste them again.
    # Do not overwrite an existing usable authorization until a new grant passes every check.
    if current is None or current.get("stage") == "client":
        pending = dict(client, stage="client")
        store.save(pending)
        if store.read() != pending:
            raise Problem(FINISH_MESSAGES["keychain"], 2, "keychain")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    url = authorization_url(client["client_id"], state, verifier)
    result = []

    class Server(http.server.HTTPServer):
        def handle_error(self, *args):
            pass  # never print the callback or an HTTP exception

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass

        def reply(self, status, msg, location=None):
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(msg.encode())))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(msg.encode())

        def do_HEAD(self):
            if self.headers.get("Host", "").lower() == "localhost:8765" and self.path in PAGES:
                return self.reply(200, PAGES[self.path])
            self.reply(404, "")

        def do_GET(self):
            if self.headers.get("Host", "").lower() != "localhost:8765":
                return self.reply(400, "地址不匹配。")
            if self.path in PAGES:
                return self.reply(200, PAGES[self.path])
            if self.path == "/start":
                return self.reply(302, "", url)
            if self.path == "/finished" and result:
                self.server.finished = True
                return self.reply(200, finish_message(result[0]))
            try:
                code = callback(self.path, state)
                if not code or result:
                    return self.reply(400, "此请求无效。")
                exchange(store, client, {"grant_type": "authorization_code", "redirect_uri": REDIRECT_URI,
                                         "code": code, "code_verifier": verifier})
                result.append(True)
            except Problem as exc:
                result.append(exc)
            except Exception:
                result.append(Problem(FINISH_MESSAGES["unknown"], 2, "unknown"))
            self.reply(303, "", "/finished")

    with Server(("127.0.0.1", 8765), Handler) as server:
        server.timeout = 1
        if subprocess.run(["/usr/bin/open", "http://localhost:8765/start"], capture_output=True).returncode:
            raise Problem("未能打开系统浏览器，请检查本机浏览器。", 2)
        deadline = time.monotonic() + 600
        while not result and time.monotonic() < deadline:
            server.handle_request()
        if not result:
            raise Problem("本次授权超时，请重新连接。", 2)
        deadline = time.monotonic() + 3
        while not getattr(server, "finished", False) and time.monotonic() < deadline:
            server.handle_request()
    if result[0] is not True:
        raise result[0]
