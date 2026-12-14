# -*- coding: utf-8 -*-
"""管理后台验证：权限、用户管理、注册/游客开关。

    python tests/admin_check.py [--port 8081]

覆盖：
  1. 普通账号访问 admin 接口被拒（403）
  2. 管理员可看概览与用户列表
  3. 拒绝非管理员删除/停用他人
  4. 停用账号：该账号会话立即失效、无法登录
  5. 重置密码：旧密码失效、新密码可登录
  6. 删除账号：数据一并清掉
  7. 关闭注册后 /api/register 被拒；重新打开后恢复
  8. 关闭游客后 /api/guest 被拒；重新打开后恢复
  9. 不能停用/删除管理员自己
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


class C:
    def __init__(self, base):
        self.base = base
        self.cookie = ""

    def req(self, method, path, body=None):
        h = {"Content-Type": "application/json"}
        if self.cookie:
            h["Cookie"] = self.cookie
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=25) as resp:
                sc = resp.headers.get("Set-Cookie") or ""
                if "sp_session=" in sc:
                    self.cookie = sc.split(";")[0]
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            payload = e.read()
            try:
                return e.code, json.loads(payload.decode())
            except Exception:
                return e.code, {"raw": payload[:120]}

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
    base = f"http://127.0.0.1:{args.port}"
    print(f"目标: {base}\n")

    admin = C(base)
    st, d = admin.post("/api/login", {"username": "admin", "password": "admin888"})
    check("管理员登录", st == 200 and d["user"]["role"] == "admin", str(st))

    # ---------- 概览与用户列表
    st, d = admin.get("/api/admin/overview")
    ov = d.get("overview") or {}
    check("管理员可读概览", st == 200 and ov.get("users", 0) >= 1, f"{st} {ov}")
    check("概览含各项统计",
          all(k in ov for k in ("users", "members", "guests", "hosts", "presets", "audits")),
          str(list(ov.keys())))
    check("概览返回开关状态",
          "allow_register" in (ov.get("settings") or {}), str(ov.get("settings")))

    st, d = admin.get("/api/admin/users")
    users = d.get("users") or []
    check("管理员可读用户列表", st == 200 and len(users) >= 1, str(st))
    me = next((u for u in users if u["username"] == "admin"), None)
    check("用户条目带统计字段",
          me and all(k in me for k in ("hosts", "presets", "audits", "sessions")),
          str(me))
    check("管理员自己被标记为 is_self", me and me.get("is_self") is True, "")
    check("管理员不可被停用/删除",
          me and me.get("can_disable") is False and me.get("can_delete") is False, str(me))

    # ---------- 普通账号越权
    uname = f"m{int(time.time()) % 100000}"
    member = C(base)
    st, d = member.post("/api/register", {"username": uname, "password": "pass1234"})
    check("注册普通账号", st == 201, f"{st} {d}")
    check("普通账号 is_admin=false",
          member.get("/api/me")[1]["engine"].get("is_admin") is False, "")
    for path in ("/api/admin/overview", "/api/admin/users"):
        st, _ = member.get(path)
        check(f"普通账号访问 {path} 被拒", st == 403, str(st))
    st, _ = member.post("/api/admin/settings", {"allow_register": False})
    check("普通账号改设置被拒", st == 403, str(st))

    # 找到普通账号 id
    st, d = admin.get("/api/admin/users")
    target = next(u for u in d["users"] if u["username"] == uname)
    uid = target["id"]

    st, d = member.post(f"/api/admin/users/{uid}", {"action": "status", "status": "disabled"})
    check("普通账号停用他人被拒", st == 403, str(st))

    # ---------- 停用
    st, d = admin.post(f"/api/admin/users/{uid}", {"action": "status", "status": "disabled"})
    check("管理员停用账号", st == 200, f"{st} {d}")
    st, _ = member.get("/api/state")
    check("停用后该账号会话立即失效", st == 401, str(st))
    st, d = C(base).post("/api/login", {"username": uname, "password": "pass1234"})
    check("停用后无法登录", st in (401, 403), str(st))

    st, d = admin.post(f"/api/admin/users/{uid}", {"action": "status", "status": "active"})
    check("管理员重新启用", st == 200, str(st))
    again = C(base)
    st, d = again.post("/api/login", {"username": uname, "password": "pass1234"})
    check("启用后可正常登录", st == 200, str(st))

    # ---------- 重置密码
    st, d = admin.post(f"/api/admin/users/{uid}",
                       {"action": "reset_password", "password": "newpass99"})
    check("管理员重置密码", st == 200, f"{st} {d}")
    st, d = C(base).post("/api/login", {"username": uname, "password": "pass1234"})
    check("重置后旧密码失效", st == 401, str(st))
    st, d = C(base).post("/api/login", {"username": uname, "password": "newpass99"})
    check("重置后新密码可登录", st == 200, str(st))

    # ---------- 不能动管理员自己
    st, d = admin.post(f"/api/admin/users/{me['id']}",
                       {"action": "status", "status": "disabled"})
    check("不能停用管理员", st == 422, f"{st} {d}")
    st, d = admin.post(f"/api/admin/users/{me['id']}", {"action": "delete"})
    check("不能删除管理员", st == 422, f"{st} {d}")

    # ---------- 注册开关
    st, d = admin.post("/api/admin/settings", {"allow_register": False})
    check("关闭注册", st == 200 and d["settings"]["allow_register"] is False, f"{st} {d}")
    st, d = C(base).post("/api/register",
                         {"username": f"z{int(time.time()) % 99999}", "password": "abcdef"})
    check("关闭后注册被拒", st == 403 and d.get("code") == "register_closed", f"{st} {d}")
    st, d = C(base).get("/api/me")
    check("/api/me 反映注册已关闭",
          d["engine"].get("allow_register") is False, str(d.get("engine")))
    st, d = admin.post("/api/admin/settings", {"allow_register": True})
    check("重新打开注册", st == 200 and d["settings"]["allow_register"] is True, str(st))
    st, d = C(base).post("/api/register",
                         {"username": f"z{int(time.time()) % 99999}", "password": "abcdef"})
    check("打开后注册恢复正常", st == 201, f"{st} {d}")

    # ---------- 游客开关
    st, d = admin.post("/api/admin/settings", {"allow_guest": False})
    check("关闭游客模式", st == 200, f"{st} {d}")
    st, d = C(base).post("/api/guest")
    check("关闭后游客被拒", st == 403 and d.get("code") == "guest_disabled", f"{st} {d}")
    st, d = admin.post("/api/admin/settings", {"allow_guest": True})
    check("重新打开游客", st == 200, f"{st} {d}")
    st, d = C(base).post("/api/guest")
    check("打开后游客恢复正常", st == 201, f"{st} {d}")

    # ---------- 删除账号
    st, d = admin.post(f"/api/admin/users/{uid}", {"action": "delete"})
    check("管理员删除账号", st == 200, f"{st} {d}")
    st, d = admin.get("/api/admin/users")
    check("删除后列表里没有该账号",
          not any(u["username"] == uname for u in d["users"]),
          str([u["username"] for u in d["users"]]))
    st, d = C(base).post("/api/login", {"username": uname, "password": "newpass99"})
    check("删除后无法登录", st == 401, str(st))

    # ---------- 越权参数
    st, d = admin.post("/api/admin/users/abc", {"action": "delete"})
    check("非法用户 id 被路由拦下", st == 404, str(st))
    st, d = admin.post("/api/admin/users/999999", {"action": "delete"})
    check("不存在的用户返回 404", st == 404, str(st))
    st, d = admin.post("/api/admin/users/1", {"action": "no_such"})
    check("未知操作被拒", st in (422, 403), str(st))

    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    if FAILS:
        for f in FAILS:
            print("  -", f)
        sys.exit(1)
    print("管理后台验证通过 ✔")


if __name__ == "__main__":
    main()
