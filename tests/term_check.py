# -*- coding: utf-8 -*-
"""终端渲染一致性测试：宽字符、ANSI、备用屏、光标坐标。

    python tests/term_check.py [--port 8081]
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
    prof = tempfile.mkdtemp(prefix="sshpilot-term-")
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

        # ---------- 1. 字宽与行列数
        m = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          const probe = document.createElement('span');
          probe.style.whiteSpace = 'pre';
          probe.textContent = 'M'.repeat(50);
          t.root.appendChild(probe);
          const real = probe.getBoundingClientRect().width / 50;
          probe.remove();
          return {charW: t.charW, real: +real.toFixed(4),
                  cols: t.cols, rows: t.rows,
                  fits: Math.floor(t.root.clientWidth / real)};
        })()""")
        check("字符宽度测量精确", abs(m["charW"] - m["real"]) < 0.02,
              f"{m['charW']} vs {m['real']}")
        check("列数与实际容量一致", abs(m["cols"] - m["fits"]) <= 1,
              f"cols={m['cols']} fits={m['fits']}")

        # ---------- 2. 中文宽字符占两列
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          t.write('中文A');
          const row = t.lines[0].cells.map(c => c.c);
          return {cx: t.cx, cells: row.slice(0, 6),
                  contCount: t.lines[0].cells.slice(0, 6).filter(c => c.cont).length,
                  text: row.join('')};
        })()""")
        check("中文占两列（cx=5）", r["cx"] == 5, f"cx={r['cx']} cells={r['cells']}")
        check("宽字符右半格标记 cont", r["contCount"] == 2, f"cont={r['contCount']}")
        check("中文不被拆散", "中" in r["text"] and "文" in r["text"], str(r["text"]))

        # ---------- 3. 中文行按列数换行
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          const half = Math.floor(t.cols / 2);
          t.write('中'.repeat(half + 2));
          return {cy: t.cy, cols: t.cols, cx: t.cx};
        })()""")
        check("中文超宽时正确换行", r["cy"] >= 1, json.dumps(r))

        # ---------- 4. 提示符位置与光标
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          const p = 'root@junwei_docker:/etc# ';
          t.write(p);
          const rowEl = document.querySelector('.term-rows .row');
          const cr = t.caret.getBoundingClientRect();
          const rr = rowEl.getBoundingClientRect();
          return {
            promptLen: p.length,
            caretX: +(cr.x - rr.x).toFixed(2),
            expectX: +(p.length * t.charW).toFixed(2),
            caretY: +(cr.y - rr.y).toFixed(2),
            text: t.lines[0].cells.map(c=>c.c).join('').replace(/\\s+$/,'')
          };
        })()""")
        check("提示符横向位置精确", abs(r["caretX"] - r["expectX"]) < 0.6,
              f"caret={r['caretX']} expect={r['expectX']}")
        check("提示符纵向位置精确", abs(r["caretY"]) < 0.6, f"dy={r['caretY']}")
        check("提示符文本完整", r["text"] == "root@junwei_docker:/etc#", r["text"])

        # ---------- 5. 回车覆盖（进度条 / readline 重绘）
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          t.write('downloading 100%');
          t.write('\\r');
          t.write('done');
          const txt = t.lines[0].cells.map(c=>c.c).join('').replace(/\\s+$/,'');
          return {txt, cx: t.cx};
        })()""")
        # 'downloading 100%' 前 4 个字符被 'done' 覆盖：done + loading 100%
        check("\\r 回到行首后覆盖", r["txt"] == "doneloading 100%", r["txt"])

        # ---------- 5b. 文本后紧跟 \r\n：不能把文本写到下一行
        # 这是 bash echo 的真实帧：'cd /etc\r\n' + 新提示符
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          t.write('root@h:~# ');
          t.write('cd /etc\\r\\n');
          t.write('root@h:/etc# ');
          const texts = t.lines.map(l=>l.cells.map(c=>c.c).join('').replace(/\\s+$/,''));
          return {row0: texts[0], row1: texts[1], cy: t.cy, cx: t.cx};
        })()""")
        check("文本先落屏再换行（行0）", r["row0"] == "root@h:~# cd /etc", r["row0"])
        check("新提示符在下一行", r["row1"] == "root@h:/etc#", r["row1"])
        check("换行后光标位置正确", r["cy"] == 1 and r["cx"] == 13, json.dumps(r))

        # ---------- 5c. 一次写入包含多行
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          t.write('L1\\r\\nL2\\r\\nL3');
          const texts = t.lines.map(l=>l.cells.map(c=>c.c).join('').replace(/\\s+$/,''));
          return {l: texts.slice(0,3), cy: t.cy, cx: t.cx};
        })()""")
        check("多行一次写入正确", r["l"] == ["L1", "L2", "L3"], str(r["l"]))
        check("多行写入后光标在 L3 末", r["cy"] == 2 and r["cx"] == 2, json.dumps(r))

        # ---------- 6. 清屏
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          t.write('line1\\r\\nline2');
          t.write('\\x1b[2J');
          const blank = t.lines.every(l => l.cells.every(c => c.c === ' '));
          return {blank, cx: t.cx, cy: t.cy};
        })()""")
        check("ESC[2J 清空屏幕", r["blank"], json.dumps(r))

        # ---------- 7. 备用屏切换（vim/top/less）
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          t.write('MAIN-SCREEN\\r\\n$ ');
          t.write('\\x1b[?1049h');       // 进备用屏
          t.write('ALT-SCREEN-CONTENT');
          const altBlank = !t.lines.some(l => l.cells.map(c=>c.c).join('').includes('MAIN'));
          const altHas = t.lines.some(l => l.cells.map(c=>c.c).join('').includes('ALT-SCREEN'));
          t.write('\\x1b[?1049l');       // 回主屏
          const backMain = t.lines.some(l => l.cells.map(c=>c.c).join('').includes('MAIN'));
          const backNoAlt = !t.lines.some(l => l.cells.map(c=>c.c).join('').includes('ALT-SCREEN'));
          return {altBlank, altHas, backMain, backNoAlt};
        })()""")
        check("进入备用屏后主屏内容隐藏", r["altBlank"], json.dumps(r))
        check("备用屏可正常写内容", r["altHas"], json.dumps(r))
        check("退出备用屏恢复主屏", r["backMain"] and r["backNoAlt"], json.dumps(r))

        # ---------- 8. 光标定位
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          t.write('\\x1b[3;5H');
          const a = {cx: t.cx, cy: t.cy};
          t.write('X');
          const row2 = t.lines[2].cells.map(c=>c.c).join('');
          return {a, idx: row2.indexOf('X')};
        })()""")
        check("ESC[H 定位到第3行第5列", r["a"]["cy"] == 2 and r["a"]["cx"] == 4, json.dumps(r["a"]))
        check("定位后写入位置正确", r["idx"] == 4, f"idx={r['idx']}")

        # ---------- 9. 颜色 SGR 不外溢
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.clearAll(); t.cx = 0; t.cy = 0;
          t.write('\\x1b[31mRED\\x1b[0m plain');
          const c0 = t.lines[0].cells[0];
          const c4 = t.lines[0].cells[4];
          return {redFg: c0.fg, plainFg: c4.fg, redChar: c0.c};
        })()""")
        check("SGR 着色生效", bool(r["redFg"]), json.dumps(r))
        check("SGR 复位后不留色", r["plainFg"] is None, json.dumps(r))

        # ---------- 10. 输入法层存在且可聚焦
        r = cdp.eval("""(() => {
          const t = Array.from(state.tabs.values())[0].term;
          t.focusInput();
          const ime = t.ime;
          return {
            exists: !!ime,
            isTextarea: ime && ime.tagName === 'TEXTAREA',
            focused: ime && document.activeElement === ime,
            editable: ime && !ime.disabled && !ime.readOnly
          };
        })()""")
        check("输入承接层存在且可编辑", r["exists"] and r["isTextarea"] and r["editable"],
              json.dumps(r))
        check("终端可获取焦点", r["focused"], json.dumps(r))

        # ---------- 11. 真实 shell 往返
        cdp.eval("""(() => {
          const tb = Array.from(state.tabs.values())[0];
          tb.term.clearAll();
          tb.ws.send(JSON.stringify({t:'in', d:'echo zh-中文-test\\r'}));
          return true;
        })()""")
        ok = cdp.wait_for(
            "(() => {const t=Array.from(state.tabs.values())[0].term;"
            " return t.lines.some(l=>l.cells.map(c=>c.c).join('').includes('zh-中文-test'));})()",
            20)
        check("真实 shell 中文往返正常", ok,
              cdp.eval("(() => {const t=Array.from(state.tabs.values())[0].term;"
                       " return t.lines.map(l=>l.cells.map(c=>c.c).join('').trimEnd()).filter(Boolean).slice(-4);})()"))

        # ---------- 12. 无 JS 异常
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
    print("终端渲染全部通过 ✔")


if __name__ == "__main__":
    main()
