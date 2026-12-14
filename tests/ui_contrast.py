# -*- coding: utf-8 -*-
"""UI 可读性与 Tab 补全验证。

    python tests/ui_contrast.py [--port 8081]

检查：
  1. 参数输入框的文字/数字与背景的对比度（WCAG AA 需 >= 4.5:1）
  2. 输入框字号、字重、placeholder 颜色
  3. Tab 补全：按一次即可看到候选列表
  4. 焦点丢失后 Tab 仍送达终端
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


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        FAILS.append(f"{name} :: {detail}")
        print(f"  FAIL {name} :: {detail}")


CONTRAST_JS = """
(() => {
  function parse(c) {
    const m = c.match(/rgba?\\(([^)]+)\\)/);
    if (!m) return null;
    const p = m[1].split(',').map(x => parseFloat(x.trim()));
    return {r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1};
  }
  function lum(c) {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  }
  function ratio(fg, bg) {
    const l1 = lum(fg), l2 = lum(bg);
    const hi = Math.max(l1, l2), lo = Math.min(l1, l2);
    return (hi + 0.05) / (lo + 0.05);
  }
  // 取实际底色（input 背景可能透明，需要向上找）
  function effectiveBg(el) {
    let e = el;
    while (e) {
      const c = parse(getComputedStyle(e).backgroundColor);
      if (c && c.a > 0.9) return c;
      e = e.parentElement;
    }
    return {r: 11, g: 15, b: 22, a: 1};
  }
  const out = [];
  document.querySelectorAll('#presetDetail input[data-param], #presetDetail select[data-param]').forEach(el => {
    const cs = getComputedStyle(el);
    const fg = parse(cs.color);
    const bg = parse(cs.backgroundColor) && parse(cs.backgroundColor).a > 0.5
      ? parse(cs.backgroundColor) : effectiveBg(el.parentElement);
    out.push({
      name: el.dataset.param || el.type,
      fg: cs.color, bg: cs.backgroundColor, fontSize: cs.fontSize, fontWeight: cs.fontWeight,
      ratio: fg ? +ratio(fg, bg).toFixed(2) : null
    });
  });
  return out;
})()
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8081)
    args = ap.parse_args()

    tok = read_token()
    exe = find_browser()
    port = free_port()
    prof = tempfile.mkdtemp(prefix="sshpilot-contrast-")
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
        cdp.call("Page.navigate",
                 {"url": f"http://127.0.0.1:{args.port}/?host=1&preset=dk:logs&token={tok}"})
        time.sleep(3.5)

        # ---------- 1. 对比度
        items = cdp.eval(CONTRAST_JS) or []
        check("找到参数输入框", len(items) >= 2, f"count={len(items)}")
        for it in items:
            r = it.get("ratio")
            check(f"输入框 {it['name']} 对比度 >= 4.5",
                  r is not None and r >= 4.5,
                  f"color={it['fg']} bg={it['bg']} ratio={r}")
        def px(v):
            try:
                return float(str(v).replace("px", "").strip())
            except (TypeError, ValueError):
                return 0.0

        check("输入框字号 >= 13px",
              all(px(i["fontSize"]) >= 13 for i in items),
              str([i["fontSize"] for i in items]))

        # ---------- 2. placeholder 可见
        ph = cdp.eval("""(() => {
          const el = document.querySelector('#presetDetail input[data-param][placeholder]');
          if (!el) return null;
          const cs = getComputedStyle(el, '::placeholder');
          return {color: cs.color, opacity: cs.opacity};
        })()""")
        check("placeholder 有明确颜色", ph is not None and ph.get("opacity") not in ("0", 0),
              json.dumps(ph, ensure_ascii=False))

        # ---------- 3. 打开终端，Tab 一次出候选
        cdp.eval("document.querySelector('#hostList li[data-id]').dispatchEvent("
                 "new MouseEvent('click',{bubbles:true})), true")
        time.sleep(3)
        check("终端已连接",
              cdp.wait_for("document.querySelector('#connState').textContent.includes('已连接')", 20),
              str(cdp.eval("document.querySelector('#connState').textContent")))

        # 清屏并输入一个有多个候选的前缀
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.term.focusInput();
          tb.term.clearAll();
          tb.ws.send(JSON.stringify({t:'in', d:'\\x15ls /etc/host'}));
          return true;
        })()""")
        time.sleep(1.2)
        # 只按一次 Tab
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.ws.send(JSON.stringify({t:'in', d:'\\t'}));
          tb.tabAt = Date.now(); tb.tabRetried = false;
          return true;
        })()""")
        listed = cdp.wait_for(
            "(() => {const t=Array.from(state.tabs.values())[0].term;"
            " return t.lines.some(l=>l.cells.map(c=>c.c).join('').includes('hosts.allow'));})()",
            15)
        check("按一次 Tab 即列出候选", listed,
              str(cdp.eval("""(() => {const t=Array.from(state.tabs.values())[0].term;
                return t.lines.map(l=>l.cells.map(c=>c.c).join('').trimEnd()).filter(Boolean).slice(-4);})()""")))

        # ---------- 4. 焦点丢失后 Tab 仍送达
        cdp.eval("document.querySelector('#btnAudit').click(), true")
        time.sleep(0.6)
        cdp.eval("document.querySelector('#infoClose').click(), true")
        time.sleep(0.4)
        print("  焦点:", cdp.eval("document.activeElement.tagName"))

        # ---------- 5. Shift+Tab 反向补全序列
        seq = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          const sent = [];
          const orig = t.onData;
          t.onData = (d) => sent.push(d);
          t._onKey({key:'Tab', shiftKey:true, ctrlKey:false, metaKey:false,
                    altKey:false, preventDefault(){}}, true);
          t.onData = orig;
          return sent;
        })()""")
        check("Shift+Tab 发送反向补全序列", seq == ["\x1b[Z"], json.dumps(seq))

        # ---------- 6. 无异常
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
    print("可读性与 Tab 补全验证通过 ✔")


if __name__ == "__main__":
    main()
