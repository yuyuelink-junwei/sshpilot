# -*- coding: utf-8 -*-
"""界面冒烟：登录页、账号菜单、自定义指令编辑器、监控面板渲染。"""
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
from ui_probe import CDP, find_browser, free_port, read_token, ensure_login  # noqa: E402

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

    exe = find_browser()
    port = free_port()
    prof = tempfile.mkdtemp(prefix="sshpilot-ui2-")
    proc = subprocess.Popen(
        [exe, "--headless=new", "--disable-gpu", "--no-first-run",
         f"--remote-debugging-port={port}", f"--user-data-dir={prof}",
         "--window-size=1500,950", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        cdp = CDP(port)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")

        token = read_token()
        q = f"?token={token}" if token else ""
        # ---------- 未登录：默认会先进游客态，从提示条右侧进登录页
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{args.port}/{q}"})
        time.sleep(3.2)
        entered_guest = cdp.eval(
            "document.querySelector('#auth').classList.contains('hidden')")
        if entered_guest:
            check("未登录默认进入游客态（不拦截）", True, "")
            cdp.eval("document.querySelector('#gbLogin').click(), true")
            time.sleep(0.8)
        st = cdp.eval("""(() => {
          const a = document.querySelector('#auth');
          return {
            authVisible: a && !a.classList.contains('hidden'),
            hasUser: !!document.querySelector('#authUser'),
            hasPass: !!document.querySelector('#authPass'),
            hasSubmit: !!document.querySelector('#authSubmit'),
            hint: (document.querySelector('#authHint')||{}).textContent||'',
            pass2Hidden: document.querySelector('#authPass2Wrap').classList.contains('hidden')
          };
        })()""")
        check("未登录显示登录页", st["authVisible"], json.dumps(st, ensure_ascii=False))
        check("登录页有用户名/密码/按钮",
              st["hasUser"] and st["hasPass"] and st["hasSubmit"], "")
        check("提示里给出初始账号", "admin888" in st["hint"], st["hint"])
        check("登录模式不显示确认密码框", st["pass2Hidden"], "")

        # 切到注册
        cdp.eval("document.querySelector('.auth-tabs button[data-tab=\"register\"]').click(), true")
        time.sleep(0.3)
        st2 = cdp.eval("""(() => ({
          pass2Visible: !document.querySelector('#authPass2Wrap').classList.contains('hidden'),
          btn: document.querySelector('#authSubmit').textContent
        }))()""")
        check("切换到注册显示确认密码", st2["pass2Visible"] and "注册" in st2["btn"],
              json.dumps(st2, ensure_ascii=False))

        # 错误密码提示
        cdp.eval("""(() => {
          document.querySelector('.auth-tabs button[data-tab="login"]').click();
          document.querySelector('#authUser').value = 'admin';
          document.querySelector('#authPass').value = 'definitely-wrong';
          document.querySelector('#authForm').dispatchEvent(new Event('submit', {cancelable:true}));
          return true;
        })()""")
        time.sleep(1.5)
        msg = cdp.eval("(document.querySelector('#authMsg')||{}).textContent||''")
        check("密码错误有提示", "错误" in msg or "不正确" in msg, msg)

        # ---------- 正常登录
        ok = ensure_login(cdp, args.port)
        check("登录成功", ok, "")
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{args.port}/?host=1{q.replace('?','&')}"})
        time.sleep(2.8)
        st3 = cdp.eval("""(() => {
          return {
            authHidden: document.querySelector('#auth').classList.contains('hidden'),
            user: (document.querySelector('#userName')||{}).textContent,
            role: (document.querySelector('#userRole')||{}).textContent,
            avatar: (document.querySelector('#userAvatar')||{}).textContent,
            hasNewPresetBtn: !!document.querySelector('#btnNewPreset'),
            panelTabs: Array.from(document.querySelectorAll('.panel-tabs button')).map(b=>b.textContent.trim())
          };
        })()""")
        check("登录后进入主界面", st3["authHidden"], json.dumps(st3, ensure_ascii=False))
        check("侧栏显示当前账号", st3["user"] == "admin", st3["user"])
        check("显示管理员角色", "管理" in (st3["role"] or ""), st3["role"])
        check("头像取首字母", (st3["avatar"] or "").lower() == "a", st3["avatar"])
        check("有「＋ 指令」按钮", st3["hasNewPresetBtn"], "")
        check("面板含执行/文件/监控三个页签",
              st3["panelTabs"] == ["执行", "文件", "监控"], str(st3["panelTabs"]))

        # ---------- 账号菜单
        cdp.eval("document.querySelector('#btnUserMenu').click(), true")
        time.sleep(0.4)
        st4 = cdp.eval("""(() => ({
          open: !document.querySelector('#modalUser').classList.contains('hidden'),
          name: document.querySelector('#muName').textContent,
          hosts: document.querySelector('#muHosts').textContent,
          hasOld: !!document.querySelector('#pwOld'),
          hasLogout: !!document.querySelector('#btnLogout')
        }))()""")
        check("账号菜单可打开", st4["open"], json.dumps(st4, ensure_ascii=False))
        check("账号菜单显示用户名与主机数",
              st4["name"] == "admin" and st4["hosts"].isdigit(), json.dumps(st4, ensure_ascii=False))
        check("账号菜单含改密与登出", st4["hasOld"] and st4["hasLogout"], "")
        cdp.eval("document.querySelector('#userCancel').click(), true")

        # ---------- 自定义指令编辑器
        cdp.eval("document.querySelector('#btnNewPreset').click(), true")
        time.sleep(0.4)
        st5 = cdp.eval("""(() => ({
          open: !document.querySelector('#modalPreset').classList.contains('hidden'),
          title: document.querySelector('#presetModalTitle').textContent,
          hasCmd: !!document.querySelector('#pCmd'),
          hasParams: !!document.querySelector('#pParams'),
          delHidden: document.querySelector('#presetDelete').classList.contains('hidden')
        }))()""")
        check("新增指令弹窗可打开", st5["open"] and "新增" in st5["title"], json.dumps(st5, ensure_ascii=False))
        check("弹窗含命令与参数输入", st5["hasCmd"] and st5["hasParams"], "")
        check("新增时隐藏删除按钮", st5["delHidden"], "")

        # 通过 UI 保存一条
        cdp.eval("""(() => {
          document.querySelector('#pTitle').value = 'UI 测试指令';
          document.querySelector('#pCmd').value = 'echo {what}';
          document.querySelector('#pParams').value = JSON.stringify([{name:'what',label:'内容',default:'hi',type:'text'}]);
          document.querySelector('#presetSave').click();
          return true;
        })()""")
        time.sleep(2.0)
        st6 = cdp.eval("""(() => {
          const cards = Array.from(document.querySelectorAll('.preset-card'))
            .filter(e => e.textContent.includes('UI 测试指令'));
          return {saved: cards.length > 0,
                  isCustom: cards.length ? cards[0].classList.contains('custom') : false,
                  hasMine: cards.length ? !!cards[0].querySelector('.mine') : false};
        })()""")
        check("UI 保存后出现自定义卡片", st6["saved"], json.dumps(st6, ensure_ascii=False))
        check("卡片带自定义标记", st6["hasCustom"] if "hasCustom" in st6 else st6["isCustom"],
              json.dumps(st6, ensure_ascii=False))

        # 清理：删掉这条
        cdp.eval("""(() => {
          const c = Array.from(document.querySelectorAll('.preset-card'))
            .find(e => e.textContent.includes('UI 测试指令'));
          if (c) c.click();
          return true;
        })()""")
        time.sleep(0.8)
        cdp.eval("document.querySelector('#btnEditPreset') && document.querySelector('#btnEditPreset').click(), true")
        time.sleep(0.6)
        cdp.eval("""
          (window.confirm = () => true),
          (document.querySelector('#presetDelete')||{click(){}}).click(),
          true
        """)
        time.sleep(1.8)
        left = cdp.eval("""Array.from(document.querySelectorAll('.preset-card'))
          .filter(e => e.textContent.includes('UI 测试指令')).length""")
        check("可删除自定义指令", left == 0, f"left={left}")

        # ---------- 监控面板
        cdp.eval("""(() => {
          Array.from(document.querySelectorAll('.panel-tabs button'))
            .find(b => b.dataset.panel === 'monitor').click();
          return true;
        })()""")
        time.sleep(4.5)
        st7 = cdp.eval("""(() => {
          const body = document.querySelector('#monBody');
          return {
            visible: !document.querySelector('#panelMonitor').classList.contains('hidden'),
            text: (body.textContent || '').slice(0, 200),
            cards: body.querySelectorAll('.mon-card').length,
            hasCpu: (body.textContent || '').includes('CPU'),
            hasMem: (body.textContent || '').includes('内存'),
            hasNet: (body.textContent || '').includes('网络'),
            hasDisk: (body.textContent || '').includes('磁盘'),
            hasAuto: !!document.querySelector('#monAuto')
          };
        })()""")
        check("监控页签可见", st7["visible"], json.dumps(st7, ensure_ascii=False)[:160])
        check("自动刷新开关存在", st7["hasAuto"], "")
        if st7["cards"]:
            check("监控渲染出卡片", st7["cards"] >= 3, str(st7["cards"]))
            check("含 CPU / 内存 / 网络 / 磁盘",
                  st7["hasCpu"] and st7["hasMem"] and st7["hasNet"] and st7["hasDisk"],
                  st7["text"][:120])
        else:
            print(f"  --   监控未取到数据（主机可能不可达）：{st7['text'][:80]}")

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
    print("界面冒烟通过 ✔")


if __name__ == "__main__":
    main()
