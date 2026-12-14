# -*- coding: utf-8 -*-
"""端到端冒烟测试：API + WebSocket 终端。

    python tests/smoke.py                 # 默认 http://127.0.0.1:8790
    python tests/smoke.py http://host:port

前置：tests/fake_sshd.py 已在 127.0.0.1:2222 运行，且 --root 可写。
"""
from __future__ import annotations

import base64
import json
import os
import socket
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8790"
PASS = 0
FAIL = 0
FAILS: list[str] = []


def _token() -> str:
    """服务端开了访问口令时，从 data/access_token.txt 读取（也可用环境变量）。"""
    if os.environ.get("SSHPILOT_PASSWORD"):
        return os.environ["SSHPILOT_PASSWORD"]
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "data", "access_token.txt")
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


TOKEN = _token()
AUTH = ("Basic " + base64.b64encode(f"sshpilot:{TOKEN}".encode()).decode()) if TOKEN else ""


def http_login(base: str, token: str = "", user: str = "admin",
               password: str = "admin888") -> str:
    """登录一次，返回可放进请求头的 Cookie 串（含 Basic 交换出的 sp_auth）。"""
    import hashlib
    cookies = []
    if token:
        cookies.append("sp_auth=" + hashlib.sha256(
            ("sshpilot-cookie:" + token).encode()).hexdigest()[:32])
    body = json.dumps({"username": user, "password": password}).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Basic " + base64.b64encode(
            f"sshpilot:{token}".encode()).decode()
    req = urllib.request.Request(base + "/api/login", data=body,
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            sc = r.headers.get("Set-Cookie") or ""
            if "sp_session=" in sc:
                cookies.append(sc.split(";")[0])
    except Exception:
        pass
    return "; ".join(cookies)


SESSION_COOKIE = ""


def check(name: str, cond: bool, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        FAILS.append(f"{name} {detail}")
        print(f"  FAIL {name} {detail}")


def req(method: str, path: str, body=None, raw=False, auth=True):
    url = BASE + path
    data = None
    headers = {}
    if auth and AUTH:
        headers["Authorization"] = AUTH
    if auth and SESSION_COOKIE:
        headers["Cookie"] = SESSION_COOKIE
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            payload = resp.read()
            if raw:
                return resp.status, payload, dict(resp.headers)
            return resp.status, json.loads(payload.decode("utf-8")), {}
    except urllib.error.HTTPError as e:
        payload = e.read()
        try:
            return e.code, json.loads(payload.decode("utf-8")), {}
        except Exception:
            return e.code, {"raw": payload[:200]}, {}


# ------------------------------------------------------------ WebSocket 客户端
class WS:
    def __init__(self, url: str, timeout=30, auth: str = "", cookie: str = ""):
        from urllib.parse import urlparse
        u = urlparse(url)
        self.host = u.hostname
        self.port = u.port or 80
        self.path = u.path + (("?" + u.query) if u.query else "")
        self.sock = socket.create_connection((self.host, self.port), timeout=timeout)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        extra = ""
        if auth:
            extra += f"Authorization: {auth}\r\n"
        if cookie:
            extra += f"Cookie: {cookie}\r\n"
        req = (f"GET {self.path} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n"
               "Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n{extra}\r\n")
        self.sock.sendall(req.encode())
        # 读响应头
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("握手时连接被关闭")
            self.buf += chunk
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        self.status = int(head.split(b"\r\n")[0].split()[1])

    def send(self, obj):
        payload = json.dumps(obj).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += n.to_bytes(2, "big")
        else:
            header.append(0x80 | 127)
            header += n.to_bytes(8, "big")
        header += mask
        self.sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("连接关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        b1, b2 = self._read(2)
        op = b1 & 0x0F
        n = b2 & 0x7F
        if n == 126:
            n = int.from_bytes(self._read(2), "big")
        elif n == 127:
            n = int.from_bytes(self._read(8), "big")
        masked = bool(b2 & 0x80)
        mask = self._read(4) if masked else b"\x00" * 4
        data = self._read(n) if n else b""
        if masked:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return op, data

    def read_until(self, needle: str, max_frames=120) -> str:
        """收集输出直到出现 needle。needle 为空则收到第一个非空输出就返回。"""
        text = ""
        for _ in range(max_frames):
            op, data = self.recv()
            if op == 0x8:
                break
            try:
                msg = json.loads(data.decode("utf-8"))
            except Exception:
                continue
            if msg.get("t") == "out":
                text += msg.get("d", "")
                if needle == "" and text:
                    return text
                if needle and needle in text:
                    return text
            elif msg.get("t") == "closed":
                break
        return text

    def close(self):
        try:
            self.send({"t": "close"})
            self.sock.close()
        except OSError:
            pass


def main():
    print(f"目标: {BASE}   口令: {'已启用' if TOKEN else '未启用'}\n")

    global SESSION_COOKIE
    SESSION_COOKIE = http_login(BASE, TOKEN)

    # ---- 访问认证
    if TOKEN:
        st, d, _ = req("GET", "/api/state", auth=False)
        check("无凭据返回 401", st == 401 and d.get("code") == "unauthorized", str(st))
        st, d, _ = req("GET", f"/api/me?token={TOKEN}", auth=False)
        check("?token= 通过 Basic 门", st == 200 and d.get("ok"), str(st))
        r = urllib.request.Request(BASE + "/api/state")
        try:
            urllib.request.urlopen(r, timeout=8)
            check("401 带 WWW-Authenticate", False, "未返回 401")
        except urllib.error.HTTPError as e:
            check("401 带 WWW-Authenticate",
                  "Basic" in (e.headers.get("WWW-Authenticate") or ""),
                  str(e.headers.get("WWW-Authenticate")))
    else:
        print("  --   未设置访问口令，跳过认证用例")

    # ---- 基础
    st, d, _ = req("GET", "/api/state")
    check("GET /api/state", st == 200 and d.get("ok"))
    check("内置指令 112 条", d.get("presets", {}).get("builtin_total") == 112,
          str(d.get("presets", {}).get("builtin_total")))
    check("总数为内置+自定义",
          d.get("presets", {}).get("total")
          == d.get("presets", {}).get("builtin_total")
          + d.get("presets", {}).get("custom_total"),
          str(d.get("presets")))
    groups = d.get("presets", {}).get("groups", [])
    check("9 个内置分组 + 我的指令",
          len([g for g in groups if not g.get("custom")]) == 9
          and any(g.get("id") == "mine" for g in groups),
          str([g["id"] for g in groups]))
    check("paramiko 可用", d.get("engine", {}).get("paramiko") is True)
    check("凭据加密后端", d.get("engine", {}).get("crypto") in ("fernet", "hmac-sha256-keystream"))
    hosts = d.get("hosts", [])
    check("演示主机已种入", len(hosts) >= 1)
    demo = (next((h for h in hosts if h["host"] == "127.0.0.1"), None)
            or (hosts[0] if hosts else None))
    check("找到可测试主机", demo is not None)
    if demo is None:
        report()
        return

    # ---- 主机 CRUD
    st, d, _ = req("POST", "/api/hosts", {
        "name": "冒烟测试主机", "host": "127.0.0.1", "port": 2222,
        "username": "demo", "auth": "password", "secret": "demo1234", "group": "test"})
    check("新增主机", st == 201 and d.get("host"), str(st))
    new_id = d["host"]["id"] if d.get("host") else None
    if new_id:
        check("新增主机不回显密码", "secret" not in d["host"] and d["host"]["has_secret"] is True)
        st, d2, _ = req("POST", f"/api/hosts/{new_id}/test")
        check("连接测试", st == 200 and d2.get("ok"), str(d2)[:120])
        st, d3, _ = req("DELETE", f"/api/hosts/{new_id}")
        check("删除主机", st == 200 and d3.get("ok"))

    st, d, _ = req("GET", "/api/hosts/999999/test")
    check("不存在的主机返回 404", st == 404, str(st))

    # ---- 指令渲染
    st, d, _ = req("GET", "/api/presets")
    builtin = sum(1 for g in d.get("groups", []) if not g.get("custom")
                  for _ in g.get("items", []))
    check("预设列表", st == 200 and builtin == 112, f"builtin={builtin}")
    st, d, _ = req("GET", "/api/presets/sbx:install")
    check("预设详情", st == 200 and "install.sh" in d.get("preset", {}).get("cmd", ""))
    st, d, _ = req("POST", "/api/presets/render", {
        "id": "dk:logs", "values": {"name": "web", "lines": "50",
                                    "follow": "true", "timestamps": "true"}})
    cmd = d.get("command", "")
    check("渲染替换参数", "docker logs" in cmd and "web" in cmd and "50" in cmd, cmd[:80])
    check("条件开关生效", "-f" in cmd and "-t" in cmd, cmd[:80])
    st, d, _ = req("POST", "/api/presets/render", {
        "id": "dk:logs", "values": {"name": "web", "lines": "50"}})
    check("条件关闭时无 -f", "-f" not in d.get("command", ""), d.get("command", "")[:60])
    st, d, _ = req("POST", "/api/presets/render", {
        "id": "net:curl-debug", "values": {"url": "https://example.com"}})
    check("curl -w 花括号保留", "%{http_code}" in d.get("command", ""),
          d.get("command", "")[:100])
    st, d, _ = req("POST", "/api/presets/render", {"id": "no:such", "values": {}})
    check("不存在的预设 404", st == 404, str(st))

    # ---- 一次性执行
    st, d, _ = req("POST", "/api/exec", {"host_id": demo["id"], "command": "echo exec-ok"})
    check("exec 返回 stdout", st == 200 and "exec-ok" in d.get("stdout", ""), str(d)[:120])
    check("exec 退出码 0", d.get("code") == 0)
    st, d, _ = req("POST", "/api/exec", {"host_id": demo["id"], "command": ""})
    check("空命令被拒绝", st == 400, str(st))

    # ---- 只读模式
    req("POST", "/api/settings", {"read_only": True})
    st, d, _ = req("POST", "/api/exec", {"host_id": demo["id"], "command": "echo x"})
    check("只读模式拦截 exec", st == 403 and d.get("code") == "read_only", str(st))
    st, d, _ = req("POST", "/api/files/mutate", {"host_id": demo["id"], "action": "mkdir", "path": "/x"})
    check("只读模式拦截写文件", st == 403, str(st))
    req("POST", "/api/settings", {"read_only": False})
    st, d, _ = req("POST", "/api/exec", {"host_id": demo["id"], "command": "echo back"})
    check("关闭只读后恢复", st == 200 and "back" in d.get("stdout", ""))

    # ---- SFTP
    st, d, _ = req("GET", f"/api/files?host_id={demo['id']}&path=/")
    check("SFTP 列目录", st == 200 and d.get("sftp_ok") is True, str(d)[:120])
    st, d, _ = req("POST", "/api/files/mutate",
                   {"host_id": demo["id"], "action": "mkdir", "path": "/smoke"})
    check("SFTP 建目录", st == 200 and d.get("ok"))
    payload = b"smoke-test-payload\n"
    st, d, _ = req("POST", "/api/files/upload", {
        "host_id": demo["id"], "path": "/smoke/a.txt",
        "content_b64": base64.b64encode(payload).decode()})
    check("SFTP 上传", st == 200 and d.get("bytes") == len(payload), str(d)[:100])
    st, raw, headers = req("GET", f"/api/files/download?host_id={demo['id']}&path=/smoke/a.txt", raw=True)
    check("SFTP 下载内容一致", st == 200 and raw == payload, str(raw[:40]))
    check("下载带文件名", "a.txt" in headers.get("Content-Disposition", ""),
          headers.get("Content-Disposition", ""))
    st, d, _ = req("POST", "/api/files/mutate", {
        "host_id": demo["id"], "action": "rename",
        "path": "/smoke/a.txt", "target": "/smoke/b.txt"})
    check("SFTP 改名", st == 200)
    st, d, _ = req("GET", f"/api/files?host_id={demo['id']}&path=/smoke")
    names = [i["name"] for i in d.get("items", [])]
    check("改名后可见", "b.txt" in names, str(names))
    st, d, _ = req("POST", "/api/files/mutate",
                   {"host_id": demo["id"], "action": "delete", "path": "/smoke/b.txt"})
    check("SFTP 删文件", st == 200)
    st, d, _ = req("POST", "/api/files/mutate",
                   {"host_id": demo["id"], "action": "rmdir", "path": "/smoke"})
    check("SFTP 删目录", st == 200)

    # ---- 审计
    st, d, _ = req("GET", "/api/audit?limit=50")
    actions = {a["action"] for a in d.get("items", [])}
    check("审计记录了 exec", "exec" in actions, str(sorted(actions)))
    check("审计记录了 upload", "upload" in actions, str(sorted(actions)))
    check("审计不含明文密码", all("demo1234" not in (a.get("detail") or "")
                                  for a in d.get("items", [])))

    # ---- 静态资源
    for path, needle in (("/", b"SSHPilot"), ("/app.js", b"renderLocal"),
                         ("/app.css", b"--term-bg")):
        r = urllib.request.Request(BASE + path)
        if AUTH:
            r.add_header("Authorization", AUTH)
        with urllib.request.urlopen(r, timeout=10) as resp:
            body = resp.read()
        check(f"静态资源 {path}", resp.status == 200 and needle in body)

    r = urllib.request.Request(BASE + "/../sshpilot/server.py")
    if AUTH:
        r.add_header("Authorization", AUTH)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            body = resp.read()
        check("路径穿越被拦", b"import" not in body[:200])
    except urllib.error.HTTPError as e:
        check("路径穿越被拦", e.code in (403, 404), str(e.code))

    # ---- WebSocket 终端
    # 注意：不依赖提示符字符（root 是 #，普通用户是 $，测试夹具另有格式），
    # 只要求「连上后能收到输出、能执行命令看到回显」。
    try:
        ws = WS(f"ws://127.0.0.1:{BASE.split(':')[-1]}/ws/term?host_id={demo['id']}&cols=100&rows=30",
                auth=AUTH, timeout=30, cookie=SESSION_COOKIE)
        check("WebSocket 握手 101", ws.status == 101, str(ws.status))
        ws.send({"t": "in", "d": "echo ws-term-ready-$((6*7))\r"})
        out = ws.read_until("ws-term-ready-42", max_frames=120)
        check("终端连接并回显命令", "ws-term-ready-42" in out, out[-120:])
        ws.send({"t": "resize", "cols": 120, "rows": 40})
        ws.send({"t": "in", "d": "echo after-resize-ok\r"})
        out2 = ws.read_until("after-resize-ok", max_frames=80)
        check("resize 后仍可用", "after-resize-ok" in out2, out2[-80:])
        ws.close()
    except Exception as exc:
        check("WebSocket 终端", False, repr(exc))

    # ---- 坏请求
    st, d, _ = req("GET", "/api/nope")
    check("未知接口 404", st == 404, str(st))
    st, d, _ = req("POST", "/api/exec", {"host_id": "abc", "command": "x"})
    check("非法 host_id 422", st == 422, str(st))

    report()


def report():
    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    if FAILS:
        for f in FAILS:
            print("  -", f)
        sys.exit(1)
    print("全部通过 ✔")


if __name__ == "__main__":
    main()
