# -*- coding: utf-8 -*-
"""回滚缓冲（向上翻历史）验证。

    python tests/scrollback_check.py [--port 8081]

检查：
  1. 输出超过一屏后，早期内容仍能在 DOM 里找到
  2. 滚动容器可以向上滚到最早的一行
  3. 向上翻历史时，新输出不会把视口拽回底部
  4. 「回到底部」按钮在翻历史时出现、点后消失
  5. ESC[3J 会清空回滚缓冲
  6. 历史容量有上限，不会无限增长
  7. 真实 SSH：执行 `seq 1 200` 后能翻到第 1 行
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
    prof = tempfile.mkdtemp(prefix="sshpilot-scroll-")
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

        # ---------- 1. 写入远超一屏的内容
        st = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll();
          const rows = t.rows;
          for (let i = 1; i <= rows * 3; i++) t.write('LINE-' + String(i).padStart(3, '0') + '\\r\\n');
          return {rows, historyLen: t.history.length,
                  histRows: document.querySelectorAll('.term-history .row').length,
                  viewRows: document.querySelectorAll('.term-rows .row').length};
        })()""")
        check("滚出视口的行进入回滚缓冲", st["historyLen"] > 0, json.dumps(st))
        check("回滚缓冲渲染到 DOM", st["histRows"] == st["historyLen"], json.dumps(st))
        check("视口仍只有一屏", st["viewRows"] == st["rows"], json.dumps(st))

        # ---------- 2. 能滚到最早一行
        top = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.root.scrollTop = 0;
          const all = document.querySelector('.term-history').textContent
            + document.querySelector('.term-rows').textContent;
          return {hasFirst: all.includes('LINE-001'),
                  hasLatest: all.includes('LINE-' + String(t.rows * 3).padStart(3, '0')),
                  scrollH: t.root.scrollHeight, clientH: t.root.clientHeight};
        })()""")
        check("最早一行可见（LINE-001）", top["hasFirst"], json.dumps(top))
        check("最新一行也在（历史+视口完整）", top["hasLatest"], json.dumps(top))
        check("内容高度超过视口（可滚动）", top["scrollH"] > top["clientH"], json.dumps(top))

        # ---------- 3. 翻历史时新输出不拽回底部
        st2 = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.root.scrollTop = 0;
          const before = t.root.scrollTop;
          t.write('NEW-OUTPUT-WHILE-SCROLLED\\r\\n');
          return {before, after: t.root.scrollTop,
                  atBottom: t.isAtBottom()};
        })()""")
        check("向上翻历史时视口不被拽走",
              abs(st2["after"] - st2["before"]) < 5, json.dumps(st2))

        # ---------- 4. 回到底部按钮
        btn = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.root.scrollTop = 0;
          t.root.dispatchEvent(new Event('scroll'));
          const shownUp = !t.scrollBtn.classList.contains('hidden');
          const rect = t.scrollBtn.getBoundingClientRect();
          t.scrollBtn.click();
          const shownAfter = !t.scrollBtn.classList.contains('hidden');
          return {shownUp, shownAfter, atBottom: t.isAtBottom(),
                  w: Math.round(rect.width), h: Math.round(rect.height)};
        })()""")
        check("翻历史时出现回到底部按钮", btn["shownUp"], json.dumps(btn))
        check("点击后回到最底部并隐藏", btn["atBottom"] and not btn["shownAfter"],
              json.dumps(btn))
        check("按钮可点面积 >= 30px", btn["w"] >= 30 and btn["h"] >= 30, json.dumps(btn))

        # ---------- 5. ESC[3J 清空回滚
        st3 = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          const before = t.history.length;
          t.write('\\x1b[3J');
          return {before, after: t.history.length,
                  domRows: document.querySelectorAll('.term-history .row').length};
        })()""")
        check("ESC[3J 清空回滚缓冲",
              st3["before"] > 0 and st3["after"] == 0 and st3["domRows"] == 0,
              json.dumps(st3))

        # ---------- 6. 容量上限（临时调小上限验证机制，避免同步写几千行拖慢测试）
        st4 = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          const orig = t.maxHistory;
          t.maxHistory = 100;
          t.clearAll();
          for (let i = 0; i < 400; i++) t.write('CAP' + i + '\\r\\n');
          const len = t.history.length;
          const domRows = document.querySelectorAll('.term-history .row').length;
          t.maxHistory = orig;
          return {cap: 100, len, domRows};
        })()""", timeout=60)
        check("回滚缓冲有上限", st4["len"] <= st4["cap"], json.dumps(st4))
        check("裁剪后 DOM 与缓冲同步", st4["domRows"] == st4["len"], json.dumps(st4))

        # ---------- 7. 真实 SSH：seq 200 后能翻到第一行
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.term.clearAll();
          tb.ws.send(JSON.stringify({t:'in', d:'seq 1 200\\r'}));
          return true;
        })()""")
        ok = cdp.wait_for(
            "(() => {const t=Array.from(state.tabs.values())[0].term;"
            " return t.history.length > 0;})()", 25)
        check("真实输出滚入回滚缓冲", ok,
              str(cdp.eval("Array.from(state.tabs.values())[0].term.history.length")))

        time.sleep(1.5)
        real = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.root.scrollTop = 0;
          const text = document.body.innerText;
          return {
            hasOne: /(^|\\n)1(\\s|$)/.test(text),
            histLen: t.history.length,
            firstHist: (t.history[0] || '').replace(/<[^>]+>/g, '').trim(),
            scrollable: t.root.scrollHeight > t.root.clientHeight
          };
        })()""")
        check("能翻到 seq 的最早输出", real["hasOne"], json.dumps(real, ensure_ascii=False))
        check("真实会话内容可滚动", real["scrollable"], json.dumps(real, ensure_ascii=False))

        # ---------- 8. 无异常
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
    print("回滚缓冲验证通过 ✔")


if __name__ == "__main__":
    main()
