# -*- coding: utf-8 -*-
"""大输出压力测试：验证回滚缓冲在几千行时仍流畅。

    python tests/perf_check.py [--port 8081]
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8081)
    args = ap.parse_args()

    tok = read_token()
    exe = find_browser()
    port = free_port()
    prof = tempfile.mkdtemp(prefix="sshpilot-perf-")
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
                 {"url": f"http://127.0.0.1:{args.port}/?host=1&token={tok}"})
        time.sleep(3)
        cdp.eval("document.querySelector('#hostList li[data-id]').dispatchEvent("
                 "new MouseEvent('click',{bubbles:true})), true")
        time.sleep(3)

        print("== 同步写入 3000 行 ==")
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll();
          const t0 = performance.now();
          for (let i = 0; i < 3000; i++) {
            t.write('stress-line-' + i + ' 0123456789 abcdefghij\\r\\n');
          }
          return {ms: Math.round(performance.now() - t0),
                  hist: t.history.length,
                  domRows: document.querySelectorAll('.term-history .row').length};
        })()""", timeout=120)
        print("  " + json.dumps(r))
        check("3000 行写入耗时 < 4000ms", r["ms"] < 4000, f"{r['ms']}ms")
        check("回滚缓冲已满（受上限约束）", r["hist"] > 2000, str(r["hist"]))
        check("历史 DOM 行数与缓冲一致", r["domRows"] == r["hist"],
              f"dom={r['domRows']} hist={r['hist']}")

        print("\n== 远端 seq 1 5000 ==")
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.term.clearAll();
          window.__t0 = performance.now();
          tb.ws.send(JSON.stringify({t:'in', d:'seq 1 5000; echo SEQ-DONE\\r'}));
          return true;
        })()""")
        # 尾部在视口里、历史在缓冲里，所以要查整屏文本
        ok = cdp.wait_for(
            "(() => {const b=document.querySelector('.term-history').textContent"
            " + document.querySelector('.term-rows').textContent;"
            " return b.includes('SEQ-DONE');})()", 45)
        elapsed = cdp.eval("Math.round(performance.now() - window.__t0)")
        time.sleep(0.6)
        r2 = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          const el = document.querySelector('.term-history');
          const txt = (n) => (el.children[n] || {textContent: ''}).textContent.trim();
          return {hist: t.history.length,
                  domRows: el.children.length,
                  scrollH: t.root.scrollHeight,
                  firstDom: txt(0),
                  lastDom: txt(el.children.length - 1)};
        })()""")
        print("  " + json.dumps(r2, ensure_ascii=False) + f"  完成: {ok}  耗时: {elapsed}ms")
        check("远端大输出完整到达（含尾部标记）", ok, str(r2))
        check("历史 DOM 与缓冲长度一致", r2["domRows"] == r2["hist"],
              f"dom={r2['domRows']} hist={r2['hist']}")
        check("5000 行输出耗时 < 15000ms", elapsed < 15000, f"{elapsed}ms")
        check("页面仍可交互（无异常）", not (cdp.eval("window.__errors||[]") or []),
              str(cdp.eval("window.__errors||[]"))[:200])

        print("\n== 滚到最顶部检查内容完整性 ==")
        r3 = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.root.scrollTop = 0;
          const hist = document.querySelector('.term-history');
          const first = (hist.children[0] || {textContent: ''}).textContent.trim();
          const last = (hist.children[hist.children.length - 1] || {textContent: ''}).textContent.trim();
          return {first, last, childCount: hist.children.length,
                  scrollTop: Math.round(t.root.scrollTop)};
        })()""")
        print("  " + json.dumps(r3, ensure_ascii=False))
        check("滚到顶部后 scrollTop=0", r3["scrollTop"] == 0, json.dumps(r3))
        check("顶部有内容（非空白）", len(r3["first"]) > 0, json.dumps(r3, ensure_ascii=False))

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
    print("性能检查通过 ✔")


if __name__ == "__main__":
    main()
