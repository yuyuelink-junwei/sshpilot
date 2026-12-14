# -*- coding: utf-8 -*-
"""移动端适配验证：多视口下检查布局、抽屉、按键条、可点面积。

    python tests/mobile_check.py [--port 8081]

覆盖 iPhone SE / iPhone 14 / 横屏 / 平板 四种视口，检查：
  1. 无横向溢出（body 宽度 <= 视口宽度）
  2. 三栏没有同时并排挤爆
  3. 抽屉默认隐藏，点按钮能打开/关闭
  4. 底部按键条可见、按钮高度 >= 36px（可点面积）
  5. 终端占满可用高度
  6. 没有元素宽度超出视口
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
from ui_probe import CDP, find_browser, free_port, read_token, ensure_login# noqa: E402

PASS = 0
FAIL = 0
FAILS: list[str] = []

VIEWPORTS = [
    ("iPhone SE", 375, 667, 2, True),
    ("iPhone 14", 390, 844, 3, True),
    ("安卓常见", 360, 800, 3, True),
    ("iPhone 横屏", 844, 390, 3, True),
    ("iPhonePM 横屏", 926, 428, 3, True),
    ("iPad 竖屏", 768, 1024, 2, True),
    ("iPad 横屏", 1024, 768, 2, True),
    ("桌面 1400", 1400, 900, 1, False),
]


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

    tok = read_token()
    exe = find_browser()
    port = free_port()
    prof = tempfile.mkdtemp(prefix="sshpilot-mobile-")
    proc = subprocess.Popen(
        [exe, "--headless=new", "--disable-gpu", "--no-first-run",
         "--hide-scrollbars",
         f"--remote-debugging-port={port}", f"--user-data-dir={prof}",
         "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        cdp = CDP(port)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        ensure_login(cdp, args.port)
        cdp.call("Emulation.setTouchEmulationEnabled", {"enabled": True})

        for label, w, h, dpr, mobile in VIEWPORTS:
            print(f"\n=== {label}  {w}x{h} @{dpr}x ===")
            cdp.call("Emulation.setDeviceMetricsOverride", {
                "width": w, "height": h, "deviceScaleFactor": dpr, "mobile": mobile})
            cdp.call("Page.navigate",
                     {"url": f"http://127.0.0.1:{args.port}/?host=1&token={tok}"})
            time.sleep(3.0)

            m = cdp.eval("""(() => {
              const de = document.documentElement;
              const vw = window.innerWidth;
              const overflowX = de.scrollWidth - vw;
              // 找出真正超出视口的元素
              const bad = [];
              document.querySelectorAll('#app *, .modal *').forEach(el => {
                const r = el.getBoundingClientRect();
                if (r.width > 0 && r.right > vw + 1.5) {
                  const cs = getComputedStyle(el);
                  if (cs.position === 'fixed' || cs.display === 'none') return;
                  bad.push({cls: (el.className || el.tagName) + '', right: Math.round(r.right), w: Math.round(r.width)});
                }
              });
              const mo = document.querySelector('.mobar');
              const kb = document.querySelector('.keybar');
              const main = document.querySelector('.main');
              const side = document.querySelector('.side');
              const panel = document.querySelector('.panel');
              // 从 matrix 里取 translateX，比字符串比较可靠
              const tx = (el) => {
                if (!el) return null;
                const t = getComputedStyle(el).transform;
                const m = t.match(/matrix\\(([^)]+)\\)/);
                return m ? +(m[1].split(',')[4]) : 0;
              };
              return {
                vw, overflowX,
                overflowing: bad.slice(0, 6),
                coarse: matchMedia('(pointer: coarse)').matches,
                mobileLayout: typeof isMobileLayout === 'function' ? isMobileLayout() : null,
                isMobileCSS: getComputedStyle(mo).display !== 'none',
                keybarVisible: kb ? getComputedStyle(kb).display !== 'none' : false,
                keybarBtnH: kb ? Math.round((kb.querySelector('button') || {getBoundingClientRect:()=>({height:0})}).getBoundingClientRect().height) : 0,
                sideX: tx(side),
                sideW: side ? Math.round(side.getBoundingClientRect().width) : 0,
                panelX: tx(panel),
                panelW: panel ? Math.round(panel.getBoundingClientRect().width) : 0,
                mainW: main ? Math.round(main.getBoundingClientRect().width) : 0,
                termH: Math.round(document.querySelector('#termHost').getBoundingClientRect().height),
                appH: Math.round(document.querySelector('#app').getBoundingClientRect().height)
              };
            })()""")

            # 期望：窄屏，或触屏且不超过 1100px
            expect_mobile = (w <= 900) or (m.get("coarse") and w <= 1100)
            # main 元素在 JS 里取不到变量名，用 querySelector 补
            if m.get("mainW") is None:
                m["mainW"] = cdp.eval("Math.round(document.querySelector('.main').getBoundingClientRect().width)")

            check(f"{label}: 无横向溢出", m["overflowX"] <= 1,
                  f"overflowX={m['overflowX']} bad={m['overflowing']}")
            check(f"{label}: 布局判定符合预期（{'移动' if expect_mobile else '桌面'}）",
                  m["mobileLayout"] is expect_mobile,
                  f"mobile={m['mobileLayout']} coarse={m['coarse']} w={w}")

            if expect_mobile:
                check(f"{label}: 启用移动端布局", m["isMobileCSS"], json.dumps(m))
                check(f"{label}: 按键条可见", m["keybarVisible"], json.dumps(m))
                check(f"{label}: 按键高度 >= 36px", m["keybarBtnH"] >= 36, f"h={m['keybarBtnH']}")
                check(f"{label}: 终端占满宽度",
                      abs(m["mainW"] - m["vw"]) <= 2, f"main={m['mainW']} vw={m['vw']}")
                # 收起状态：左侧抽屉 translateX 为负、右侧为正，且都挪出了视口
                check(f"{label}: 左侧抽屉默认收起",
                      m["sideX"] is not None and m["sideX"] <= -m["sideW"] * 0.9,
                      f"x={m['sideX']} w={m['sideW']}")
                check(f"{label}: 右侧面板默认收起",
                      m["panelX"] is not None and m["panelX"] >= m["panelW"] * 0.9,
                      f"x={m['panelX']} w={m['panelW']}")
                check(f"{label}: 终端占据主要高度",
                      m["termH"] > m["appH"] * 0.5,
                      f"term={m['termH']} app={m['appH']}")
            else:
                check(f"{label}: 桌面三栏保留", not m["isMobileCSS"], json.dumps(m))
                check(f"{label}: 按键条隐藏", not m["keybarVisible"], json.dumps(m))
                check(f"{label}: 三栏都有宽度",
                      m["sideW"] > 100 and m["panelW"] > 100 and m["mainW"] > 300,
                      json.dumps(m))

        # ---- 抽屉交互（用手机视口）
        print("\n=== 抽屉与按键条交互 ===")
        cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 3, "mobile": True})
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{args.port}/?host=1&token={tok}"})
        time.sleep(3.2)

        cdp.eval("document.querySelector('#mBtnHosts').click(), true")
        time.sleep(0.5)
        st = cdp.eval("""(() => {
          const s = document.querySelector('.side');
          const mask = document.querySelector('#drawerMask');
          const r = s.getBoundingClientRect();
          return {open: s.classList.contains('open'),
                  left: Math.round(r.left),
                  maskVisible: !mask.classList.contains('hidden'),
                  width: Math.round(r.width)};
        })()""")
        check("点 ☰ 打开主机抽屉", st["open"] and st["left"] >= -1, json.dumps(st))
        check("抽屉宽度不超过 90vw", st["width"] <= 360, json.dumps(st))
        check("遮罩出现", st["maskVisible"], json.dumps(st))

        cdp.eval("document.querySelector('#drawerMask').click(), true")
        time.sleep(0.6)
        st2 = cdp.eval("document.querySelector('.side').classList.contains('open')")
        check("点遮罩关闭抽屉", st2 is False, str(st2))

        cdp.eval("document.querySelector('#mBtnCmds').click(), true")
        time.sleep(0.5)
        st3 = cdp.eval("""(() => ({
          shown: document.body.classList.contains('show-presets'),
          listVisible: getComputedStyle(document.querySelector('#presetList')).display !== 'none',
          cards: document.querySelectorAll('.preset-card').length
        }))()""")
        check("点 ⌘ 展开快捷指令", st3["shown"] and st3["listVisible"], json.dumps(st3))
        check("指令卡片已渲染", st3["cards"] == 112, str(st3["cards"]))

        # 展开时不能盖住底部按键条
        overlap = cdp.eval("""(() => {
          const kb = document.querySelector('.keybar').getBoundingClientRect();
          const bar = document.querySelector('.preset-bar').getBoundingClientRect();
          const list = document.querySelector('.presetList') || document.querySelector('#presetList');
          const lr = list.getBoundingClientRect();
          return {
            kbTop: Math.round(kb.top), kbBottom: Math.round(kb.bottom),
            barBottom: Math.round(bar.bottom), barTop: Math.round(bar.top),
            listBottom: Math.round(lr.bottom), listTop: Math.round(lr.top),
            vh: window.innerHeight
          };
        })()""")
        check("快捷指令条不遮挡按键条",
              overlap["barBottom"] <= overlap["kbTop"] + 1,
              json.dumps(overlap))
        check("候选列表不遮挡快捷指令条",
              overlap["listBottom"] <= overlap["barTop"] + 1,
              json.dumps(overlap))
        check("快捷指令层在视口内",
              overlap["listTop"] >= 0 and overlap["barBottom"] <= overlap["vh"] + 1,
              json.dumps(overlap))

        # 选一条指令 → 应自动打开参数面板
        cdp.eval("document.querySelector('#presetList .preset-card').click(), true")
        time.sleep(0.7)
        st4 = cdp.eval("""(() => ({
          panelOpen: document.querySelector('.panel').classList.contains('open'),
          runVisible: !document.querySelector('#panelRun').classList.contains('hidden'),
          hasDetail: !!document.querySelector('#presetDetail .detail'),
          presetsHidden: !document.body.classList.contains('show-presets')
        }))()""")
        check("选指令后自动打开参数面板", st4["panelOpen"] and st4["hasDetail"], json.dumps(st4))
        check("选指令后收起快捷指令层", st4["presetsHidden"], json.dumps(st4))

        # 按键条发键（需先有活动会话）
        cdp.eval("document.querySelector('#mBtnHosts').click(), true")
        time.sleep(0.4)
        cdp.eval("document.querySelector('#hostList li[data-id]').dispatchEvent("
                 "new MouseEvent('click',{bubbles:true})), true")
        time.sleep(3.0)
        conn = cdp.eval("document.querySelector('#connState').textContent")
        check("移动端可从抽屉连接主机", "已连接" in (conn or ""), str(conn))

        got = cdp.eval("""(() => {
          const tab = Array.from(state.tabs.values())[0];
          if (!tab || !tab.ws || tab.ws.readyState !== 1) return {err: 'no ws'};
          const sent = [];
          const orig = tab.term.onData;
          tab.term.onData = (d) => sent.push(d);
          ['esc','tab','ctrlc','up','enter'].forEach(k => {
            document.querySelector('#keybar button[data-key="' + k + '"]').click();
          });
          tab.term.onData = orig;
          return {sent};
        })()""")
        expect = ["\x1b", "\t", "\x03", "\x1b[A", "\r"]
        check("按键条发送正确控制序列", got.get("sent") == expect, json.dumps(got))

        # 按键条真正驱动远端（Tab 补全 / Ctrl-C）
        live = cdp.eval("""(() => {
          const tab = Array.from(state.tabs.values())[0];
          tab.term.clearAll();
          tab.term.onData('clear\\r');
          return true;
        })()""")
        time.sleep(1.2)
        cdp.eval("""(() => {
          const tab = Array.from(state.tabs.values())[0];
          document.querySelector('#keybar button[data-key="esc"]');
          tab.term.onData('ls /etc/host');
          return true;
        })()""")
        time.sleep(1.0)
        cdp.eval("document.querySelector('#keybar button[data-key=\"tab\"]').click(), true")
        time.sleep(2.0)
        listed = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          return t.lines.map(l=>l.cells.map(c=>c.c).join('')).join('\\n');
        })()""")
        check("按键条 Tab 触发远端补全", "hosts" in (listed or ""), (listed or "")[-120:])

        # 粘滞 Ctrl
        ctrl = cdp.eval("""(() => {
          const tab = Array.from(state.tabs.values())[0];
          if (!tab || !tab.term) return {err: 'no tab'};
          const btn = document.querySelector('#keybar button[data-key="ctrl"]');
          btn.click();
          const armed = !!tab.term.stickyCtrl;
          const active = btn.classList.contains('active');
          btn.click();
          return {armed, active, after: !!tab.term.stickyCtrl};
        })()""")
        check("Ctrl 粘滞键可开关", ctrl.get("armed") and ctrl.get("active") and not ctrl.get("after"),
              json.dumps(ctrl))

        # 终端可聚焦
        focus = cdp.eval("""(() => {
          const tab = Array.from(state.tabs.values())[0];
          if (!tab || !tab.term) return {err: 'no tab'};
          tab.term.focusInput();
          return {focused: document.activeElement === tab.term.ime,
                  tag: document.activeElement.tagName};
        })()""")
        check("终端输入层可聚焦", focus.get("focused") is True, json.dumps(focus))

        # 无异常
        errs = cdp.eval("window.__errors||[]")
        check("无未捕获 JS 异常", not errs, str(errs)[:300])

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
    print("移动端适配验证通过 ✔")


if __name__ == "__main__":
    main()
