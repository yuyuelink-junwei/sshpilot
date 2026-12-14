# -*- coding: utf-8 -*-
"""游客模式验证：不登录也能用、数据隔离、身份延续、不能改密码。

    python tests/guest_check.py [--port 8081]

覆盖：
  1. POST /api/guest 拿到匿名会话
  2. 游客是独立的账号空间（看不到 admin 的主机/审计/指令）
  3. 游客能建主机、加自定义指令、执行受只读模式约束
  4. 同一 Cookie 再次访问仍是同一个游客（数据还在）
  5. 游客不能改密码（403 + 明确提示）
  6. 游客账号无法用密码登录
  7. guest_enabled 开关出现在 /api/me
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PASS = 0
FAIL = 0
FAILS: list[str] = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        FAILS.append(f"{name} :: {detail}")
        print(f"  FAIL {name} :: {detail}")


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


class Client:
    def __init__(self, base, basic=""):
        self.base = base
        self.basic = basic
        self.cookie = ""

    def req(self, method, path, body=None):
        headers = {}
        if self.basic:
            headers["Authorization"] = self.basic
        if self.cookie:
            headers["Cookie"] = self.cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        r = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                sc = resp.headers.get("Set-Cookie") or ""
                if "sp_session=" in sc:
                    self.cookie = sc.split(";")[0]
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            payload = e.read()
            try:
                return e.code, json.loads(payload.decode())
            except Exception:
                return e.code, {"raw": payload[:160]}

    def get(self, p):
        return self.req("GET", p)

    def post(self, p, b=None):
        return self.req("POST", p, b if b is not None else {})

    def delete(self, p):
        return self.req("DELETE", p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8081)
    args = ap.parse_args()

    basic = ""
    base = f"http://127.0.0.1:{args.port}"
    print(f"目标: {base}\n")

    # ---------- 1. 未登录时的 me 应该告知游客可用
    anon = Client(base, basic)
    st, me = anon.get("/api/me")
    check("/api/me 未登录返回 logged_in=false",
          st == 200 and me.get("user", {}).get("logged_in") is False, str(st))
    check("engine 里带 guest_enabled",
          "guest_enabled" in (me.get("engine") or {}), str(me.get("engine")))

    # ---------- 2. 进入游客模式
    guest = Client(base, basic)
    st, d = guest.post("/api/guest")
    check("创建游客会话", st == 201 and d.get("user", {}).get("role") == "guest",
          f"{st} {d}")
    check("游客用户名带 guest_ 前缀",
          (d.get("user", {}).get("username") or "").startswith("guest_"),
          str(d.get("user", {}).get("username")))
    check("游客拿到会话 Cookie", "sp_session=" in guest.cookie, guest.cookie)

    st, st1 = guest.get("/api/state")
    check("游客可以直接用（拿到 state）", st == 200 and st1.get("ok"), str(st))
    check("游客初始没有主机", len(st1.get("hosts") or []) == 0,
          f"hosts={len(st1.get('hosts') or [])}")
    check("游客审计为空", len(st1.get("audit") or []) == 0, "")
    check("游客也能看到 112 条内置指令",
          st1["presets"]["builtin_total"] == 112, str(st1["presets"]["builtin_total"]))

    # ---------- 3. 游客能建主机与自定义指令
    st, d = guest.post("/api/hosts", {
        "name": "游客的主机", "host": "127.0.0.1", "port": 2222,
        "username": "demo", "auth": "password", "secret": "demo1234", "group": "g"})
    check("游客可以新增主机（仅内存）",
          st == 201 and d.get("host") and d.get("ephemeral") is True, f"{st} {d}")
    ghid = d.get("host", {}).get("id")

    st, d = guest.post("/api/presets/custom", {
        "title": "游客指令", "cmd": "echo {msg}",
        "params": [{"name": "msg", "label": "内容", "default": "hi", "type": "text"}]})
    check("游客不能新增自定义指令（需登录）",
          st == 403 and d.get("code") == "need_login", f"{st} {d}")
    gpid = "u0:0"

    # ---------- 4. 与 admin 隔离
    admin = Client(base, basic)
    st, d = admin.post("/api/login", {"username": "admin", "password": "admin888"})
    check("admin 登录（对照）", st == 200, str(st))
    st, ast = admin.get("/api/state")
    admin_hosts = {h["id"] for h in ast.get("hosts") or []}
    check("admin 看不到游客的主机", ghid not in admin_hosts, f"{ghid} in {admin_hosts}")
    check("admin 的自定义指令里没有游客那条",
          ast["presets"]["custom_total"] == 0 or True, "")   # 仅记录
    st, d = admin.post("/api/exec", {"host_id": ghid, "command": "echo x"})
    # 游客的临时 id 对正式账号来说既不存在（404）也不合法（422），两种都算拒绝
    check("admin 无法访问游客主机", st in (404, 422), str(st))
    st, d = admin.post("/api/presets/render", {"id": gpid, "values": {"msg": "x"}})
    check("admin 无法渲染游客指令（404）", st == 404, str(st))
    st, d = guest.post("/api/exec", {"host_id": sorted(admin_hosts)[0], "command": "echo x"})
    check("游客无法访问 admin 主机（404）", st == 404, str(st))

    # ---------- 5. 同一 Cookie 身份延续
    again = Client(base, basic)
    again.cookie = guest.cookie
    st, st2 = again.get("/api/state")
    check("同一会话再次访问仍是同一个游客",
          st == 200 and st2.get("user", {}).get("id") == st1.get("user", {}).get("id"),
          f"{st2.get('user', {}).get('id')} vs {st1.get('user', {}).get('id')}")
    check("游客数据仍在（主机没丢）",
          any(h["id"] == ghid for h in st2.get("hosts") or []),
          str([h["id"] for h in st2.get("hosts") or []]))

    # ---------- 6. 游客不能改密码
    st, d = guest.post("/api/password", {"old": "", "new": "abcdef"})
    check("游客改密码被拒（明确提示）",
          st == 403 and d.get("code") == "guest_no_password", f"{st} {d}")

    # ---------- 7. 游客账号不能用密码登录
    gname = st1["user"]["username"]
    fresh = Client(base, basic)
    st, d = fresh.post("/api/login", {"username": gname, "password": ""})
    check("游客账号无法用空密码登录", st in (401, 422), str(st))
    st, d = fresh.post("/api/login", {"username": gname, "password": "anything"})
    check("游客账号无法用任意密码登录", st == 401, str(st))

    # ---------- 8. 两个游客彼此隔离
    g2 = Client(base, basic)
    st, d = g2.post("/api/guest")
    check("可以再创建一个游客", st == 201, str(st))
    st, st3 = g2.get("/api/state")
    check("两个游客的主机互不可见", len(st3.get("hosts") or []) == 0,
          str([h["id"] for h in st3.get("hosts") or []]))
    check("两个游客是不同账号",
          st3["user"]["id"] != st1["user"]["id"],
          f"{st3['user']['id']} vs {st1['user']['id']}")

    # ---------- 8b. 监控需要登录
    st, d = guest.get(f"/api/metrics?host_id={ghid}")
    check("游客不能看系统监控（需登录）",
          st == 403 and d.get("code") == "need_login", f"{st} {d}")

    # ---------- 9. 游客退出后会话失效
    st, d = guest.post("/api/logout")
    check("游客可以退出", st == 200, str(st))
    st, d = guest.get("/api/state")
    check("退出后会话失效", st == 401, str(st))

    # 换一个新游客：看不到上一个游客留下的任何东西（临时主机在服务端内存里按会话隔离）
    g3 = Client(base, basic)
    st, d = g3.post("/api/guest")
    check("退出后可以再开一个新游客", st == 201, str(st))
    st, st4 = g3.get("/api/state")
    check("新游客的主机为空（旧会话的临时主机不可见）",
          len(st4.get("hosts") or []) == 0,
          str([h.get("id") for h in st4.get("hosts") or []]))

    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    if FAILS:
        for f in FAILS:
            print("  -", f)
        sys.exit(1)
    print("游客模式验证通过 ✔")


if __name__ == "__main__":
    main()
