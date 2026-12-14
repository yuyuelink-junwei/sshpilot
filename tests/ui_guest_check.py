# -*- coding: utf-8 -*-
"""游客模式的界面验证：不登录直接进、提示条、账号菜单、数据延续。

    python tests/ui_guest_check.py [--port 8081]
"""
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
from ui_probe import CDP, find_browser, free_port, read_token, http_login  # noqa: E402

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

    token = read_token()
    q = f"?token={token}" if token else ""
    base = f"http://127.0.0.1:{args.port}"

    exe = find_browser()
    port = free_port()
    prof = tempfile.mkdtemp(prefix="sshpilot-guest-")
    proc = subprocess.Popen(
        [exe, "--headless=new", "--disable-gpu", "--no-first-run",
         f"--remote-debugging-port={port}", f"--user-data-dir={prof}",
         "--window-size=1500,950", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        cdp = CDP(port)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")

        # ---------- 全新浏览器、不登录，直接打开
        cdp.call("Page.navigate", {"url": base + "/" + q})
        time.sleep(3.5)
        st = cdp.eval("""(() => ({
          authHidden: document.querySelector('#auth').classList.contains('hidden'),
          guestBar: !document.querySelector('#guestBar').classList.contains('hidden'),
          userName: (document.querySelector('#userName')||{}).textContent,
          userRole: (document.querySelector('#userRole')||{}).textContent,
          hostsEmpty: document.querySelectorAll('#hostList li[data-id]').length === 0,
          cards: document.querySelectorAll('.preset-card').length,
          hasGuestBtn: !!document.querySelector('#btnGuest'),
          guestBtnVisible: (() => {
            const b = document.querySelector('#btnGuest');
            return b ? !b.classList.contains('hidden') : false;
          })()
        }))()""")
        check("未登录不再拦截，直接进入主界面", st["authHidden"], json.dumps(st, ensure_ascii=False))
        check("显示游客提示条", st["guestBar"], json.dumps(st, ensure_ascii=False))
        check("侧栏显示「游客」", st["userName"] == "游客", st["userName"])
        check("角色说明不含密码概念", "本浏览器" in (st["userRole"] or ""), st["userRole"])
        check("游客初始主机为空", st["hostsEmpty"], "")
        check("内置指令仍可用（145 张卡片）", st["cards"] >= 145, str(st["cards"]))

        # ---------- 账号菜单：游客引导、隐藏改密
        cdp.eval("document.querySelector('#btnUserMenu').click(), true")
        time.sleep(0.5)
        mu = cdp.eval("""(() => ({
          open: !document.querySelector('#modalUser').classList.contains('hidden'),
          guestBlock: !document.querySelector('#muGuestBlock').classList.contains('hidden'),
          pwBlock: !document.querySelector('#muPwBlock').classList.contains('hidden'),
          changeBtn: !document.querySelector('#btnChangePw').classList.contains('hidden'),
          name: document.querySelector('#muName').textContent,
          logoutText: document.querySelector('#btnLogout').textContent
        }))()""")
        check("账号菜单显示游客身份", mu["open"] and "游客" in mu["name"],
              json.dumps(mu, ensure_ascii=False))
        check("游客显示注册引导块", mu["guestBlock"], "")
        check("游客隐藏改密表单", not mu["pwBlock"] and not mu["changeBtn"], "")
        check("退出按钮文案为「退出游客模式」", "游客" in (mu["logoutText"] or ""),
              mu["logoutText"])

        # ---------- 引导去注册
        cdp.eval("document.querySelector('#muGoLogin').click(), true")
        time.sleep(0.8)
        au = cdp.eval("""(() => ({
          authVisible: !document.querySelector('#auth').classList.contains('hidden'),
          guestBtnVisible: !document.querySelector('#btnGuest').classList.contains('hidden'),
          msg: (document.querySelector('#authMsg')||{}).textContent || ''
        }))()""")
        check("点「注册 / 登录」切到登录页", au["authVisible"], json.dumps(au, ensure_ascii=False))
        check("登录页提供「不登录」入口", au["guestBtnVisible"], "")

        # ---------- 从登录页回到游客
        cdp.eval("document.querySelector('#btnGuest').click(), true")
        time.sleep(3.0)
        back = cdp.eval("""(() => ({
          authHidden: document.querySelector('#auth').classList.contains('hidden'),
          userName: (document.querySelector('#userName')||{}).textContent
        }))()""")
        check("点「不登录，先直接用」可回到游客态",
              back["authHidden"] and back["userName"] == "游客",
              json.dumps(back, ensure_ascii=False))

        # ---------- 游客点「＋ 指令」应被引导去登录（不能保存自定义指令）
        cdp.eval("document.querySelector('#btnNewPreset').click(), true")
        time.sleep(0.8)
        gate = cdp.eval("""(() => ({
          authVisible: !document.querySelector('#auth').classList.contains('hidden'),
          msg: (document.querySelector('#authMsg')||{}).textContent || '',
          locked: document.querySelector('#btnNewPreset').classList.contains('locked')
        }))()""")
        check("游客点「＋ 指令」引导登录", gate["authVisible"], json.dumps(gate, ensure_ascii=False))
        check("提示说明注册后可保存指令", "保存" in (gate["msg"] or ""), gate["msg"])
        check("新增指令按钮显示锁定标记", gate["locked"], "")

        # 回到游客态
        cdp.eval("document.querySelector('#btnGuest').click(), true")
        time.sleep(2.6)

        # ---------- 监控页签应显示「需要登录」
        cdp.eval("""(() => {
          Array.from(document.querySelectorAll('.panel-tabs button'))
            .find(b => b.dataset.panel === 'monitor').click();
          return true;
        })()""")
        time.sleep(0.8)
        mon = cdp.eval("""(() => {
          const body = document.querySelector('#monBody');
          const tab = Array.from(document.querySelectorAll('.panel-tabs button'))
            .find(b => b.dataset.panel === 'monitor');
          return {
            lockedTab: tab.classList.contains('locked'),
            text: (body.textContent||'').slice(0, 80),
            hasLoginBtn: !!document.querySelector('#monGoLogin'),
            cards: body.querySelectorAll('.mon-card').length
          };
        })()""")
        check("监控页签显示锁定标记", mon["lockedTab"], json.dumps(mon, ensure_ascii=False))
        check("监控页引导登录（不请求数据）",
              mon["hasLoginBtn"] and mon["cards"] == 0, json.dumps(mon, ensure_ascii=False))
        check("监控提示文案正确", "登录" in (mon["text"] or ""), mon["text"])

        # 切回执行页
        cdp.eval("""(() => {
          Array.from(document.querySelectorAll('.panel-tabs button'))
            .find(b => b.dataset.panel === 'run').click();
          return true;
        })()""")
        time.sleep(0.4)

        # ---------- 游客可以加主机（只在内存里），刷新后仍在
        cdp.eval("document.querySelector('#btnNewHost').click(), true")
        time.sleep(0.4)
        cdp.eval("""(() => {
          document.querySelector('#hName').value = '游客临时机';
          document.querySelector('#hHost').value = '127.0.0.1';
          document.querySelector('#hPort').value = '2222';
          document.querySelector('#hUser').value = 'demo';
          document.querySelector('#hSecret').value = 'demo1234';
          document.querySelector('#hostSave').click();
          return true;
        })()""")
        time.sleep(2.0)
        host_added = cdp.eval("""(() => {
          const li = Array.from(document.querySelectorAll('#hostList li[data-id]'))
            .find(e => e.textContent.includes('游客临时机'));
          return {found: !!li, hasTmpBadge: li ? !!li.querySelector('.tmp-badge') : false,
                  total: document.querySelectorAll('#hostList li[data-id]').length};
        })()""")
        check("游客可以添加主机", host_added["found"], json.dumps(host_added, ensure_ascii=False))
        check("主机标记为「临时」", host_added["hasTmpBadge"],
              json.dumps(host_added, ensure_ascii=False))

        # ---------- 刷新后仍是同一个游客、主机还在（会话内有效）
        cdp.call("Page.navigate", {"url": base + "/" + q})
        time.sleep(3.2)
        again = cdp.eval("""(() => ({
          authHidden: document.querySelector('#auth').classList.contains('hidden'),
          userName: (document.querySelector('#userName')||{}).textContent,
          found: Array.from(document.querySelectorAll('#hostList li[data-id]'))
            .some(e => e.textContent.includes('游客临时机'))
        }))()""")
        check("刷新后仍是游客身份（免登录）", again["authHidden"] and again["userName"] == "游客",
              json.dumps(again, ensure_ascii=False))
        check("刷新后游客的临时主机还在", again["found"], json.dumps(again, ensure_ascii=False))

        # ---------- admin 看不到游客的临时主机
        cookie = http_login(base, token)
        import urllib.request
        req = urllib.request.Request(base + "/api/state",
                                     headers={"Cookie": cookie} if cookie else {})
        with urllib.request.urlopen(req, timeout=10) as r:
            ast = json.load(r)
        names = [h["name"] for h in ast.get("hosts") or []]
        check("admin 看不到游客的临时主机",
              "游客临时机" not in names, str(names))

        # ---------- 关闭提示条
        cdp.eval("document.querySelector('#gbClose').click(), true")
        time.sleep(0.3)
        closed = cdp.eval("document.querySelector('#guestBar').classList.contains('hidden')")
        check("提示条可以关闭", closed is True, str(closed))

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
    print("游客模式界面验证通过 ✔")


if __name__ == "__main__":
    main()
