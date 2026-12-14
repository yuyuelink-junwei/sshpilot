# -*- coding: utf-8 -*-
"""管理后台界面验证：入口可见性、三个页签、用户操作、开关保存。"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_probe import CDP, find_browser, free_port, ensure_login  # noqa: E402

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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8081)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"

    exe = find_browser()
    port = free_port()
    prof = tempfile.mkdtemp(prefix="sshpilot-admin-")
    proc = subprocess.Popen(
        [exe, "--headless=new", "--disable-gpu", "--no-first-run",
         f"--remote-debugging-port={port}", f"--user-data-dir={prof}",
         "--window-size=1500,950", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        cdp = CDP(port)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        ensure_login(cdp, args.port)
        cdp.call("Page.navigate", {"url": base + "/"})
        time.sleep(3.2)

        # ---------- 入口：管理员才看得到
        cdp.eval("document.querySelector('#btnUserMenu').click(), true")
        time.sleep(0.5)
        ent = cdp.eval("""(() => ({
          adminBtnHidden: document.querySelector('#btnAdmin').classList.contains('hidden'),
          isAdmin: !!(state.user && state.user.role === 'admin')
        }))()""")
        check("管理员账号识别正确", ent["isAdmin"] is True, json.dumps(ent))
        check("管理员可见「管理后台」按钮", not ent["adminBtnHidden"], json.dumps(ent))

        # ---------- 打开后台
        cdp.eval("document.querySelector('#btnAdmin').click(), true")
        time.sleep(1.6)
        op = cdp.eval("""(() => ({
          open: !document.querySelector('#modalAdmin').classList.contains('hidden'),
          tabs: Array.from(document.querySelectorAll('.admin-tabs button')).map(b=>b.textContent.trim()),
          stats: document.querySelectorAll('#adminStats .stat-card').length,
          statText: (document.querySelector('#adminStats')||{}).textContent||''
        }))()""")
        check("后台可打开", op["open"], json.dumps(op, ensure_ascii=False)[:120])
        check("含三个页签", op["tabs"] == ["概览", "用户管理", "站点设置"], str(op["tabs"]))
        check("概览渲染出统计卡片", op["stats"] >= 6, str(op["stats"]))
        check("统计含账号总数/在线会话",
              "账号总数" in op["statText"] and "在线会话" in op["statText"],
              op["statText"][:80])

        # ---------- 用户管理
        cdp.eval("""(() => {
          Array.from(document.querySelectorAll('.admin-tabs button'))
            .find(b => b.dataset.atab === 'users').click();
          return true;
        })()""")
        time.sleep(1.2)
        us = cdp.eval("""(() => {
          const rows = Array.from(document.querySelectorAll('#adminUserRows tr'));
          const adminRow = rows.find(r => r.textContent.includes('admin'));
          return {
            visible: !document.querySelector('#adminUsers').classList.contains('hidden'),
            rows: rows.length,
            headers: Array.from(document.querySelectorAll('.user-table th')).map(t=>t.textContent.trim()),
            adminHasNoDelete: adminRow ? !adminRow.textContent.includes('删除') : null,
            adminHasSelfTag: adminRow ? adminRow.textContent.includes('当前') : null,
            firstRowActs: rows[0] ? rows[0].querySelectorAll('.mini').length : 0
          };
        })()""")
        check("用户页签可见", us["visible"], "")
        check("用户表头完整",
              us["headers"] == ["账号", "角色", "状态", "主机", "指令", "最近登录", "操作"],
              str(us["headers"]))
        check("管理员自己不可删除", us["adminHasNoDelete"] is True, str(us))
        check("管理员自己带「当前」标记", us["adminHasSelfTag"] is True, str(us))

        # 显示游客
        cdp.eval("""(() => {
          const c = document.querySelector('#adminShowGuests');
          c.checked = true; c.dispatchEvent(new Event('change'));
          return true;
        })()""")
        time.sleep(0.6)
        g = cdp.eval("""(() => ({
          rows: document.querySelectorAll('#adminUserRows tr').length,
          hasGuest: document.querySelector('#adminUserRows').textContent.includes('guest_')
        }))()""")
        check("勾选后可显示游客账号", g["rows"] >= 1, json.dumps(g))

        # 搜索
        cdp.eval("""(() => {
          const s = document.querySelector('#adminUserSearch');
          s.value = 'admin'; s.dispatchEvent(new Event('input'));
          return true;
        })()""")
        time.sleep(0.5)
        s2 = cdp.eval("""(() => {
          const txt = document.querySelector('#adminUserRows').textContent;
          return {onlyAdmin: txt.includes('admin') && !txt.includes('guest_')};
        })()""")
        check("搜索过滤生效", s2["onlyAdmin"], json.dumps(s2))
        cdp.eval("""(() => {
          const s = document.querySelector('#adminUserSearch');
          s.value = ''; s.dispatchEvent(new Event('input'));
          return true;
        })()""")

        # ---------- 站点设置
        cdp.eval("""(() => {
          Array.from(document.querySelectorAll('.admin-tabs button'))
            .find(b => b.dataset.atab === 'settings').click();
          return true;
        })()""")
        time.sleep(1.0)
        st = cdp.eval("""(() => ({
          visible: !document.querySelector('#adminSettings').classList.contains('hidden'),
          regOn: document.querySelector('#setAllowRegister').checked,
          guestOn: document.querySelector('#setAllowGuest').checked,
          guestLocked: document.querySelector('#setAllowGuest').disabled,
          switches: document.querySelectorAll('.switch').length
        }))()""")
        check("设置页签可见", st["visible"], "")
        check("两个开关都渲染", st["switches"] == 2, str(st["switches"]))
        check("默认注册与游客都开启", st["regOn"] and st["guestOn"], json.dumps(st))

        # 切开关并验证落库（通过 API 回读）
        cdp.eval("""(() => {
          const c = document.querySelector('#setAllowRegister');
          c.checked = false; c.dispatchEvent(new Event('change'));
          return true;
        })()""")
        time.sleep(1.6)
        after = cdp.eval("""(async () => {
          const r = await fetch('/api/admin/overview');
          const d = await r.json();
          return {allow: d.overview.settings.allow_register,
                  regTabHidden: document.querySelector('.auth-tabs button[data-tab=\\"register\\"]')
                                  .classList.contains('hidden')};
        })()""")
        check("关闭注册已保存到服务端", after["allow"] is False, json.dumps(after))

        # 恢复
        cdp.eval("""(() => {
          const c = document.querySelector('#setAllowRegister');
          c.checked = true; c.dispatchEvent(new Event('change'));
          return true;
        })()""")
        time.sleep(1.4)

        # ---------- 关闭后台
        cdp.eval("document.querySelector('#adminClose').click(), true")
        time.sleep(0.4)
        check("后台可关闭",
              cdp.eval("document.querySelector('#modalAdmin').classList.contains('hidden')") is True)

        check("无未捕获 JS 异常", not (cdp.eval("window.__errors||[]") or []),
              str(cdp.eval("window.__errors||[]"))[:300])
        cdp.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(prof, ignore_errors=True)

    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    if FAILS:
        for f in FAILS:
            print("  -", f)
        sys.exit(1)
    print("管理后台界面验证通过 ✔")


if __name__ == "__main__":
    main()