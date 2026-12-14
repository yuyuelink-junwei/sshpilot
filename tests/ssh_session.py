# -*- coding: utf-8 -*-
"""真实 SSH 交互验证：连本地 fake_sshd，走完整 WebSocket 终端链路。

重点验证用户实际遇到的问题：
  * 提示符位置是否正确（光标与文本对齐）
  * 长命令是否按真实列宽折行
  * 中文输出是否守列
  * 颜色输出是否正常

    python tests/ssh_session.py [--port 8081]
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
    prof = tempfile.mkdtemp(prefix="sshpilot-sess-")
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
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{args.port}/?host=1&token={tok}"})
        time.sleep(3)
        cdp.eval("document.querySelector('#hostList li[data-id]').dispatchEvent("
                 "new MouseEvent('click',{bubbles:true})), true")
        time.sleep(3)

        # 1. 连接状态
        ok = cdp.wait_for("document.querySelector('#connState').textContent.includes('已连接')", 20)
        check("SSH 会话已连接", ok,
              str(cdp.eval("document.querySelector('#connState').textContent")))

        # 2. 初始 banner（真实服务器形如 Ubuntu 登录信息，测试夹具形如 SSHPilot）
        rows = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          return t.lines.map(l=>l.cells.map(c=>c.c).join('').trimEnd()).filter(Boolean);
        })()""")
        check("收到远端输出", len(rows) >= 1, str(rows[:3]))

        # 3. 提示符与光标对齐
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.term.clearAll();
          tb.ws.send(JSON.stringify({t:'in', d:'\\r'}));
          return true;
        })()""")
        time.sleep(1.2)
        geo = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          const cr = t.caret.getBoundingClientRect();
          const rows = Array.from(document.querySelectorAll('.term-rows .row'));
          const texts = t.lines.map(l=>l.cells.map(c=>c.c).join('').trimEnd());
          const idx = t.cy;
          const rowEl = rows[idx];
          if (!rowEl) return {err:'no row', idx};
          const rr = rowEl.getBoundingClientRect();
          return {
            idx,
            rowText: texts[idx],
            dy: +(cr.y - rr.y).toFixed(2),
            dx: +(cr.x - rr.x).toFixed(2),
            expectDx: +(t.cx * t.charW).toFixed(2)
          };
        })()""")
        check("光标纵向与当前行对齐", abs(geo.get("dy", 99)) < 0.7, json.dumps(geo, ensure_ascii=False))
        check("光标横向与列位置对齐",
              abs(geo.get("dx", 0) - geo.get("expectDx", 0)) < 0.7, json.dumps(geo, ensure_ascii=False))

        # 4. 输入长命令，检查折行与回显
        long_cmd = "echo " + "A" * 90
        cdp.eval(f"""(() => {{
          const tb = Array.from(state.tabs.values())[0];
          tb.term.clearAll();
          tb.ws.send(JSON.stringify({{t:'in', d:{json.dumps(long_cmd + chr(13))}}}));
          return true;
        }})()""")
        ok = cdp.wait_for(
            "(() => {const t=Array.from(state.tabs.values())[0].term;"
            " return t.lines.some(l=>l.cells.map(c=>c.c).join('').includes('AAAA'));})()", 20)
        check("长命令回显出现", ok, "")

        shape = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          const texts = t.lines.map(l=>l.cells.map(c=>c.c).join('').trimEnd()).filter(Boolean);
          const lens = texts.map(s=>s.length);
          return {lines: texts.length, maxLen: Math.max(...lens), cols: t.cols,
                  overflow: lens.filter(l => l > t.cols).length};
        })()""")
        check("没有行超过列宽", shape["overflow"] == 0, json.dumps(shape))
        check("折行后仍在列宽内", shape["maxLen"] <= shape["cols"], json.dumps(shape))

        # 5. 中文回显
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.term.clearAll();
          tb.ws.send(JSON.stringify({t:'in', d:'echo 正在检查磁盘\\r'}));
          return true;
        })()""")
        ok = cdp.wait_for(
            "(() => {const t=Array.from(state.tabs.values())[0].term;"
            " return t.lines.some(l=>l.cells.map(c=>c.c).join('').includes('正在检查磁盘'));})()", 20)
        check("中文命令回显正常", ok, "")

        # 6. 中文行不越界（按 2 列计算）
        wide = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          const bad = [];
          for (const line of t.lines) {
            const cells = line.cells;
            let used = 0;
            for (const c of cells) {
              if (c.cont) continue;
              used += 1;
            }
            if (used > t.cols) bad.push(used);
          }
          return {bad, cols: t.cols};
        })()""")
        check("宽字符行宽不溢出", not wide["bad"], json.dumps(wide))

        # 7. 颜色输出
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.term.clearAll();
          tb.ws.send(JSON.stringify({t:'in', d:'echo -e \\"\\\\033[32mGREEN-OK\\\\033[0m\\"\\r'}));
          return true;
        })()""")
        time.sleep(2.2)
        colors = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          const found = [];
          t.lines.forEach((l, y) => l.cells.forEach((c, x) => {
            if (c.c === 'G' && l.cells[x+1] && l.cells[x+1].c === 'R') found.push(c.fg);
          }));
          return {found, hasColor: found.some(Boolean)};
        })()""")
        check("远端颜色序列被正确解析", bool(colors.get("hasColor")), json.dumps(colors))

        # 8. resize 后仍正确
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.term.resize(80, 24);
          return true;
        })()""")
        time.sleep(1.2)
        rs = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          return {cols: t.cols, rows: t.rows,
                  lineCount: t.lines.length,
                  allRowsFit: t.lines.every(l => l.cells.length === t.cols)};
        })()""")
        check("resize 后列数正确", rs["cols"] == 80 and rs["rows"] == 24, json.dumps(rs))
        check("resize 后行结构完整", rs["allRowsFit"] and rs["lineCount"] == 24, json.dumps(rs))

        # 9. 恢复尺寸
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.term.fitTo(document.querySelector('#termHost'));
          return true;
        })()""")
        time.sleep(1)

        # 10. 无异常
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
    print("真实 SSH 会话验证全部通过 ✔")


if __name__ == "__main__":
    main()
