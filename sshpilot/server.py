# -*- coding: utf-8 -*-
"""SSHPilot HTTP + WebSocket 服务（标准库 http.server，无 Web 框架依赖）。

启动:
    python run.py                                   # http://127.0.0.1:8790
    python run.py --host 0.0.0.0 --password 口令     # 内网访问（强制 Basic 认证）
"""
from __future__ import annotations

import base64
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

from . import crypto, presets, sshpool, ws
from .store import Store

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
WEB_DIR = os.path.join(ROOT_DIR, "web")
DATA_DIR = os.environ.get("SSHPILOT_DATA", os.path.join(ROOT_DIR, "data"))
DB_PATH = os.path.join(DATA_DIR, "sshpilot.db")

MAX_JSON = 1 << 20
MAX_UPLOAD = 128 * 1024 * 1024
REALM = "SSHPilot"


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def lan_addresses() -> list[str]:
    """列出本机可用于局域网访问的 IPv4 地址，默认出口地址排在最前。"""
    out: list[str] = []
    # 1) 默认出口地址（UDP connect 不发包，只查路由表）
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
    # 2) 其余网卡（含虚拟机网卡），排除回环与 APIPA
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
    server_version = "sshpilot/1.0"
    protocol_version = "HTTP/1.1"
    store: Store = None      # type: ignore[assignment]
    pool: sshpool.SessionPool = None   # type: ignore[assignment]
    # 访问口令（未设置表示不做认证，仅建议在 127.0.0.1 下使用）
    auth_token: str = ""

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
        # 调用方显式给了 Cache-Control 就用它的，否则默认 no-store。
        # 静态资源靠 ETag 重新验证，不能被 no-store 覆盖，否则每次都要全量重传。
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
            self.send_header("Set-Cookie",
                             f"sp_auth={cookie}; Path=/; HttpOnly; SameSite=Strict")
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
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise ApiError("请求体过大", 413, "too_large")
        raw = self.rfile.read(length) if length else b"{}"
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError("JSON 解析失败", 400, "bad_json")
        if not isinstance(data, dict):
            raise ApiError("请求体必须是 JSON 对象", 400, "bad_json")
        return data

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
        try:
            if not self.check_auth():
                return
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

    # ------------------------------------------------------------ 访问认证
    def _cookie_ok(self) -> bool:
        """Basic 认证通过后下发 HttpOnly Cookie。

        WebSocket 握手时部分浏览器不会重复发送 Authorization 头，
        但一定会带上同源 Cookie，所以这里补一条会话凭据。
        """
        if not self.auth_token:
            return False
        jar = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                jar[k.strip()] = v.strip()
        given = jar.get("sp_auth", "")
        return bool(given) and hmac.compare_digest(given, self._cookie_value())

    def _cookie_value(self) -> str:
        import hashlib
        return hashlib.sha256(("sshpilot-cookie:" + self.auth_token).encode()).hexdigest()[:32]

    def check_auth(self) -> bool:
        """HTTP Basic 认证。未设置口令时直接放行（仅适合 127.0.0.1）。

        通过后下发 sp_auth Cookie，供 WebSocket 握手复用。
        WebSocket 也接受 `?token=` 作为兜底。
        """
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

        ok = bool(given) and hmac.compare_digest(given, token)
        if ok:
            self._pending_cookie = self._cookie_value()
            return True
        if self._cookie_ok():
            return True

        body = json.dumps({"ok": False, "error": "需要访问口令", "code": "unauthorized"},
                          ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(401)
            self.send_header("WWW-Authenticate",
                             f'Basic realm="{REALM}", charset="UTF-8"')
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except OSError:
            pass
        return False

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

    # ---- 状态
    def api_state(self):
        hosts = self.store.list_hosts()
        idx = presets.index()
        settings = {
            "read_only": self.store.kv_get("read_only", False),
            "confirm_danger": self.store.kv_get("confirm_danger", True),
            "theme": self.store.kv_get("theme", "dark"),
            "font_size": self.store.kv_get("font_size", 13),
            "tab_retry": self.store.kv_get("tab_retry", True),
        }
        self.json({
            "ok": True,
            "hosts": hosts,
            "sessions": self.pool.describe(),
            "presets": idx,
            "settings": settings,
            "engine": {
                "paramiko": sshpool.PARAMIKO_OK,
                "paramiko_version": getattr(getattr(sshpool, "paramiko", None), "__version__", ""),
                "crypto": crypto.backend_name(DATA_DIR),
            },
            "audit": self.store.list_audit(30),
        })

    # ---- 主机
    def api_host_save(self):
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
            new_id = self.store.upsert_host(payload, int(hid) if hid else None)
        except ValueError as e:
            raise ApiError(str(e), 422, "invalid")
        except KeyError as e:
            raise ApiError(str(e), 404, "not_found")
        self.store.add_audit(new_id, payload.get("host", ""), "host-save",
                             payload.get("name", ""), ok=True)
        self.json({"ok": True, "host": self.store.get_host(new_id)}, 200 if hid else 201)

    def api_host_delete(self, hid: str):
        host = self.store.get_host(int(hid))
        if host is None:
            raise ApiError("主机不存在", 404, "not_found")
        self.store.delete_host(int(hid))
        self.store.add_audit(int(hid), host["host"], "host-delete", host["name"])
        self.json({"ok": True})

    def api_host_test(self, hid: str):
        host = self.store.get_host(int(hid))
        if host is None:
            raise ApiError("主机不存在", 404, "not_found")
        secret = self.store.get_host_secret(host["id"])
        t0 = time.time()
        try:
            info = sshpool.probe(host, secret)
        except sshpool.SessionError as e:
            self.store.add_audit(host["id"], host["host"], "test", str(e), ok=False)
            raise ApiError(str(e), 502, "ssh_error")
        self.store.add_audit(host["id"], host["host"], "test",
                             f"{info['banner']} {round(time.time() - t0, 2)}s")
        self.json({"ok": True, "banner": info["banner"],
                   "elapsed": round(time.time() - t0, 2)})

    # ---- 快捷指令
    def api_presets(self):
        q = self.query.get("q", "")
        group = self.query.get("group", "")
        os_name = self.query.get("os", "")
        items = presets.search(q, group, os_name)
        self.json({"ok": True, "total": len(items), "groups": presets.GROUPS,
                   "items": [{"id": p["id"], "group": p["group"], "title": p["title"],
                              "desc": p["desc"], "os": p["os"], "tags": p["tags"],
                              "danger": p["danger"]} for p in items]})

    def api_preset(self, pid: str):
        p = presets.get(pid)
        if p is None:
            raise ApiError("指令不存在", 404, "not_found")
        self.json({"ok": True, "preset": p, "defaults": presets.defaults(p),
                   "preview": presets.render(p, presets.defaults(p))[0]})

    def api_render(self):
        data = self.read_json()
        p = presets.get(data.get("id") or "")
        if p is None:
            raise ApiError("指令不存在", 404, "not_found")
        values = data.get("values") or {}
        if not isinstance(values, dict):
            raise ApiError("values 必须是对象", 422, "invalid")
        text, missing = presets.render(p, values)
        self.json({"ok": True, "command": text, "missing": missing})

    def api_exec(self):
        data = self.read_json()
        host = self._need_host(data.get("host_id"))
        command = data.get("command") or ""
        timeout = int(data.get("timeout") or sshpool.RUN_TIMEOUT)
        timeout = max(5, min(600, timeout))
        try:
            result = self.pool.run(host, command, timeout=timeout,
                                   allow_write=not self._read_only())
        except PermissionError as e:
            raise ApiError(str(e), 403, "read_only")
        except ValueError as e:
            raise ApiError(str(e), 400, "invalid_value")
        except sshpool.SessionError as e:
            self.store.add_audit(host["id"], host["host"], "exec", str(e), ok=False)
            raise ApiError(str(e), 502, "ssh_error")
        result["ok"] = True
        result["command"] = command
        self.json(result)

    # ---- 文件
    def api_files(self):
        host = self._need_host(self.query.get("host_id"))
        path = self.query.get("path") or "."
        try:
            data = self.pool.listdir(host, path)
        except sshpool.SessionError as e:
            self.json({"ok": True, "path": path, "parent": ".",
                       "items": [], "sftp_ok": False, "error": str(e)})
            return
        data["ok"] = True
        self.json(data)

    def api_file_download(self):
        host = self._need_host(self.query.get("host_id"))
        path = self.query.get("path") or ""
        if not path:
            raise ApiError("path 必填", 422, "invalid")
        try:
            data = self.pool.read_file(host, path)
        except sshpool.SessionError as e:
            raise ApiError(str(e), 502, "ssh_error")
        name = os.path.basename(path) or "download.bin"
        disposition = f'attachment; filename="{_safe_filename(name)}"'
        self._send(200, data, "application/octet-stream",
                   [("Content-Disposition", disposition)])

    def api_file_upload(self):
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
            size = self.pool.write_file(host, path, raw)
        except sshpool.SessionError as e:
            raise ApiError(str(e), 502, "ssh_error")
        self.json({"ok": True, "bytes": size, "path": path})

    def api_file_mutate(self):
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
            self.pool.mutate(host, action, path, target)
        except sshpool.SessionError as e:
            raise ApiError(str(e), 502, "ssh_error")
        self.json({"ok": True})

    # ---- 审计 / 设置
    def api_audit(self):
        limit = min(500, int(self.query.get("limit") or 100))
        self.json({"ok": True, "items": self.store.list_audit(limit)})

    def api_audit_clear(self):
        self.store.clear_audit()
        self.json({"ok": True})

    def api_settings(self):
        data = self.read_json()
        allowed = {"read_only", "confirm_danger", "theme", "font_size", "tab_retry"}
        saved = {}
        for key in allowed:
            if key in data:
                self.store.kv_set(key, data[key])
                saved[key] = data[key]
        self.json({"ok": True, "settings": saved})

    # ---- 会话管理
    def api_sessions(self):
        self.json({"ok": True, "sessions": self.pool.describe()})

    def api_session_close(self, sid: str):
        self.pool.close(sid, "由界面关闭")
        self.json({"ok": True})

    # ------------------------------------------------------------ 工具
    def _need_host(self, hid) -> dict:
        try:
            hid = int(hid or 0)
        except (TypeError, ValueError):
            raise ApiError("host_id 无效", 422, "invalid")
        host = self.store.get_host(hid)
        if host is None:
            raise ApiError("主机不存在", 404, "not_found")
        return host

    def _read_only(self) -> bool:
        return bool(self.store.kv_get("read_only", False))

    def _guard_write(self, action: str):
        if self._read_only():
            raise ApiError(f"只读模式已开启，{action} 被拦截", 403, "read_only")

    # ------------------------------------------------------------ WebSocket 终端
    def ws_term(self):
        key = self.headers.get("Sec-WebSocket-Key")
        upgrade = (self.headers.get("Upgrade") or "").lower()
        if upgrade != "websocket" or not key:
            raise ApiError("需要 WebSocket 握手", 400, "bad_handshake")
        host = self._need_host(self.query.get("host_id"))
        cols = int(self.query.get("cols") or 120)
        rows = int(self.query.get("rows") or 32)

        try:
            sess = self.pool.open(host, cols, rows)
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
            """SSH -> 浏览器。recv 超时（0.2s）是正常空闲，继续等。"""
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
        buffer = ""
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

        # 用 mtime+size 生成 ETag：改过前端文件浏览器必然拿到新版，
        # 没改过则走 304，省流量也避免手机上用到旧 JS/CSS。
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
    "GET /api/state": Handler.api_state,
    "POST /api/hosts": Handler.api_host_save,
    "POST /api/presets/render": Handler.api_render,
    "GET /api/presets": Handler.api_presets,
    "POST /api/exec": Handler.api_exec,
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
    (re.compile(r"^GET /api/presets/([a-z]+:[a-z0-9-]+)$"), Handler.api_preset),
    (re.compile(r"^POST /api/sessions/([0-9a-f]{32})/close$"), Handler.api_session_close),
]


def build_server(host: str = "127.0.0.1", port: int = 8790,
                 token: str = "") -> ThreadingHTTPServer:
    store = Store(DB_PATH)
    store.seed()
    Handler.store = store
    Handler.pool = sshpool.SessionPool(store)
    Handler.auth_token = token or ""
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd


def serve(host: str = "127.0.0.1", port: int = 8790, token: str = ""):
    httpd = build_server(host, port, token)
    total = len(presets.PRESETS)
    loopback = host in ("127.0.0.1", "localhost", "::1")
    print(f"SSHPilot 已启动，监听 {host}:{port}")
    if loopback:
        print(f"  本机访问: http://127.0.0.1:{port}")
    else:
        for ip in lan_addresses():
            print(f"  局域网  : http://{ip}:{port}")
        print(f"  本机访问: http://127.0.0.1:{port}")
    print(f"  快捷指令: {len(presets.GROUPS)} 组 / {total} 条")
    print(f"  数据库  : {DB_PATH}")
    print(f"  凭据加密: {crypto.backend_name(DATA_DIR)}"
          f"{'' if sshpool.PARAMIKO_OK else '   [警告] 缺少 paramiko，SSH 功能不可用'}")
    if token:
        print("  访问认证: 已开启（HTTP Basic，用户名任意，密码为设置的口令）")
    elif loopback:
        print("  访问认证: 未开启（仅本机可访问）")
    else:
        print("  [警告] 监听了非回环地址但未设置访问口令 —— 同一网络内任何人都能")
        print("         使用已保存的 SSH 凭据。请加 --password 或在设置里限制访问。")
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
