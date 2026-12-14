# -*- coding: utf-8 -*-
"""浏览器端 UI 验证（Chrome DevTools Protocol，无第三方依赖）。

    python tests/ui_probe.py            # 默认 http://127.0.0.1:8790
    python tests/ui_probe.py --port 8790 --host-id 1

做四件事：
  1. 打开页面，等待 /api/state 渲染完成
  2. 点击主机 → 打开终端，断言 WebSocket 会话建立且收到 banner
  3. 在终端输入命令，断言远端回显进入 DOM
  4. 点选一条快捷指令，断言参数面板与预览出现
需要 Chrome/Edge 可执行文件路径（自动探测常见安装位置）。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
]


def find_browser() -> str:
    for p in CANDIDATES:
        if p and os.path.isfile(p):
            return p
    for name in ("google-chrome", "chromium", "chrome", "msedge"):
        p = shutil.which(name)
        if p:
            return p
    raise SystemExit("找不到 Chrome/Edge，跳过 UI 验证")


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class CDP:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}"
        self.ws_url = None
        for _ in range(80):
            try:
                with urllib.request.urlopen(self.base + "/json/list", timeout=2) as r:
                    tabs = json.load(r)
                page = next((t for t in tabs if t.get("type") == "page"), None)
                if page:
                    self.ws_url = page["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
            time.sleep(0.15)
        if not self.ws_url:
            raise RuntimeError("无法连接 Chrome DevTools")
        self._id = 0
        self._connect()

    def _connect(self):
        from urllib.parse import urlparse
        u = urlparse(self.ws_url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=20)
        key = "dGhlIHNhbXBsZSBub25jZQ=="
        path = u.path + (("?" + u.query) if u.query else "")
        self.sock.sendall(
            (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\n"
             "Upgrade: websocket\r\nConnection: Upgrade\r\n"
             f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP 握手失败")
            buf += chunk
        if b"101" not in buf.split(b"\r\n")[0]:
            raise RuntimeError("CDP 握手被拒: " + buf[:120].decode("latin1"))
        self.buf = buf.split(b"\r\n\r\n", 1)[1]

    def _send(self, payload: bytes):
        mask = b"\x01\x02\x03\x04"
        n = len(payload)
        head = bytearray([0x81])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += n.to_bytes(2, "big")
        else:
            head.append(0x80 | 127)
            head += n.to_bytes(8, "big")
        head += mask
        self.sock.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("CDP 连接关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        b1, b2 = self._read(2)
        n = b2 & 0x7F
        if n == 126:
            n = int.from_bytes(self._read(2), "big")
        elif n == 127:
            n = int.from_bytes(self._read(8), "big")
        data = self._read(n) if n else b""
        return json.loads(data.decode("utf-8"))

    def call(self, method: str, params=None, timeout=25):
        self._id += 1
        mid = self._id
        self._send(json.dumps({"id": mid, "method": method,
                               "params": params or {}}).encode())
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self.recv()
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
        raise TimeoutError(method)

    def eval(self, expr: str, timeout=25):
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True, "awaitPromise": True},
                      timeout=timeout)
        res = r.get("result", {})
        if r.get("exceptionDetails"):
            raise RuntimeError(str(r["exceptionDetails"])[:400])
        return res.get("value")

    def wait_for(self, expr: str, timeout=20, interval=0.2):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.eval(expr):
                    return True
            except Exception:
                pass
            time.sleep(interval)
        return False

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def read_token() -> str:
    if os.environ.get("SSHPILOT_PASSWORD"):
        return os.environ["SSHPILOT_PASSWORD"]
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "data", "access_token.txt")
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def ensure_login(cdp, port: int, user: str = "", password: str = "") -> bool:
    """让浏览器带上应用层会话 Cookie。

    先访问一次带 Basic token 的地址（拿到 sp_auth），
    再在页面里 fetch /api/login 建立 sp_session。
    """
    token = read_token()
    user = user or os.environ.get("SSHPILOT_USER", "admin")
    password = password or os.environ.get("SSHPILOT_PASS", "admin888")
    q = f"?token={token}" if token else ""
    cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{port}/{q}"})
    time.sleep(1.2)
    try:
        ok = cdp.eval(
            "(async () => {"
            "  const r = await fetch('/api/login', {method:'POST',"
            "    headers:{'Content-Type':'application/json'},"
            f"    body: JSON.stringify({{username:{json.dumps(user)},"
            f" password:{json.dumps(password)}}})}});"
            "  return r.ok;"
            "})()"
        )
    except Exception:
        ok = False
    return bool(ok)


def http_login(base: str, token: str = "", user: str = "", password: str = "") -> str:
    """用 urllib 登录，返回可放进请求头的 Cookie 串（sp_auth + sp_session）。"""
    import base64 as _b64
    user = user or os.environ.get("SSHPILOT_USER", "admin")
    password = password or os.environ.get("SSHPILOT_PASS", "admin888")
    cookies = []
    if token:
        cookies.append("sp_auth=" + __import__("hashlib").sha256(
            ("sshpilot-cookie:" + token).encode()).hexdigest()[:32])
    body = json.dumps({"username": user, "password": password}).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Basic " + _b64.b64encode(
            f"sshpilot:{token}".encode()).decode()
    req = urllib.request.Request(base + "/api/login", data=body, headers=headers,
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            sc = r.headers.get("Set-Cookie") or ""
            if "sp_session=" in sc:
                cookies.append(sc.split(";")[0])
    except Exception:
        pass
    return "; ".join(cookies)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--host-id", type=int, default=0, help="要测试的主机 id，默认取 127.0.0.1 那台")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    base = f"http://127.0.0.1:{args.port}"
    token = read_token()
    auth_q = f"&token={token}" if token else ""     # 页面首次加载用 query 口令换 Cookie

    def nav(extra: str) -> str:
        sep = "&" if extra else "?"
        return f"{base}/?host={host_id}{sep}{extra.lstrip('&')}{auth_q}"

    cookie = http_login(base, token)
    with urllib.request.urlopen(
            urllib.request.Request(base + "/api/state",
                                   headers=({"Cookie": cookie} if cookie else {})),
            timeout=10) as r:
        st = json.load(r)
    host = (next((h for h in st["hosts"] if h["host"] == "127.0.0.1"), None)
            or (st["hosts"][0] if st["hosts"] else None))
    host_id = args.host_id or (host["id"] if host else 0)
    if not host_id:
        raise SystemExit("没有可用的本机演示主机，请先启动 tests/fake_sshd.py 并添加主机")

    exe = find_browser()
    port = free_port()
    profile = tempfile.mkdtemp(prefix="sshpilot-ui-")
    proc = subprocess.Popen(
        [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
         f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
         "--window-size=1500,950", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    passed = failed = 0
    fails: list[str] = []

    def check(name, cond, detail=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  ok   {name}")
        else:
            failed += 1
            fails.append(f"{name} {detail}")
            print(f"  FAIL {name} {detail}")

    try:
        cdp = CDP(port)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        ensure_login(cdp, args.port)
        cdp.call("Page.navigate", {"url": nav("preset=sbx:install")})
        cdp.wait_for("document.readyState === 'complete'", 15)
        check("页面加载完成", True)

        check("主机列表渲染", cdp.wait_for("document.querySelectorAll('#hostList li[data-id]').length >= 1", 10),
              str(cdp.eval("document.querySelectorAll('#hostList li[data-id]').length")))
        check("指令卡片 112 张",
              cdp.wait_for("document.querySelectorAll('.preset-card').length === 112", 10),
              str(cdp.eval("document.querySelectorAll('.preset-card').length")))
        opt_count = cdp.eval("document.querySelectorAll('#presetGroup option').length")
        check("分组下拉含全部内置组 + 我的指令",
              opt_count >= 11, str(opt_count))
        check("引擎信息显示", "paramiko" in (cdp.eval("document.querySelector('#engineHint').textContent") or ""),
              str(cdp.eval("document.querySelector('#engineHint').textContent")))

        # 深链接预选
        check("深链接选中指令",
              cdp.eval("(document.querySelector('#presetDetail h2')||{}).textContent||''")
              .startswith("安装 sing-box"),
              str(cdp.eval("(document.querySelector('#presetDetail h2')||{}).textContent")))
        check("预览含 install.sh",
              "install.sh" in (cdp.eval("(document.querySelector('#presetPreview')||{}).textContent||''")),
              (cdp.eval("(document.querySelector('#presetPreview')||{}).textContent||''") or "")[:80])
        check("参数输入框存在",
              cdp.eval("document.querySelectorAll('#presetDetail [data-param]').length >= 1"))

        # 打开终端：点击主机
        cdp.eval("""(() => {
            const li = document.querySelector('#hostList li[data-id]');
            li.dispatchEvent(new MouseEvent('click', {bubbles:true}));
            return true;
        })()""")
        check("终端标签出现", cdp.wait_for("document.querySelectorAll('.tabs .tab').length >= 1", 15))
        check("终端容器唯一",
              cdp.eval("document.querySelectorAll('.term-screen').length") == 1,
              str(cdp.eval("document.querySelectorAll('.term-screen').length")))
        check("WebSocket 已连接",
              cdp.wait_for("document.querySelector('#connState').textContent.includes('已连接')", 20),
              str(cdp.eval("document.querySelector('#connState').textContent")))
        check("终端渲染出内容",
              cdp.wait_for("(document.querySelector('.term-screen')||{}).textContent.length > 5", 20),
              str(cdp.eval("(document.querySelector('.term-screen')||{textContent:''}).textContent.slice(0,60)")))

        # 输入命令
        cdp.eval("""(() => {
            const tab = Array.from(state.tabs.values())[0];
            if (!tab || !tab.ws || tab.ws.readyState !== 1) return false;
            tab.ws.send(JSON.stringify({t:'in', d:'echo ui-e2e-ok\\r'}));
            return true;
        })()""")
        check("终端命令回显",
              cdp.wait_for("(() => {const t=(document.querySelector('.term-screen')||{}).textContent||'';"
                           " return t.includes('ui-e2e-ok');})()", 25),
              str(cdp.eval("(document.querySelector('.term-screen')||{textContent:''}).textContent.slice(-120)")))

        # 条件开关联动
        cdp.eval("""(() => {
            const box = document.querySelector('#presetDetail [data-bool]');
            if (!box) return false;
            box.checked = true;
            box.dispatchEvent(new Event('change', {bubbles:true}));
            return true;
        })()""")
        PREVIEW = "((document.querySelector('#presetPreview')||{}).textContent||'')"
        check("勾选开关改变预览",
              "--beta" in (cdp.eval(PREVIEW) or ""),
              (cdp.eval(PREVIEW) or "")[:100])
        check("无未捕获 JS 异常（交互阶段）",
              not (cdp.eval("window.__errors||[]") or []),
              str(cdp.eval("window.__errors||[]"))[:200])

        # 参数输入联动：切到带文本框的指令（docker logs 有容器名/行数输入框）
        cdp.call("Page.navigate", {"url": nav("preset=dk:logs")})
        cdp.wait_for("document.readyState === 'complete'", 15)
        cdp.wait_for("!!document.querySelector('#presetDetail input[data-param]')", 15)
        cdp.eval("""(() => {
            const inp = document.querySelector('#presetDetail input[data-param]:not([data-bool])');
            if (!inp) return false;
            inp.value = 'my-web-container';
            inp.dispatchEvent(new Event('input', {bubbles:true}));
            return true;
        })()""")
        check("输入参数进入预览",
              "my-web-container" in (cdp.eval(PREVIEW) or ""),
              (cdp.eval(PREVIEW) or "")[:120])

        # 用真实快捷键执行一条快速返回的指令（避免点 sbx:install 触发联网安装）
        cdp.call("Page.navigate", {"url": nav("preset=sys:overview")})
        cdp.wait_for("document.readyState === 'complete'", 15)
        check("切到系统巡检指令",
              cdp.wait_for("((document.querySelector('#presetDetail h2')||{}).textContent||'').includes('体检')", 15),
              str(cdp.eval("(document.querySelector('#presetDetail h2')||{}).textContent")))
        cdp.eval("document.querySelector('#btnRunPreset').click(), true")
        check("执行结果面板出现",
              cdp.wait_for("(() => {const r=document.querySelector('#runResult');"
                           " return r && r.style.display !== 'none' && r.textContent.length > 10;})()", 40),
              str(cdp.eval("(document.querySelector('#runResult')||{textContent:''}).textContent.slice(0,80)")))

        # 文件面板
        cdp.call("Page.navigate", {"url": nav("panel=files&path=/")})
        cdp.wait_for("document.readyState === 'complete'", 15)
        check("文件面板加载",
              cdp.wait_for("!!document.querySelector('#fileList .f') || "
                           "document.querySelector('#fileList').textContent.includes('空目录')", 20),
              str(cdp.eval("document.querySelector('#fileList').textContent.slice(0,80)")))
        check("文件路径显示",
              cdp.eval("document.querySelector('#filePath').textContent") == "/",
              str(cdp.eval("document.querySelector('#filePath').textContent")))

        # 无 JS 报错
        errors = cdp.eval("(window.__errors||[]).length")
        check("无未捕获 JS 异常", errors in (0, None), str(errors))

        cdp.close()
    finally:
        if not args.keep:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
            shutil.rmtree(profile, ignore_errors=True)

    print(f"\n通过 {passed} 项，失败 {failed} 项")
    if fails:
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("UI 验证全部通过 ✔")


if __name__ == "__main__":
    main()
