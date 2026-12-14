# -*- coding: utf-8 -*-
"""SSHPilot HTTP + WebSocket 服务（标准库 http.server，无 Web 框架依赖）。

认证分两层：
1. 部署层 HTTP Basic（可选，`--password` 开启）—— 挡在网络入口，防止整站被裸访问
2. 应用层账号（必定开启）—— 每个账号只看得到自己的主机、指令、审计与设置

启动:
    python run.py                                   # http://127.0.0.1:8790
    python run.py --host 0.0.0.0 --password 口令     # 内网访问（额外加一层 Basic）
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import socket
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import crypto, metrics, presets, sshpool, ws
from .store import DEFAULT_PASSWORD, DEFAULT_USER, Store

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
WEB_DIR = os.path.join(ROOT_DIR, "web")
DATA_DIR = os.environ.get("SSHPILOT_DATA", os.path.join(ROOT_DIR, "data"))
DB_PATH = os.path.join(DATA_DIR, "sshpilot.db")

MAX_JSON = 1 << 20
MAX_UPLOAD = 128 * 1024 * 1024
REALM = "SSHPilot"
COOKIE_NAME = "sp_session"

SETTING_DEFAULTS = {
    "read_only": False,
    "confirm_danger": True,
    "theme": "dark",
    "font_size": 13,
    "tab_retry": True,
    "monitor_interval": 3,
}

# 是否允许「不登录直接用」。可用 --no-guest 关闭。
GUEST_ENABLED = True


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def lan_addresses() -> list[str]:
    """列出本机可用于局域网访问的 IPv4 地址，默认出口地址排在最前。"""
    out: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                out.append(ip)
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith("127.") or ip.startswith("169.254.") or ip in out:
                continue
            out.append(ip)
    except OSError:
        pass
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "sshpilot/1.1"
    protocol_version = "HTTP/1.1"
    store: Store = None      # type: ignore[assignment]
    pool: sshpool.SessionPool = None   # type: ignore[assignment]
    auth_token: str = ""      # 部署层 Basic 口令（空表示不启用）

    # ------------------------------------------------------------ 基础
    def log_message(self, fmt, *args):
        pass

    def handle_one_request(self):
        """浏览器/代理主动断开是常态，不要把 ConnectionReset 打成堆栈。"""
        try:
            super().handle_one_request()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection = True

    def _send(self, status: int, body: bytes, ctype: str, extra=None):
        extra = list(extra or [])
        has_cache = any(k.lower() == "cache-control" for k, _ in extra)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if not has_cache:
            self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        cookie = getattr(self, "_pending_cookie", "")
        if cookie:
            self.send_header("Set-Cookie", cookie)
            self._pending_cookie = ""
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, data, status: int = 200, extra=None):
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", extra)

    def error(self, err: ApiError):
        self.json({"ok": False, "error": err.message, "code": err.code}, err.status)

    def read_json(self, limit: int = MAX_JSON) -> dict:
        raw = self._body()
        if len(raw) > limit:
            raise ApiError("请求体过大", 413, "too_large")
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError("JSON 解析失败", 400, "bad_json")
        if not isinstance(data, dict):
            raise ApiError("请求体必须是 JSON 对象", 400, "bad_json")
        return data

    def _body(self) -> bytes:
        """确保请求体被完整读走。

        HTTP/1.1 是长连接：handler 不读 body，残留的 `{}` 会被当作下一个请求的
        请求行，导致后续请求莫名返回 501 Unsupported method。
        所以统一在入口把 body 读成缓冲区，各个接口按需解析。
        """
        if not getattr(self, "_body_loaded", False):
            length = int(self.headers.get("Content-Length") or 0)
            hard_cap = MAX_UPLOAD + 1 << 20
            if length > hard_cap:
                raise ApiError("请求体过大", 413, "too_large")
            self._body_raw = self.rfile.read(length) if length else b""
            self._body_loaded = True
        return self._body_raw

    # ------------------------------------------------------------ 入口
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method: str):
        parsed = urlparse(self.path)
        path = parsed.path
        self.query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        self._pending_cookie = ""
        self._body_loaded = False
        self._body_raw = b""
        try:
            # 先把请求体读干净，否则长连接下残留字节会让下一个请求变成 501
            if method in ("POST", "PUT", "PATCH", "DELETE"):
                self._body()
            if not self.check_basic():
                return
            self.user = self.load_user()
            if path == "/ws/term":
                return self.ws_term()
            if path.startswith("/api/"):
                return self.handle_api(method, path)
            return self.serve_static(path)
        except ApiError as e:
            self.error(e)
        except BrokenPipeError:
            pass
        except Exception:
            traceback.print_exc()
            try:
                self.error(ApiError("服务器内部错误", 500, "internal"))
            except Exception:
                pass

    # ------------------------------------------------------------ 部署层 Basic
    def _basic_ok(self) -> bool:
        token = self.auth_token
        if not token:
            return True
        given = ""
        raw = self.headers.get("Authorization") or ""
        if raw.lower().startswith("basic "):
            try:
                decoded = base64.b64decode(raw[6:].strip()).decode("utf-8", "replace")
            except Exception:
                decoded = ""
            if ":" in decoded:
                given = decoded.split(":", 1)[1]
        if not given and self.query.get("token"):
            given = self.query["token"]
        if given and hmac.compare_digest(given, token):
            self._pending_cookie = f"sp_auth={self._basic_cookie()}; Path=/; HttpOnly; SameSite=Strict"
            return True
        return self._basic_cookie_ok()

    def _basic_cookie(self) -> str:
        return hashlib.sha256(("sshpilot-cookie:" + self.auth_token).encode()).hexdigest()[:32]

    def _basic_cookie_ok(self) -> bool:
        if not self.auth_token:
            return False
        jar = self._cookies()
        given = jar.get("sp_auth", "")
        return bool(given) and hmac.compare_digest(given, self._basic_cookie())

    def check_basic(self) -> bool:
        if self._basic_ok():
            return True
        body = json.dumps({"ok": False, "error": "需要访问口令", "code": "unauthorized"},
                          ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(401)
            self.send_header("WWW-Authenticate", f'Basic realm="{REALM}", charset="UTF-8"')
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except OSError:
            pass
        return False

    # ------------------------------------------------------------ 会话
    def _cookies(self) -> dict:
        jar = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                jar[k.strip()] = v.strip()
        return jar

    def load_user(self):
        token = self._cookies().get(COOKIE_NAME, "")
        return self.store.session_user(token) if token else None

    def require_user(self):
        if self.user is None:
            raise ApiError("请先登录", 401, "unauthorized")
        return self.user

    def _session_cookie(self, token: str) -> str:
        return (f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; "
                f"Max-Age={60 * 60 * 24 * 14}")

    def _drop_cookie(self) -> str:
        return f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"

    def client_ip(self) -> str:
        return (self.headers.get("X-Forwarded-For") or self.client_address[0] or "")[:64]

    # ------------------------------------------------------------ API 路由
    def handle_api(self, method: str, path: str):
        route = f"{method} {path}"
        fn = ROUTES.get(route)
        if fn is not None:
            return fn(self)
        for pattern, func in REGEX_ROUTES:
            m = pattern.match(route)
            if m:
                return func(self, *m.groups())
        raise ApiError("接口不存在", 404, "not_found")

    # ---- 账号
    def api_register(self):
        data = self.read_json()
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        try:
            row = self.store.create_user(username, password)
        except ValueError as e:
            raise ApiError(str(e), 422, "invalid")
        token = self.store.new_session(row["id"], self.client_ip(),
                                       self.headers.get("User-Agent", ""))
        self.json({"ok": True, "user": self.store.public_user(row)},
                  201, [("Set-Cookie", self._session_cookie(token))])

    def api_login(self):
        data = self.read_json()
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        try:
            row = self.store.authenticate(username, password)
        except PermissionError as e:
            raise ApiError(str(e), 403, "disabled")
        if row is None:
            time.sleep(0.12)          # 抹平时间差，避免用户名枚举
            raise ApiError("用户名或密码错误", 401, "unauthorized")
        self.store.touch_login(row["id"])
        token = self.store.new_session(row["id"], self.client_ip(),
                                       self.headers.get("User-Agent", ""))
        self.json({"ok": True, "user": self.store.public_user(row)},
                  200, [("Set-Cookie", self._session_cookie(token))])

    def api_guest(self):
        """不注册也能用：发一个匿名账号 + 会话，数据照样保存，只是不绑密码。

        同一浏览器靠 14 天有效的 sp_session 保持身份，所以下次打开还在。
        想换设备同步时再注册/登录即可。
        """
        if not GUEST_ENABLED:
            raise ApiError("已关闭游客模式，请注册或登录", 403, "guest_disabled")
        self.store.cleanup_guests()
        row = self.store.create_guest()
        token = self.store.new_session(row["id"], self.client_ip(),
                                       self.headers.get("User-Agent", ""))
        self.json({"ok": True, "user": self.store.public_user(row),
                   "message": "已进入游客模式，注册后可跨设备同步"},
                  201, [("Set-Cookie", self._session_cookie(token))])

    def api_logout(self):
        jar = self._cookies()
        if jar.get(COOKIE_NAME):
            self.store.drop_session(jar[COOKIE_NAME])
        self.json({"ok": True}, 200, [("Set-Cookie", self._drop_cookie())])

    def api_me(self):
        self.json({"ok": True, "user": self.store.public_user(self.user),
                   "settings": self._settings(),
                   "engine": self._engine()})

    def api_password(self):
        user = self.require_user()
        if user["role"] == "guest":
            raise ApiError("游客账号没有密码。注册一个账号即可设置密码并跨设备同步",
                           403, "guest_no_password")
        data = self.read_json()
        try:
            self.store.set_password(user["id"], data.get("old") or "",
                                    data.get("new") or "")
        except PermissionError as e:
            raise ApiError(str(e), 403, "forbidden")
        except ValueError as e:
            raise ApiError(str(e), 422, "invalid")
        # 改密会踢掉所有会话，这里重发一个新会话
        token = self.store.new_session(user["id"], self.client_ip(),
                                       self.headers.get("User-Agent", ""))
        self.json({"ok": True, "message": "密码已更新，其他设备需重新登录"},
                  200, [("Set-Cookie", self._session_cookie(token))])

    # ---- 工具
    def _settings(self) -> dict:
        if self.user is None:
            return dict(SETTING_DEFAULTS)
        out = {}
        for k, v in SETTING_DEFAULTS.items():
            out[k] = self.store.kv_get(self.user["id"], k, v)
        return out

    def _engine(self) -> dict:
        return {
            "paramiko": sshpool.PARAMIKO_OK,
            "paramiko_version": getattr(getattr(sshpool, "paramiko", None), "__version__", ""),
            "crypto": crypto.backend_name(DATA_DIR),
            "builtin_presets": len(presets.PRESETS),
            "guest_enabled": GUEST_ENABLED,
        }

    # ---- 状态
    def api_state(self):
        user = self.require_user()
        uid = user["id"]
        custom = self.store.list_custom_presets(uid)
        idx = presets.merge_index(custom)
        self.json({
            "ok": True,
            "user": self.store.public_user(user),
            "hosts": self.store.list_hosts(uid),
            "sessions": self.pool.describe(uid),
            "presets": idx,
            "settings": self._settings(),
            "engine": self._engine(),
            "audit": self.store.list_audit(uid, 30),
        })

    # ---- 主机
    def api_host_save(self):
        user = self.require_user()
        data = self.read_json()
        hid = data.get("id")
        secret = data.get("secret")
        passphrase = data.get("passphrase")
        payload = {k: v for k, v in data.items() if k not in ("secret", "passphrase")}
        if secret:
            payload["secret_enc"] = crypto.encrypt(secret, DATA_DIR)
        elif data.get("auth") == "password" and not hid:
            payload["secret_enc"] = ""
        if passphrase:
            payload["passphrase_enc"] = crypto.encrypt(passphrase, DATA_DIR)
        if data.get("clear_secret"):
            payload["secret_enc"] = ""
            payload["passphrase_enc"] = ""
        try:
            new_id = self.store.upsert_host(user["id"], payload,
                                            int(hid) if hid else None)
        except ValueError as e:
            raise ApiError(str(e), 422, "invalid")
        except KeyError as e:
            raise ApiError(str(e), 404, "not_found")
        self.store.add_audit(user["id"], new_id, payload.get("host", ""),
                             "host-save", payload.get("name", ""))
        self.json({"ok": True, "host": self.store.get_host(user["id"], new_id)},
                  200 if hid else 201)

    def api_host_delete(self, hid: str):
        user = self.require_user()
        host = self.store.get_host(user["id"], int(hid))
        if host is None:
            raise ApiError("主机不存在", 404, "not_found")
        self.store.delete_host(user["id"], int(hid))
        self.store.add_audit(user["id"], int(hid), host["host"], "host-delete", host["name"])
        self.json({"ok": True})

    def api_host_test(self, hid: str):
        user = self.require_user()
        host = self.store.get_host(user["id"], int(hid))
        if host is None:
            raise ApiError("主机不存在", 404, "not_found")
        secret = self.store.get_host_secret(user["id"], host["id"])
        t0 = time.time()
        try:
            info = sshpool.probe(host, secret)
        except sshpool.SessionError as e:
            self.store.add_audit(user["id"], host["id"], host["host"], "test", str(e), ok=False)
            raise ApiError(str(e), 502, "ssh_error")
        self.store.add_audit(user["id"], host["id"], host["host"], "test",
                             f"{info['banner']} {round(time.time() - t0, 2)}s")
        self.json({"ok": True, "banner": info["banner"],
                   "elapsed": round(time.time() - t0, 2)})

    # ---- 快捷指令
    def _resolve_preset(self, pid: str):
        """支持内置 id（group:name）与自定义 id（u{uid}:{n}）。"""
        p = presets.get(pid)
        if p is not None:
            return p
        m = re.fullmatch(r"u(\d+):(\d+)", pid or "")
        if m:
            uid = int(m.group(1))
            if self.user is None or uid != self.user["id"]:
                raise ApiError("指令不存在", 404, "not_found")
            row = self.store.get_custom_preset(uid, int(m.group(2)))
            if row is None:
                raise ApiError("指令不存在", 404, "not_found")
            return row
        return None

    def api_presets(self):
        user = self.require_user()
        idx = presets.merge_index(self.store.list_custom_presets(user["id"]))
        q = (self.query.get("q") or "").strip().lower()
        group = self.query.get("group") or ""
        os_name = self.query.get("os") or ""
        items = []
        for g in idx["groups"]:
            if group and g["id"] != group:
                continue
            for it in g["items"]:
                if os_name and it["os"] not in (os_name, "any"):
                    continue
                if q:
                    hay = " ".join([it["title"], it["desc"], it["cmd"],
                                    " ".join(it.get("tags") or [])]).lower()
                    if q not in hay:
                        continue
                items.append({"id": it.get("preset_id") or it["id"],
                              "group": it["group"], "title": it["title"],
                              "desc": it["desc"], "os": it["os"],
                              "tags": it.get("tags") or [],
                              "danger": it["danger"],
                              "custom": bool(it.get("custom"))})
        self.json({"ok": True, "total": len(items), "groups": idx["groups"],
                   "items": items})

    def api_preset(self, pid: str):
        self.require_user()
        p = self._resolve_preset(pid)
        if p is None:
            raise ApiError("指令不存在", 404, "not_found")
        defaults = presets.defaults(p)
        self.json({"ok": True, "preset": p, "defaults": defaults,
                   "preview": presets.render(p, defaults)[0]})

    def api_render(self):
        self.require_user()
        data = self.read_json()
        p = self._resolve_preset(data.get("id") or "")
        if p is None:
            raise ApiError("指令不存在", 404, "not_found")
        values = data.get("values") or {}
        if not isinstance(values, dict):
            raise ApiError("values 必须是对象", 422, "invalid")
        text, missing = presets.render(p, values)
        self.json({"ok": True, "command": text, "missing": missing})

    def api_custom_save(self):
        user = self.require_user()
        data = self.read_json()
        pid = data.get("id")
        try:
            norm = presets.validate_custom(data)
        except ValueError as e:
            raise ApiError(str(e), 422, "invalid")
        if not pid and self.store.count_custom_presets(user["id"]) >= 200:
            raise ApiError("自定义指令已达上限（200 条）", 422, "limit")
        try:
            new_id = self.store.save_custom_preset(
                user["id"], norm, int(pid) if pid else None)
        except KeyError as e:
            raise ApiError(str(e), 404, "not_found")
        self.store.add_audit(user["id"], None, "", "preset-save", norm["title"])
        self.json({"ok": True, "preset": self.store.get_custom_preset(user["id"], new_id)},
                  200 if pid else 201)

    def api_custom_delete(self, pid: str):
        user = self.require_user()
        row = self.store.get_custom_preset(user["id"], int(pid))
        if row is None:
            raise ApiError("指令不存在", 404, "not_found")
        self.store.delete_custom_preset(user["id"], int(pid))
        self.store.add_audit(user["id"], None, "", "preset-delete", row["title"])
        self.json({"ok": True})

    def api_exec(self):
        user = self.require_user()
        data = self.read_json()
        host = self._need_host(data.get("host_id"))
        command = data.get("command") or ""
        timeout = max(5, min(600, int(data.get("timeout") or sshpool.RUN_TIMEOUT)))
        try:
            result = self.pool.run(user["id"], host, command, timeout=timeout,
                                   allow_write=not self._read_only())
        except PermissionError as e:
            raise ApiError(str(e), 403, "read_only")
        except ValueError as e:
            raise ApiError(str(e), 400, "invalid_value")
        except sshpool.SessionError as e:
            self.store.add_audit(user["id"], host["id"], host["host"], "exec", str(e), ok=False)
            raise ApiError(str(e), 502, "ssh_error")
        result["ok"] = True
        result["command"] = command
        self.json(result)

    # ---- 资源监控
    def api_metrics(self):
        user = self.require_user()
        host = self._need_host(self.query.get("host_id"))
        try:
            data = metrics.collect(self.pool, user["id"], host)
        except sshpool.SessionError as e:
            raise ApiError(str(e), 502, "ssh_error")
        if not data.get("ok"):
            self.json({"ok": False, "error": data.get("error") or "采集失败",
                       "unsupported": bool(data.get("unsupported"))})
            return
        data["host"] = {"id": host["id"], "name": host["name"],
                        "target": f"{host['username']}@{host['host']}"}
        self.json(data)

    # ---- 文件
    def api_files(self):
        user = self.require_user()
        host = self._need_host(self.query.get("host_id"))
        path = self.query.get("path") or "."
        try:
            data = self.pool.listdir(user["id"], host, path)
        except sshpool.SessionError as e:
            self.json({"ok": True, "path": path, "parent": ".",
                       "items": [], "sftp_ok": False, "error": str(e)})
            return
        data["ok"] = True
        self.json(data)

    def api_file_download(self):
        user = self.require_user()
        host = self._need_host(self.query.get("host_id"))
        path = self.query.get("path") or ""
        if not path:
            raise ApiError("path 必填", 422, "invalid")
        try:
            data = self.pool.read_file(user["id"], host, path)
        except sshpool.SessionError as e:
            raise ApiError(str(e), 502, "ssh_error")
        name = os.path.basename(path) or "download.bin"
        self._send(200, data, "application/octet-stream",
                   [("Content-Disposition", f'attachment; filename="{_safe_filename(name)}"')])

    def api_file_upload(self):
        user = self.require_user()
        self._guard_write("upload")
        data = self.read_json(limit=MAX_UPLOAD + 65536)
        host = self._need_host(data.get("host_id"))
        path = data.get("path") or ""
        b64 = data.get("content_b64") or ""
        if not path:
            raise ApiError("目标路径必填", 422, "invalid")
        try:
            raw = base64.b64decode(b64, validate=True)
        except Exception:
            raise ApiError("文件内容不是合法 base64", 422, "invalid")
        if len(raw) > MAX_UPLOAD:
            raise ApiError("单文件上限 128 MiB", 413, "too_large")
        try:
            size = self.pool.write_file(user["id"], host, path, raw)
        except sshpool.SessionError as e:
            raise ApiError(str(e), 502, "ssh_error")
        self.json({"ok": True, "bytes": size, "path": path})

    def api_file_mutate(self):
        user = self.require_user()
        self._guard_write("mutate")
        data = self.read_json()
        host = self._need_host(data.get("host_id"))
        action = data.get("action") or ""
        path = data.get("path") or ""
        target = data.get("target") or ""
        if action not in ("mkdir", "rmdir", "delete", "rename"):
            raise ApiError("不支持的操作", 422, "invalid")
        if not path:
            raise ApiError("path 必填", 422, "invalid")
        try:
            self.pool.mutate(user["id"], host, action, path, target)
        except sshpool.SessionError as e:
            raise ApiError(str(e), 502, "ssh_error")
        self.json({"ok": True})

    # ---- 审计 / 设置
    def api_audit(self):
        user = self.require_user()
        limit = min(500, int(self.query.get("limit") or 100))
        self.json({"ok": True, "items": self.store.list_audit(user["id"], limit)})

    def api_audit_clear(self):
        user = self.require_user()
        self.store.clear_audit(user["id"])
        self.json({"ok": True})

    def api_settings(self):
        user = self.require_user()
        data = self.read_json()
        saved = {}
        for key in SETTING_DEFAULTS:
            if key in data:
                self.store.kv_set(user["id"], key, data[key])
                saved[key] = data[key]
        self.json({"ok": True, "settings": self._settings()})

    # ---- 会话管理
    def api_sessions(self):
        user = self.require_user()
        self.json({"ok": True, "sessions": self.pool.describe(user["id"])})

    def api_session_close(self, sid: str):
        user = self.require_user()
        if not self.pool.owned_by(sid, user["id"]):
            raise ApiError("会话不存在", 404, "not_found")
        self.pool.close(sid, "由界面关闭")
        self.json({"ok": True})

    # ------------------------------------------------------------ 工具
    def _need_host(self, hid) -> dict:
        user = self.require_user()
        try:
            hid = int(hid or 0)
        except (TypeError, ValueError):
            raise ApiError("host_id 无效", 422, "invalid")
        host = self.store.get_host(user["id"], hid)
        if host is None:
            raise ApiError("主机不存在", 404, "not_found")
        return host

    def _read_only(self) -> bool:
        if self.user is None:
            return True
        return bool(self.store.kv_get(self.user["id"], "read_only", False))

    def _guard_write(self, action: str):
        if self._read_only():
            raise ApiError(f"只读模式已开启，{action} 被拦截", 403, "read_only")

    # ------------------------------------------------------------ WebSocket 终端
    def ws_term(self):
        key = self.headers.get("Sec-WebSocket-Key")
        upgrade = (self.headers.get("Upgrade") or "").lower()
        if upgrade != "websocket" or not key:
            raise ApiError("需要 WebSocket 握手", 400, "bad_handshake")
        user = self.require_user()
        host = self._need_host(self.query.get("host_id"))
        cols = int(self.query.get("cols") or 120)
        rows = int(self.query.get("rows") or 32)

        try:
            sess = self.pool.open(user["id"], host, cols, rows)
        except sshpool.SessionError as e:
            raise ApiError(str(e), 502, "ssh_error")

        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", ws.accept_key(key))
        self.end_headers()
        self.close_connection = True

        sock = self.connection
        write_lock = threading.Lock()
        stop = threading.Event()

        def pump_output():
            try:
                while not stop.is_set() and sess.alive():
                    try:
                        data = sess.chan.recv(65536)
                    except socket.timeout:
                        continue
                    except Exception:
                        break
                    if not data:
                        break
                    text = data.decode("utf-8", "replace")
                    ws.send_text(sock, json.dumps({"t": "out", "d": text},
                                                  ensure_ascii=False), write_lock)
            except OSError:
                pass
            finally:
                stop.set()
                try:
                    ws.send_text(sock, json.dumps({"t": "closed", "reason": "远端结束"}),
                                 write_lock)
                except OSError:
                    pass

        reader_thread = threading.Thread(target=pump_output, daemon=True)
        reader_thread.start()

        reader = ws.Reader(self.rfile, sock, write_lock)
        try:
            for opcode, payload in reader.messages():
                if opcode != ws.OP_TEXT:
                    continue
                try:
                    msg = json.loads(payload.decode("utf-8"))
                except Exception:
                    continue
                kind = msg.get("t")
                if kind == "in":
                    sess.send(msg.get("d") or "")
                elif kind == "resize":
                    sess.resize(int(msg.get("cols") or 120), int(msg.get("rows") or 32))
                elif kind == "ping":
                    ws.send_text(sock, json.dumps({"t": "pong"}), write_lock)
                elif kind == "close":
                    break
        except (ws.WSError, OSError):
            pass
        finally:
            stop.set()
            self.pool.close(sess.id, "WebSocket 断开")
            try:
                ws.send_close(sock)
            except OSError:
                pass

    # ------------------------------------------------------------ 静态
    def serve_static(self, path: str):
        if path in ("", "/"):
            path = "/index.html"
        rel = path.lstrip("/")
        full = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not full.startswith(os.path.abspath(WEB_DIR)):
            raise ApiError("非法路径", 403, "forbidden")
        if not os.path.isfile(full):
            full = os.path.join(WEB_DIR, "index.html")
            rel = "index.html"
            if not os.path.isfile(full):
                raise ApiError("前端资源缺失", 404, "not_found")

        st = os.stat(full)
        etag = f'"{int(st.st_mtime)}-{st.st_size}"'
        if (self.headers.get("If-None-Match") or "").strip() == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return

        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            body = fh.read()
        self._send(200, body, ctype,
                   [("Cache-Control", "no-cache"), ("ETag", etag)])


def _safe_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n]+', "_", name).strip() or "download.bin"
    return name[:120]


ROUTES = {
    "POST /api/register": Handler.api_register,
    "POST /api/login": Handler.api_login,
    "POST /api/guest": Handler.api_guest,
    "POST /api/logout": Handler.api_logout,
    "GET /api/me": Handler.api_me,
    "POST /api/password": Handler.api_password,

    "GET /api/state": Handler.api_state,
    "POST /api/hosts": Handler.api_host_save,
    "GET /api/presets": Handler.api_presets,
    "POST /api/presets/render": Handler.api_render,
    "POST /api/presets/custom": Handler.api_custom_save,
    "POST /api/exec": Handler.api_exec,
    "GET /api/metrics": Handler.api_metrics,
    "GET /api/files": Handler.api_files,
    "GET /api/files/download": Handler.api_file_download,
    "POST /api/files/upload": Handler.api_file_upload,
    "POST /api/files/mutate": Handler.api_file_mutate,
    "GET /api/audit": Handler.api_audit,
    "POST /api/audit/clear": Handler.api_audit_clear,
    "POST /api/settings": Handler.api_settings,
    "GET /api/sessions": Handler.api_sessions,
}

REGEX_ROUTES = [
    (re.compile(r"^POST /api/hosts/(\d+)/test$"), Handler.api_host_test),
    (re.compile(r"^DELETE /api/hosts/(\d+)$"), Handler.api_host_delete),
    (re.compile(r"^DELETE /api/presets/custom/(\d+)$"), Handler.api_custom_delete),
    (re.compile(r"^GET /api/presets/([a-z]+:[a-z0-9-]+|u\d+:\d+)$"), Handler.api_preset),
    (re.compile(r"^POST /api/sessions/([0-9a-f]{32})/close$"), Handler.api_session_close),
]


def build_server(host: str = "127.0.0.1", port: int = 8790,
                 token: str = "", allow_guest: bool = True) -> ThreadingHTTPServer:
    global GUEST_ENABLED
    GUEST_ENABLED = bool(allow_guest)
    store = Store(DB_PATH)
    seed = store.seed()
    Handler.store = store
    Handler.pool = sshpool.SessionPool(store)
    Handler.auth_token = token or ""
    Handler._seed = seed  # type: ignore[attr-defined]
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd


def serve(host: str = "127.0.0.1", port: int = 8790, token: str = "",
          allow_guest: bool = True):
    httpd = build_server(host, port, token, allow_guest)
    total = len(presets.PRESETS)
    loopback = host in ("127.0.0.1", "localhost", "::1")
    suffix = f"/?token={token}" if token else "/"
    seed = getattr(Handler, "_seed", {}) or {}

    print(f"SSHPilot 已启动，监听 {host}:{port}")
    if loopback:
        print(f"  本机访问: http://127.0.0.1:{port}{suffix}")
    else:
        for ip in lan_addresses():
            print(f"  局域网  : http://{ip}:{port}{suffix}")
        print(f"  本机访问: http://127.0.0.1:{port}{suffix}")
    print(f"  快捷指令: {len(presets.GROUPS)} 组 / {total} 条（可自行新增）")
    print(f"  数据库  : {DB_PATH}")
    print(f"  凭据加密: {crypto.backend_name(DATA_DIR)}"
          f"{'' if sshpool.PARAMIKO_OK else '   [警告] 缺少 paramiko，SSH 功能不可用'}")
    if token:
        print(f"  访问口令: {token}    （HTTP Basic，用户名随意填，密码填这个）")
    elif loopback:
        print("  访问口令: 未开启（仅本机可访问）")
    else:
        print("  [警告] 监听了非回环地址但未设置访问口令 —— 同一网络内任何人都能")
        print("         看到登录页。请加 --password 再加一层。")
    if seed.get("created"):
        print(f"  初始账号: {DEFAULT_USER} / {DEFAULT_PASSWORD}   ← 请登录后立即改密码")
    print("  游客模式: " + ("已开启（可不注册直接用，数据按浏览器隔离）"
                            if GUEST_ENABLED else "已关闭（必须先注册/登录）"))
    if not loopback:
        print("  提示: 内网设备打不开时，用管理员 PowerShell 放行端口：")
        print(f"        .\\open-firewall.ps1 -Port {port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        Handler.pool.close_all()
        httpd.server_close()


if __name__ == "__main__":
    a_host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    a_port = int(sys.argv[2]) if len(sys.argv) > 2 else 8790
    serve(a_host, a_port)
