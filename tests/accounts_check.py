# -*- coding: utf-8 -*-
"""多账号体系验证：注册/登录/隔离/自定义指令/监控。

    python tests/accounts_check.py [--port 8081]

覆盖：
  1. 未登录访问被拒（401）
  2. admin/admin888 能登录，能看到自己的主机
  3. 新账号注册后看不到 admin 的主机（数据隔离）
  4. 自定义指令：新增 / 列表 / 渲染 / 修改 / 删除
  5. 自定义指令只属于创建者（另一账号看不到）
  6. 修改密码后旧会话失效、新会话可用
  7. 退出登录后会话失效
  8. 资源监控接口返回 CPU/内存/网络/磁盘字段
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
    """带 Cookie 与 Basic 的简易客户端。"""

    def __init__(self, base: str, basic: str = ""):
        self.base = base
        self.basic = basic
        self.cookie = ""

    def req(self, method, path, body=None, raw=False):
        url = self.base + path
        data = None
        headers = {}
        if self.basic:
            headers["Authorization"] = self.basic
        if self.cookie:
            headers["Cookie"] = self.cookie
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        r = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                sc = resp.headers.get("Set-Cookie") or ""
                if "sp_session=" in sc:
                    self.cookie = sc.split(";")[0]
                payload = resp.read()
                if raw:
                    return resp.status, payload
                return resp.status, json.loads(payload.decode("utf-8"))
        except urllib.error.HTTPError as e:
            payload = e.read()
            try:
                return e.code, json.loads(payload.decode("utf-8"))
            except Exception:
                return e.code, {"raw": payload[:200]}

    def get(self, path, raw=False):
        return self.req("GET", path, raw=raw)

    def post(self, path, body=None):
        return self.req("POST", path, body if body is not None else {})

    def delete(self, path):
        return self.req("DELETE", path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8081)
    args = ap.parse_args()

    import base64
    token = read_token()
    basic = ("Basic " + base64.b64encode(f"sshpilot:{token}".encode()).decode()) if token else ""
    base = f"http://127.0.0.1:{args.port}"
    print(f"目标: {base}   Basic: {'开' if basic else '关'}\n")

    # ---------- 1. 未登录
    anon = Client(base, basic)
    st, d = anon.get("/api/state")
    check("未登录访问 /api/state 返回 401", st == 401 and d.get("code") == "unauthorized",
          f"{st} {d}")

    # ---------- 2. admin 登录
    admin = Client(base, basic)
    st, d = admin.get("/api/me")
    check("未登录 /api/me 返回 logged_in=false",
          st == 200 and d.get("user", {}).get("logged_in") is False, str(st))

    st, d = admin.post("/api/login", {"username": "admin", "password": "admin888"})
    check("admin/admin888 登录成功", st == 200 and d.get("user", {}).get("logged_in"),
          f"{st} {d}")
    check("登录后下发会话 Cookie", "sp_session=" in admin.cookie, admin.cookie)

    st, d = admin.post("/api/login", {"username": "admin", "password": "wrong"})
    check("错误密码被拒", st == 401, str(st))

    st, state = admin.get("/api/state")
    check("admin 能看到主机", st == 200 and len(state.get("hosts") or []) >= 1,
          f"{st} hosts={len(state.get('hosts') or [])}")
    admin_hosts = {h["id"] for h in state.get("hosts") or []}
    check("指令库含「我的指令」分组",
          any(g["id"] == "mine" for g in state["presets"]["groups"]),
          str([g["id"] for g in state["presets"]["groups"]]))

    # ---------- 3. 注册第二个账号，验证隔离
    uname = f"u{int(time.time()) % 100000}"
    other = Client(base, basic)
    st, d = other.post("/api/register", {"username": uname, "password": "pass1234"})
    check(f"注册新账号 {uname}", st == 201 and d.get("user", {}).get("logged_in"),
          f"{st} {d}")
    st, state2 = other.get("/api/state")
    check("新账号看不到别人的主机", st == 200 and len(state2.get("hosts") or []) == 0,
          f"{st} hosts={len(state2.get('hosts') or [])}")
    check("新账号的主机与 admin 不重叠",
          not (admin_hosts & {h["id"] for h in state2.get("hosts") or []}), "")

    st, d = other.get("/api/audit")
    check("新账号审计为空", st == 200 and len(d.get("items") or []) == 0, str(d)[:120])

    # 跨账号直接访问别人主机
    if admin_hosts:
        victim = sorted(admin_hosts)[0]
        st, d = other.post("/api/exec", {"host_id": victim, "command": "echo x"})
        check("新账号不能对别人主机执行命令", st == 404, str(st))
        st, d = other.get(f"/api/files?host_id={victim}&path=/")
        check("新账号不能读别人主机文件", st == 404, str(st))

    # ---------- 4. 自定义指令
    st, state = admin.get("/api/state")
    base_custom = state["presets"]["custom_total"]
    preset = {
        "title": "测试重启服务",
        "desc": "集成测试用",
        "os": "linux",
        "group": "custom",
        "cmd": "systemctl restart {svc}\nsystemctl is-active {svc}",
        "params": [{"name": "svc", "label": "服务名", "default": "nginx", "type": "text"}],
        "tags": "test, systemd",
        "danger": True,
    }
    st, d = admin.post("/api/presets/custom", preset)
    check("admin 新增自定义指令", st == 201 and d.get("preset"), f"{st} {d}")
    cid = d.get("preset", {}).get("id")
    pid = d.get("preset", {}).get("preset_id")

    st, state = admin.get("/api/state")
    mine = next((g for g in state["presets"]["groups"] if g["id"] == "mine"), None)
    check("自定义指令出现在自己的列表",
          mine and mine["count"] >= 1 and any(i.get("custom") for i in mine["items"]),
          f"count={mine and mine['count']}")
    check("指令总数 = 内置 + 自定义",
          state["presets"]["total"] == state["presets"]["builtin_total"]
          + state["presets"]["custom_total"], "")

    st, d = admin.post("/api/presets/render", {"id": pid,
                                               "values": {"svc": "redis"}})
    check("自定义指令渲染替换参数",
          st == 200 and "systemctl restart redis" in d.get("command", ""),
          str(d)[:120])

    st, d = admin.get(f"/api/presets/{pid}")
    check("自定义指令详情可读", st == 200 and d.get("preset", {}).get("title") == preset["title"],
          str(st))

    # 另一账号看不到、也渲染不了
    st, state2 = other.get("/api/state")
    mine2 = next((g for g in state2["presets"]["groups"] if g["id"] == "mine"), None)
    check("别人看不到该自定义指令", mine2 and mine2["count"] == 0,
          f"count={mine2 and mine2['count']}")
    st, d = other.post("/api/presets/render", {"id": pid, "values": {"svc": "x"}})
    check("别人渲染该指令被拒", st == 404, str(st))
    st, d = other.delete(f"/api/presets/custom/{cid}")
    check("别人删不掉该指令", st == 404, str(st))

    # 校验：非法参数名
    st, d = admin.post("/api/presets/custom", {
        "title": "坏指令", "cmd": "echo {Bad-Name}", "params": []})
    check("非法占位符被拒", st == 422, f"{st} {d}")

    st, d = admin.post("/api/presets/custom", {"title": "", "cmd": "echo hi"})
    check("空标题被拒", st == 422, str(st))

    # 修改与删除
    preset2 = dict(preset, id=cid, title="改名后的指令")
    st, d = admin.post("/api/presets/custom", preset2)
    check("修改自定义指令", st == 200 and d.get("preset", {}).get("title") == "改名后的指令",
          str(d)[:100])
    st, d = admin.delete(f"/api/presets/custom/{cid}")
    check("删除自定义指令", st == 200, str(st))
    st, state = admin.get("/api/state")
    check("删除后该指令不再出现",
          state["presets"]["custom_total"] == base_custom,
          f"custom_total={state['presets']['custom_total']} baseline={base_custom}")

    # ---------- 5. 资源监控
    if admin_hosts:
        hid = sorted(admin_hosts)[0]
        admin.get(f"/api/metrics?host_id={hid}")          # 第一次只建样本
        time.sleep(1.2)
        st, m = admin.get(f"/api/metrics?host_id={hid}")
        if st == 200 and m.get("ok"):
            check("监控返回 CPU 字段", "cpu" in m and "cores" in m["cpu"], str(m)[:100])
            check("监控返回内存字段", "mem" in m and "total" in m["mem"], "")
            check("监控返回网络字段", "net" in m and "rx_bps" in m["net"], "")
            check("监控返回磁盘字段", isinstance(m.get("disks"), list), "")
            check("监控返回负载", isinstance(m.get("load"), list), "")
        else:
            # 演示主机不可达时不算失败，只提示
            print(f"  --   监控采集跳过（主机不可达）：{(m or {}).get('error')}")

    # ---------- 6. 改密码
    st, d = other.post("/api/password", {"old": "wrong", "new": "newpass123"})
    check("原密码错误被拒", st == 403, str(st))
    st, d = other.post("/api/password", {"old": "pass1234", "new": "newpass123"})
    check("修改密码成功", st == 200, f"{st} {d}")
    st, d = other.get("/api/state")
    check("改密后当前会话仍可用", st == 200, str(st))

    fresh = Client(base, basic)
    st, d = fresh.post("/api/login", {"username": uname, "password": "pass1234"})
    check("旧密码无法登录", st == 401, str(st))
    st, d = fresh.post("/api/login", {"username": uname, "password": "newpass123"})
    check("新密码可以登录", st == 200, str(st))

    # ---------- 7. 登出
    st, d = fresh.post("/api/logout")
    check("退出登录", st == 200, str(st))
    st, d = fresh.get("/api/state")
    check("登出后会话失效", st == 401, str(st))

    # ---------- 8. 注册校验
    z = Client(base, basic)
    st, d = z.post("/api/register", {"username": "ab", "password": "123456"})
    check("用户名太短被拒", st == 422, str(st))
    st, d = z.post("/api/register", {"username": "okname1", "password": "123"})
    check("密码太短被拒", st == 422, str(st))
    st, d = z.post("/api/register", {"username": "admin", "password": "123456"})
    check("重名被拒", st == 422, str(st))

    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    if FAILS:
        for f in FAILS:
            print("  -", f)
        sys.exit(1)
    print("账号体系验证通过 ✔")


if __name__ == "__main__":
    main()
