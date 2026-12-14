/* SSHPilot 前端：自研轻量终端 + 主机管理 + 快捷指令 + SFTP 文件 */
"use strict";

/* ============================================================
   0. 小工具
   ============================================================ */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  let data = null;
  try { data = await res.json(); } catch (e) {
    data = { ok: false, error: `HTTP ${res.status}` };
  }
  // 未登录 / 会话过期：任何接口都会 401，统一弹回登录页
  if (res.status === 401 && data && data.code === "unauthorized") {
    showAuth("登录已过期，请重新登录");
    throw new Error(data.error || "请先登录");
  }
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

let toastTimer = null;
function toast(msg, isErr = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast" + (isErr ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 2600);
}

const esc = (s) => String(s).replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function fmtSize(n) {
  if (n < 1024) return n + "B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + "K";
  if (n < 1024 * 1024 * 1024) return (n / 1048576).toFixed(1) + "M";
  return (n / 1073741824).toFixed(2) + "G";
}
function fmtTime(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const p = (x) => String(x).padStart(2, "0");
  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/* ============================================================
   1. 终端模拟器（VT100/ANSI 子集）
   ============================================================ */
const PALETTE = (() => {
  const base = ["#1a1a1a","#e05c5c","#4ec27a","#d8b45a","#5b8cff","#b06cd8","#4fc2c2","#cfd8e4"];
  const bright = ["#5c5c5c","#ff8080","#6fe39a","#ffd479","#82aaff","#d7a0ff","#7fe3e3","#ffffff"];
  const out = [...base, ...bright];
  const lv = [0, 95, 135, 175, 215, 255];
  for (let r = 0; r < 6; r++)
    for (let g = 0; g < 6; g++)
      for (let b = 0; b < 6; b++)
        out.push(`rgb(${lv[r]},${lv[g]},${lv[b]})`);
  for (let i = 0; i < 24; i++) {
    const v = 8 + i * 10;
    out.push(`rgb(${v},${v},${v})`);
  }
  return out;
})();

const DEFAULT_FG = "#cfd8e4";
const DEFAULT_BG = "#070a10";

function blankCell() {
  return { c: " ", fg: null, bg: null, b: 0, i: 0, u: 0, r: 0, cont: 0 };
}

/** 东亚宽字符判定：占用两列。未处理会导致中文输出整体错位。 */
function isWideChar(ch) {
  if (!ch) return false;
  const cp = ch.codePointAt(0);
  if (cp < 0x1100) return false;
  return (
    (cp >= 0x1100 && cp <= 0x115F) ||   // 谚文字母
    (cp >= 0x2E80 && cp <= 0x303E) ||   // 中日韩部首、标点
    (cp >= 0x3041 && cp <= 0x33FF) ||   // 平假名/片假名/注音
    (cp >= 0x3400 && cp <= 0x4DBF) ||   // CJK 扩展 A
    (cp >= 0x4E00 && cp <= 0x9FFF) ||   // CJK 基本区
    (cp >= 0xA000 && cp <= 0xA4CF) ||   // 彝文
    (cp >= 0xAC00 && cp <= 0xD7A3) ||   // 谚文音节
    (cp >= 0xF900 && cp <= 0xFAFF) ||   // CJK 兼容
    (cp >= 0xFE30 && cp <= 0xFE6F) ||   // CJK 兼容形式
    (cp >= 0xFF00 && cp <= 0xFF60) ||   // 全角 ASCII
    (cp >= 0xFFE0 && cp <= 0xFFE6) ||
    (cp >= 0x1F300 && cp <= 0x1F64F) || // emoji
    (cp >= 0x1F900 && cp <= 0x1F9FF) ||
    (cp >= 0x20000 && cp <= 0x3FFFD)    // CJK 扩展 B+
  );
}

/** 组合附加符号（宽 0），应贴到前一个字符上而不是占新列。 */
function isCombining(ch) {
  if (!ch) return false;
  const cp = ch.codePointAt(0);
  return (
    (cp >= 0x0300 && cp <= 0x036F) ||
    (cp >= 0x1AB0 && cp <= 0x1AFF) ||
    (cp >= 0x20D0 && cp <= 0x20FF) ||
    (cp >= 0xFE20 && cp <= 0xFE2F)
  );
}

class Terminal {
  constructor(opts) {
    this.cols = opts.cols || 100;
    this.rows = opts.rows || 30;
    /* 回滚缓冲：滚出视口的行以「已渲染好的 HTML」存起来，
       既能保留颜色又不占太多内存（存 cells 对象会到几十 MB）。
       8000 行足够翻看几轮长输出，每条约几百字节，占用可控。 */
    this.maxHistory = 8000;
    this.history = [];
    this.lines = [];
    this.cx = 0;
    this.cy = 0;
    this.fg = null;
    this.bg = null;
    this.bold = 0;
    this.italic = 0;
    this.underline = 0;
    this.reverse = 0;
    this.saved = null;
    this.scrollTop = 0;
    this.scrollBottom = this.rows - 1;
    this.cursorVisible = true;
    this.charW = 8;
    this.charH = 18;
    this.pending = "";
    this.onResize = opts.onResize || (() => {});
    this.onData = opts.onData || (() => {});
    this.onBell = opts.onBell || (() => {});

    this.root = document.createElement("div");
    this.root.className = "term-screen";
    this.root.tabIndex = 0;
    this.inner = document.createElement("div");
    this.inner.className = "term-inner";
    this.inner.style.position = "relative";
    this.root.appendChild(this.inner);
    this.caret = document.createElement("div");
    this.caret.className = "caret";
    this.inner.appendChild(this.caret);

    // 「回到底部」按钮：向上翻历史时浮出，避免一直手动滑
    this.scrollBtn = document.createElement("button");
    this.scrollBtn.className = "term-scroll-btn hidden";
    this.scrollBtn.title = "回到底部";
    this.scrollBtn.textContent = "↓";
    this.scrollBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      this.scrollToBottom();
      this.focusInput();
    });

    this._resetBuffer();
    this._bindInput();
    this._measure();
    this.refreshAll();
  }

  /* ---------------- 尺寸 ----------------
     字符宽度必须在元素**已挂载且有布局**时测量。
     未挂载时 getBoundingClientRect 返回 0，会掉到兜底值 8px，
     而真实等宽字体（13px）通常是 7.15px —— 19% 的误差会让
     光标位置、折行列数全面偏掉，表现为「提示符位置不对、输出错乱」。 */
  _measure() {
    // 复用同一个探测元素，避免反复创建
    let probe = this._probe;
    if (!probe) {
      probe = document.createElement("span");
      probe.style.cssText =
        "position:absolute;top:0;left:0;visibility:hidden;white-space:pre;" +
        "pointer-events:none;font-family:var(--mono);";
      this._probe = probe;
    }
    probe.textContent = "M".repeat(100);
    this.root.appendChild(probe);

    const rect = probe.getBoundingClientRect();
    const cs = getComputedStyle(probe);
    let w = rect.width / 100;

    // 有些环境（headless / 字体未加载）首次测量为 0，用 canvas 兜底
    if (!(w > 0)) {
      try {
        const cv = document.createElement("canvas").getContext("2d");
        cv.font = `${cs.fontSize} ${cs.fontFamily}`;
        w = cv.measureText("M".repeat(100)).width / 100;
      } catch (e) { w = 0; }
    }
    probe.remove();
    if (!(w > 0)) w = 8;
    this.charW = w;

    // 行高以真实渲染的行高为准（CSS line-height 可能带小数）
    const probeLine = document.createElement("div");
    probeLine.className = "row";
    probeLine.textContent = "M";
    this.root.appendChild(probeLine);
    const lh = probeLine.getBoundingClientRect().height;
    probeLine.remove();
    this.charH = lh > 0 ? lh : (parseFloat(cs.lineHeight) || 18);

    // 把测量值回写到 CSS 变量，保证每一行的实际高度与坐标计算完全一致
    this.root.style.setProperty("--char-h", this.charH.toFixed(3) + "px");
    this.root.style.setProperty("--char-w", this.charW.toFixed(4) + "px");
    this.root.style.lineHeight = this.charH.toFixed(3) + "px";

    this.updateCaret();
  }

  /** 依据容器实际尺寸计算行列数；必须在挂载后调用。 */
  fitTo(hostEl) {
    this._measure();
    const host = hostEl || this.root.parentElement;
    if (!host) return;
    // 直接量终端自身的可视区，避免猜测内边距
    const w = this.root.clientWidth || host.clientWidth;
    const h = this.root.clientHeight || host.clientHeight;
    if (!(w > 0) || !(h > 0)) return;
    const cols = Math.max(20, Math.floor(w / this.charW));
    const rows = Math.max(6, Math.floor(h / this.charH));
    if (cols !== this.cols || rows !== this.rows) {
      this.resize(cols, rows);
    }
  }

  resize(cols, rows) {
    const oldLines = this.lines;
    const oldCols = this.cols;
    this.cols = cols;
    this.rows = rows;
    this.scrollTop = 0;
    this.scrollBottom = rows - 1;

    /* 重排：把旧行按新宽度重新折行。
       宽度变窄时一行可能拆成多行，变宽时多行会合并。
       注意不能用 `for (x = 0; x < cols; x += cols)` —— 那只跑一次。 */
    const flat = [];
    for (const line of oldLines) {
      const cells = line.cells;
      const len = Math.max(cols, cells.length);
      for (let x = 0; x < len; x += cols) {
        const chunk = cells.slice(x, x + cols);
        if (chunk.length === 0) break;
        flat.push(chunk);
      }
    }

    // 变宽时把被折开的行合并回去（仅当上一行是满行时）
    const merged = [];
    if (cols > oldCols) {
      for (const chunk of flat) {
        const prev = merged[merged.length - 1];
        const full = prev && prev.length === cols;
        if (full) {
          for (const c of chunk) {
            if (prev.length >= cols) break;
            prev.push(c);
          }
        } else {
          merged.push(chunk.slice());
        }
      }
    } else {
      merged.push(...flat);
    }

    const out = merged.map((cells) => {
      const c = cells.slice(0, cols);
      while (c.length < cols) c.push(blankCell());
      return { cells: c, el: null, dirty: true };
    });
    while (out.length < rows) out.push(this._newLine());

    // 只保留最后 rows 行作为视口，其余推进回滚缓冲
    const extra = out.length - rows;
    if (extra > 0) {
      for (const line of out.slice(0, extra)) {
        const hasText = line.cells.some((c) => c.c && c.c !== " " && !c.cont);
        if (hasText) {
          this.history.push(this._rowHtml(line.cells));
        }
      }
      this.lines = out.slice(extra);
    } else {
      this.lines = out;
    }
    // 历史已按旧宽度渲染，无法重排；只做容量裁剪（CSS 会裁掉超宽部分）
    while (this.history.length > this.maxHistory) this.history.shift();
    this.cy = Math.min(this.cy, rows - 1);
    this.cx = Math.min(this.cx, cols - 1);
    this.refreshAll();
    this.onResize(cols, rows);
  }

  _newLine() {
    const cells = [];
    for (let i = 0; i < this.cols; i++) cells.push(blankCell());
    return { cells, el: null, dirty: true };
  }

  _resetBuffer() {
    this.lines = [];
    this.history = [];
    for (let i = 0; i < this.rows; i++) this.lines.push(this._newLine());
    this.cx = 0; this.cy = 0;
    this.fg = null; this.bg = null;
    this.bold = this.italic = this.underline = this.reverse = 0;
  }

  clearAll() {
    this._resetBuffer();
    this.refreshAll();
  }

  attach(parent) {
    parent.innerHTML = "";
    // 「回到底部」按钮需要绝对定位，父容器必须是定位上下文
    if (getComputedStyle(parent).position === "static") {
      parent.style.position = "relative";
    }
    parent.appendChild(this.root);
    parent.appendChild(this.scrollBtn);
  }

  /* ---------------- 写入 ----------------
     关键：任何控制字符都必须先把已累积的文本写进屏幕，
     否则像 "cd /etc\r\n" 这样的片段会先执行换行、再把文本写到下一行，
     表现为提示符和输入挤在一起 / 位置整体错乱。 */
  write(text) {
    this.pending += text;
    const s = this.pending;
    let i = 0;
    let out = "";

    while (i < s.length) {
      const ch = s[i];

      // ---- 转义序列
      if (ch === "\x1b") {
        this._flushText(out);
        out = "";
        const parsed = this._parseEscape(s, i);
        if (parsed === null) {          // 序列不完整，等后续数据
          this.pending = s.slice(i);
          this.renderDirty();
          return;
        }
        i = parsed.next;
        continue;
      }

      // ---- 控制字符：先结算文本，再处理
      if (ch === "\r" || ch === "\n" || ch === "\b" || ch === "\t" ||
          ch === "\x07" || ch === "\x0e" || ch === "\x0f" || ch === "\x00") {
        this._flushText(out);
        out = "";

        if (ch === "\r") {
          this.cx = 0;
          this._markDirty(this.cy);
        } else if (ch === "\n") {
          this._lineFeed();
        } else if (ch === "\b") {
          if (this.cx > 0) this.cx--;
          this._markDirty(this.cy);
        } else if (ch === "\t") {
          const next = Math.min(this.cols - 1, (Math.floor(this.cx / 8) + 1) * 8);
          while (this.cx < next) this._putChar(" ");
        } else if (ch === "\x07") {
          this.onBell();
        }
        i++;
        continue;
      }

      // ---- 普通字符：先累积，批量写入
      const code = s.codePointAt(i);
      const chStr = String.fromCodePoint(code);
      i += chStr.length;
      out += chStr;
    }

    this._flushText(out);
    this.pending = "";
    this.renderDirty();
  }

  _flushText(txt) {
    if (!txt) return;
    for (const ch of txt) this._putChar(ch);
  }

  _putChar(ch) {
    if (isCombining(ch)) {
      // 附加符号：贴到光标前一个格子
      const line0 = this.lines[this.cy];
      const idx = Math.max(0, this.cx - 1);
      if (line0 && line0.cells[idx]) {
        line0.cells[idx].c += ch;
        line0.dirty = true;
      }
      return;
    }

    const wide = isWideChar(ch);
    // 宽字符只剩 1 列时先换行，避免被拆成两半
    if (wide && this.cx >= this.cols - 1) {
      this.cx = 0;
      this._lineFeed();
    } else if (this.cx >= this.cols) {
      this.cx = 0;
      this._lineFeed();
    }

    const line = this.lines[this.cy];
    if (!line) return;

    // 覆盖掉一个宽字符的右半格时，把左半格也清空，避免残影
    if (line.cells[this.cx] && line.cells[this.cx].cont) {
      const left = line.cells[this.cx - 1];
      if (left) left.c = " ";
      line.cells[this.cx].cont = 0;
    }

    const cell = line.cells[this.cx];
    cell.c = ch;
    cell.fg = this.fg;
    cell.bg = this.bg;
    cell.b = this.bold;
    cell.i = this.italic;
    cell.u = this.underline;
    cell.r = this.reverse;
    cell.cont = 0;

    if (wide) {
      // 右半格标记为占位，渲染时跳过
      const right = line.cells[this.cx + 1];
      if (right) {
        right.c = "";
        right.cont = 1;
        right.fg = this.fg;
        right.bg = this.bg;
        right.b = this.bold;
        right.i = this.italic;
        right.u = this.underline;
        right.r = this.reverse;
      }
      this.cx += 2;
    } else {
      this.cx += 1;
    }
    line.dirty = true;
  }

  _lineFeed() {
    if (this.cy >= this.scrollBottom) {
      this._scrollUp(1);
    } else {
      this.cy = Math.min(this.rows - 1, this.cy + 1);
    }
    this._markDirty(this.cy);
    /* 这里不能调 autoScroll()：它每次都会读 scrollHeight，强制同步布局。
       一次 write() 里可能有上千次换行，逐行重排会让大输出从毫秒级涨到几十秒。
       滚动统一放到 _renderAll() 末尾做一次。 */
  }

  /* 把视口顶部一行挤出到回滚缓冲。
     存的是渲染好的行 HTML（保留颜色），滚动时直接拼接，不必重算样式。 */
  _scrollUp(n = 1) {
    for (let k = 0; k < n; k++) {
      const removed = this.lines.shift();
      if (removed) {
        const html = this._rowHtml(removed.cells);
        const hasText = removed.cells.some((c) => c.c && c.c !== " " && !c.cont);
        if (hasText) {
          this.history.push(html);
          if (this.history.length > this.maxHistory) this.history.shift();
        }
      }
      this.lines.push(this._newLine());
    }
    this.cy = this.rows - 1;
    for (const l of this.lines) l.dirty = true;
  }

  _markDirty(idx) {
    const l = this.lines[idx];
    if (l) l.dirty = true;
  }

  /* ---------------- 转义解析 ---------------- */
  _parseEscape(s, i) {
    if (i + 1 >= s.length) return null;
    const next = s[i + 1];
    if (next === "[") {
      let j = i + 2;
      let params = "";
      while (j < s.length && /[0-9;:?<>=!]/.test(s[j])) { params += s[j]; j++; }
      if (j >= s.length) return null;
      const final = s[j];
      const inter = "";
      if (!/[A-Za-z@`~\[\\\]^_{}|]/.test(final) && final.charCodeAt(0) < 0x40) {
        return null;
      }
      this._csi(params, final, inter);
      return { next: j + 1 };
    }
    if (next === "]") { // OSC ... BEL / ST
      let j = i + 2;
      while (j < s.length) {
        if (s[j] === "\x07") return { next: j + 1 };
        if (s[j] === "\x1b" && s[j + 1] === "\\") return { next: j + 2 };
        j++;
      }
      return null;
    }
    if (next === "(" || next === ")" || next === "#" || next === "%") {
      if (i + 2 >= s.length) return null;
      return { next: i + 3 };
    }
    if (next === "7") { this.saved = { cx: this.cx, cy: this.cy }; return { next: i + 2 }; }
    if (next === "8") {
      if (this.saved) { this.cx = this.saved.cx; this.cy = this.saved.cy; }
      return { next: i + 2 };
    }
    if (next === "M") { // 反向换行
      if (this.cy > 0) this.cy--; else this._scrollDown(1);
      return { next: i + 2 };
    }
    if (next === "D") { this._lineFeed(); return { next: i + 2 }; }
    if (next === "E") { this.cx = 0; this._lineFeed(); return { next: i + 2 }; }
    if (next === "c") { this._resetBuffer(); this.refreshAll(); return { next: i + 2 }; }
    return { next: i + 2 };
  }

  _scrollDown(n = 1) {
    for (let k = 0; k < n; k++) {
      const removed = this.lines.splice(this.scrollBottom, 1)[0];
      if (removed && removed.el) removed.el.remove();
      this.lines.splice(this.scrollTop, 0, this._newLine());
    }
    this.cy = this.scrollTop;
  }

  _csi(params, final) {
    const priv = params.startsWith("?");
    const raw = priv ? params.slice(1) : params;
    const nums = raw === "" ? [] : raw.split(";").map((x) => (x === "" ? 0 : parseInt(x, 10)));
    const p0 = nums.length ? (isNaN(nums[0]) ? 0 : nums[0]) : 0;
    const n = p0 === 0 ? 1 : p0;

    switch (final) {
      case "A": this.cy = Math.max(this.scrollTop, this.cy - n); break;
      case "B": this.cy = Math.min(this.scrollBottom, this.cy + n); break;
      case "C": this.cx = Math.min(this.cols - 1, this.cx + n); break;
      case "D": this.cx = Math.max(0, this.cx - n); break;
      case "E": this.cx = 0; this.cy = Math.min(this.scrollBottom, this.cy + n); break;
      case "F": this.cx = 0; this.cy = Math.max(this.scrollTop, this.cy - n); break;
      case "G": case "`": this.cx = Math.max(0, Math.min(this.cols - 1, n - 1)); break;
      case "d": this.cy = Math.max(0, Math.min(this.rows - 1, n - 1)); break;
      case "H": case "f": {
        const r = (nums[0] || 1) - 1;
        const c = (nums[1] || 1) - 1;
        this.cy = Math.max(0, Math.min(this.rows - 1, r));
        this.cx = Math.max(0, Math.min(this.cols - 1, c));
        break;
      }
      case "J": this._eraseDisplay(p0); break;
      case "K": this._eraseLine(p0); break;
      case "L": this._insertLines(n); break;
      case "M": this._deleteLines(n); break;
      case "P": this._deleteChars(n); break;
      case "@": this._insertChars(n); break;
      case "X": this._eraseChars(n); break;
      case "S": this._scrollUp(n); break;
      case "T": this._scrollDown(n); break;
      case "m": this._sgr(nums); break;
      case "r": {
        this.scrollTop = Math.max(0, (nums[0] || 1) - 1);
        this.scrollBottom = Math.min(this.rows - 1, (nums[1] || this.rows) - 1);
        if (this.scrollBottom <= this.scrollTop) { this.scrollTop = 0; this.scrollBottom = this.rows - 1; }
        this.cx = 0; this.cy = this.scrollTop;
        break;
      }
      case "h": case "l":
        if (priv) {
          if (raw.includes("25")) this.cursorVisible = final === "h";
          if (raw.includes("1049") || raw.includes("47") || raw.includes("1047")) {
            if (final === "h") {
              // 进入备用屏（vim / top / less）：保存主屏，切到一块空白屏
              if (!this.saved || !this.saved.lines) {
                this.saved = { cx: this.cx, cy: this.cy, lines: this.lines };
              }
              this.lines = [];
              for (let i = 0; i < this.rows; i++) this.lines.push(this._newLine());
              this.cx = 0; this.cy = 0;
              this.scrollTop = 0;
              this.scrollBottom = this.rows - 1;
              this.refreshAll();
            } else if (this.saved && this.saved.lines) {
              this.lines = this.saved.lines;
              this.cx = this.saved.cx;
              this.cy = this.saved.cy;
              this.saved.lines = null;
              this.refreshAll();
            }
          }
        }
        break;
      case "n":
        // DSR：程序（如 vim / 密码提示）会问「光标在哪」，不回答会卡住或错位
        if (p0 === 6) this.onData(`\x1b[${this.cy + 1};${this.cx + 1}R`);
        else if (p0 === 5) this.onData("\x1b[0n");
        break;
      case "c":
        if (p0 === 0) this.onData("\x1b[?1;2c");   // DA：回答自己是 VT100 带高级视频
        break;
      case "t": break;
      default: break;
    }
    this._markDirty(this.cy);
    this.updateCaret();
  }

  _eraseDisplay(mode) {
    const clearCell = (c) => {
      c.c = " "; c.cont = 0; c.fg = this.fg; c.bg = this.bg;
      c.b = this.bold; c.i = this.italic; c.u = this.underline; c.r = this.reverse;
    };
    if (mode === 3) {
      // ESC[3J：清屏 + 一并清掉回滚缓冲（`clear` 命令常见行为）
      this.history = [];
      this.lines.forEach((l) => { l.cells.forEach(clearCell); l.dirty = true; });
      return;
    }
    if (mode === 2 || mode === 0) {
      for (let y = 0; y < this.lines.length; y++) {
        const line = this.lines[y];
        if (mode === 2 || y > this.cy) {
          line.cells.forEach(clearCell);
          line.dirty = true;
        }
      }
    }
    if (mode === 0) {
      const line = this.lines[this.cy];
      for (let x = this.cx; x < this.cols; x++) clearCell(line.cells[x]);
      line.dirty = true;
    }
    if (mode === 1) {
      const line = this.lines[this.cy];
      for (let x = 0; x <= this.cx && x < this.cols; x++) clearCell(line.cells[x]);
      line.dirty = true;
      for (let y = 0; y < this.cy; y++) {
        this.lines[y].cells.forEach(clearCell);
        this.lines[y].dirty = true;
      }
    }
  }

  _eraseLine(mode) {
    const line = this.lines[this.cy];
    if (!line) return;
    const clear = (c) => {
      c.c = " "; c.cont = 0; c.fg = this.fg; c.bg = this.bg;
      c.b = this.bold; c.i = this.italic; c.u = this.underline; c.r = this.reverse;
    };
    if (mode === 0) for (let x = this.cx; x < this.cols; x++) clear(line.cells[x]);
    else if (mode === 1) for (let x = 0; x <= this.cx && x < this.cols; x++) clear(line.cells[x]);
    else line.cells.forEach(clear);
    line.dirty = true;
  }

  _insertLines(n) {
    for (let k = 0; k < n; k++) {
      const removed = this.lines.splice(this.scrollBottom, 1)[0];
      if (removed && removed.el) removed.el.remove();
      this.lines.splice(this.cy, 0, this._newLine());
    }
    this.refreshAll();
  }

  _deleteLines(n) {
    for (let k = 0; k < n; k++) {
      const removed = this.lines.splice(this.cy, 1)[0];
      if (removed && removed.el) removed.el.remove();
      this.lines.splice(this.scrollBottom, 0, this._newLine());
    }
    this.refreshAll();
  }

  _deleteChars(n) {
    const line = this.lines[this.cy];
    if (!line) return;
    line.cells.splice(this.cx, n);
    while (line.cells.length < this.cols) line.cells.push(blankCell());
    line.dirty = true;
  }

  _insertChars(n) {
    const line = this.lines[this.cy];
    if (!line) return;
    for (let k = 0; k < n; k++) line.cells.splice(this.cx, 0, blankCell());
    line.cells.length = this.cols;
    line.dirty = true;
  }

  _eraseChars(n) {
    const line = this.lines[this.cy];
    if (!line) return;
    const clear = (c) => { c.c = " "; c.cont = 0; };
    for (let k = 0; k < n && this.cx + k < this.cols; k++) clear(line.cells[this.cx + k]);
    line.dirty = true;
  }

  _sgr(nums) {
    if (!nums.length) nums = [0];
    for (let i = 0; i < nums.length; i++) {
      const v = nums[i];
      if (v === 0) { this.fg = null; this.bg = null; this.bold = this.italic = this.underline = this.reverse = 0; }
      else if (v === 1) this.bold = 1;
      else if (v === 2) this.bold = 0;
      else if (v === 3) this.italic = 1;
      else if (v === 4) this.underline = 1;
      else if (v === 7) this.reverse = 1;
      else if (v === 22) this.bold = 0;
      else if (v === 23) this.italic = 0;
      else if (v === 24) this.underline = 0;
      else if (v === 27) this.reverse = 0;
      else if (v >= 30 && v <= 37) this.fg = PALETTE[v - 30];
      else if (v === 39) this.fg = null;
      else if (v >= 40 && v <= 47) this.bg = PALETTE[v - 40];
      else if (v === 49) this.bg = null;
      else if (v >= 90 && v <= 97) this.fg = PALETTE[v - 90 + 8];
      else if (v >= 100 && v <= 107) this.bg = PALETTE[v - 100 + 8];
      else if (v === 38 || v === 48) {
        const target = v === 38 ? "fg" : "bg";
        if (nums[i + 1] === 5) { this[target] = PALETTE[nums[i + 2]] || this[target]; i += 2; }
        else if (nums[i + 1] === 2) {
          const r = nums[i + 2], g = nums[i + 3], b = nums[i + 4];
          this[target] = `rgb(${r},${g},${b})`;
          i += 4;
        }
      }
    }
  }

  /* ---------------- 渲染 ---------------- */
  _cellsToHtml(cells) {
    let html = "";
    let run = "";
    let curKey = null;
    const flush = () => {
      if (!run) return;
      if (curKey) html += `<span style="${curKey}">${esc(run)}</span>`;
      else html += esc(run);
      run = "";
    };
    for (let x = 0; x < cells.length; x++) {
      const c = cells[x];
      let fg = c.fg, bg = c.bg;
      if (c.r) { const t = fg; fg = bg || DEFAULT_BG; bg = t || DEFAULT_FG; }
      const key = ((fg || "") + "|" + (bg || "") + "|" + (c.b ? "b" : "") +
        (c.i ? "i" : "") + (c.u ? "u" : ""));
      if (key !== curKey) { flush(); curKey = key; }
      run += c.c;
    }
    flush();
    // 组装样式
    return html.replace(/<span style="\|{0,2}\|?\|?">([^<]*)<\/span>/g, "$1");
  }

  _styleOf(c) {
    let fg = c.fg, bg = c.bg;
    if (c.r) { const t = fg; fg = bg || DEFAULT_BG; bg = t || DEFAULT_FG; }
    let s = "";
    if (fg) s += `color:${fg};`;
    if (bg) s += `background:${bg};`;
    if (c.b) s += "font-weight:600;";
    if (c.i) s += "font-style:italic;";
    if (c.u) s += "text-decoration:underline;";
    return s;
  }

  _rowHtml(cells) {
    let html = "";
    let buf = "";
    let style = null;
    const flush = () => {
      if (!buf) return;
      html += style ? `<span style="${style}">${esc(buf)}</span>` : esc(buf);
      buf = "";
    };
    for (const c of cells) {
      if (c.cont) continue;            // 宽字符右半格：不输出，宽度由左半格撑开
      const st = this._styleOf(c);
      if (st !== style) { flush(); style = st; }
      buf += c.c;
    }
    flush();
    return html || " ";
  }

  /* 终端只有几十行，直接整屏重建：逻辑简单、不会出现行元素复用错位。
     用 _dirty 合并同一帧内的多次写入。 */
  renderDirty() {
    if (!this.lines.some((l) => l.dirty)) { this.updateCaret(); return; }
    this._renderAll();
  }

  /* 只重建变化的行：输出量大时（cat 大文件 / 循环 echo）不能整屏重排，
     否则复杂度退化成 O(n²)，几千行就会卡住主线程。 */
  _renderAll(full = false) {
    const rowsEl = this._rowsEl();

    if (full || rowsEl.children.length !== this.lines.length) {
      const html = [];
      for (const line of this.lines) {
        html.push('<div class="row">' + this._rowHtml(line.cells) + "</div>");
        line.dirty = false;
      }
      rowsEl.innerHTML = html.join("");
    } else {
      const kids = rowsEl.children;
      for (let i = 0; i < this.lines.length; i++) {
        const line = this.lines[i];
        if (!line.dirty) continue;
        kids[i].innerHTML = this._rowHtml(line.cells);
        line.dirty = false;
      }
    }

    this._renderHistory();
    this.updateCaret();
    this.autoScroll();
  }

  /* 回滚缓冲增量维护：
     * 追加：只 append 新增行
     * 裁剪/清空：从头部按差额移除，不整块重建（否则每写一行就要重建几千行） */
  _renderHistory() {
    const el = this._historyEl();
    let rendered = el.children.length;

    if (this.history.length < rendered) {
      let drop = rendered - this.history.length;
      while (drop-- > 0 && el.firstChild) el.removeChild(el.firstChild);
      rendered = el.children.length;
    }
    if (this.history.length === rendered) return;

    const frag = document.createDocumentFragment();
    for (let i = rendered; i < this.history.length; i++) {
      const d = document.createElement("div");
      d.className = "row";
      d.innerHTML = this.history[i];
      frag.appendChild(d);
    }
    el.appendChild(frag);
  }

  _historyEl() {
    if (!this._historyElRef) {
      this._historyElRef = document.createElement("div");
      this._historyElRef.className = "term-history";
      this._body().insertBefore(this._historyElRef, this._rowsEl());
    }
    return this._historyElRef;
  }

  _rowsEl() {
    if (!this._rowsElRef) {
      this._rowsElRef = document.createElement("div");
      this._rowsElRef.className = "term-rows";
      this._body().insertBefore(this._rowsElRef, this.caret);
    }
    return this._rowsElRef;
  }

  _body() {
    if (!this._bodyEl) {
      this._bodyEl = document.createElement("div");
      this._bodyEl.className = "term-body";
      this.inner.appendChild(this._bodyEl);
      // 光标挂在 body 内并用 transform 定位：与文本同一坐标系，
      // 跟着滚动、不受 inner 尺寸变化影响。
      this._bodyEl.appendChild(this.caret);
    }
    return this._bodyEl;
  }

  refreshAll() {
    for (const line of this.lines) line.dirty = true;
    this._renderAll(true);   // 整块重建：行数/宽度变了，索引对不上
    this.autoScroll(true);
  }

  updateCaret() {
    if (!this.caret) return;
    this.caret.style.display = this.cursorVisible ? "block" : "none";
    // 光标坐标要加上回滚缓冲的行数，否则滚回历史时会盖在当前行上
    const y = (this.history.length + this.cy) * this.charH;
    this.caret.style.transform =
      `translate(${(this.cx * this.charW).toFixed(2)}px, ${y.toFixed(2)}px)`;
    this.caret.style.width = this.charW + "px";
    this.caret.style.height = this.charH + "px";
    // 输入法候选窗跟随光标，否则会飘到屏幕角落
    if (this.ime && document.activeElement === this.ime) {
      this.ime.style.transform = this.caret.style.transform;
    }
  }

  /** 是否已经滚到底部（用户向上翻历史时为 false，此时不该自动跟随）。 */
  isAtBottom() {
    const el = this.root;
    return el.scrollHeight - el.scrollTop - el.clientHeight < this.charH * 2;
  }

  autoScroll(force = false) {
    const el = this.root;
    if (force) {
      el.scrollTop = el.scrollHeight;
      this._setScrollBtn(false);
      return;
    }
    if (this.isAtBottom()) {
      el.scrollTop = el.scrollHeight;
      this._setScrollBtn(false);
    } else {
      this._setScrollBtn(true);
    }
  }

  scrollToBottom() {
    this.root.scrollTop = this.root.scrollHeight;
    this._setScrollBtn(false);
  }

  _setScrollBtn(show) {
    if (!this.scrollBtn) return;
    this.scrollBtn.classList.toggle("hidden", !show);
  }

  /* ---------------- 输入 ----------------
     用一个隐藏 textarea 承接字符输入：
     * 中文输入法（IME）只有可编辑元素才会触发 composition 事件
     * 直接对 div 监听 keydown 拿不到输入法上屏的汉字，只能拿到拼音按键 */
  _bindInput() {
    if (!this.ime) {
      const ime = document.createElement("textarea");
      ime.className = "term-ime";
      ime.setAttribute("autocomplete", "off");
      ime.setAttribute("autocorrect", "off");
      ime.setAttribute("autocapitalize", "off");
      ime.spellcheck = false;
      this.root.appendChild(ime);
      this.ime = ime;
      this.composing = false;

      ime.addEventListener("compositionstart", () => { this.composing = true; });
      ime.addEventListener("compositionend", (e) => {
        this.composing = false;
        if (e.data) this.onData(e.data);
        ime.value = "";
      });
      ime.addEventListener("input", () => {
        if (this.composing) return;          // 等 compositionend 再发，避免拼音碎片
        const v = ime.value;
        if (v) {
          if (this.stickyCtrl && v.length === 1) {
            // 移动端按键条的「Ctrl」粘滞键：下一个字符转控制码
            this.stickyCtrl = false;
            if (this.onCtrlConsumed) this.onCtrlConsumed();
            const code = v.toUpperCase().charCodeAt(0);
            if (code >= 64 && code <= 95) this.onData(String.fromCharCode(code - 64));
            else this.onData(v);
          } else {
            this.onData(v);
          }
        }
        ime.value = "";
      });
      ime.addEventListener("keydown", (e) => this._onKey(e, true));
      ime.addEventListener("paste", (e) => {
        e.preventDefault();
        const text = (e.clipboardData || window.clipboardData).getData("text");
        if (text) this.onData(text.replace(/\r?\n/g, "\r"));
      });
      ime.addEventListener("blur", () => { /* 保持焦点由外层控制 */ });
    }
    this.root.addEventListener("mouseup", () => this.focusInput());
    this.root.addEventListener("touchend", () => this.focusInput());

    // 用户手动滚动时同步「回到底部」按钮；滚回底部后按钮自动隐藏
    this.root.addEventListener("scroll", () => {
      this._setScrollBtn(!this.isAtBottom());
    }, { passive: true });
  }

  /** 把焦点拉回终端输入层。
      Web 终端必须常驻焦点，否则 Tab / 方向键会被浏览器当成界面导航吃掉。 */
  focusInput() {
    if (!this.ime) return;
    if (document.activeElement !== this.ime) {
      this.ime.focus({ preventScroll: true });
    }
    // 让输入法候选窗跟着光标走
    this.ime.style.transform =
      `translate(${(this.cx * this.charW).toFixed(2)}px, ${(this.cy * this.charH).toFixed(2)}px)`;
  }

  /**
   * @param {KeyboardEvent} e
   * @param {boolean} fromIme 来自 textarea 自身的 keydown（此时可打印字符由 input 事件负责）
   */
  _onKey(e, fromIme = true) {
    const k = e.key;
    const ctrl = e.ctrlKey || e.metaKey;
    const shift = e.shiftKey;
    if (this.composing) return;

    // 复制 / 粘贴交给浏览器
    if (ctrl && shift && (k === "C" || k === "c")) return;
    if (ctrl && (k === "v" || k === "V")) return;

    let payload = null;

    // Ctrl+字母 -> 控制字符（Ctrl+C = 0x03）
    if (ctrl && !shift && k.length === 1) {
      const code = k.toUpperCase().charCodeAt(0);
      if (code >= 64 && code <= 95) payload = String.fromCharCode(code - 64);
    }
    if (payload === null) {
      const map = {
        Enter: "\r", Backspace: "\x7f", Tab: "\t", Escape: "\x1b",
        ArrowUp: "\x1b[A", ArrowDown: "\x1b[B", ArrowRight: "\x1b[C", ArrowLeft: "\x1b[D",
        Home: "\x1b[H", End: "\x1b[F", Insert: "\x1b[2~", Delete: "\x1b[3~",
        PageUp: "\x1b[5~", PageDown: "\x1b[6~", F1: "\x1bOP", F2: "\x1bOQ",
        F3: "\x1bOR", F4: "\x1bOS", F5: "\x1b[15~", F6: "\x1b[17~",
        F7: "\x1b[18~", F8: "\x1b[19~", F9: "\x1b[20~", F10: "\x1b[21~",
        F11: "\x1b[23~", F12: "\x1b[24~",
      };
      if (map[k]) payload = map[k];
      else if (e.altKey && k.length === 1) payload = "\x1b" + k;
      else if (!fromIme && !ctrl && !e.altKey && k.length === 1) payload = k;
      // fromIme 时普通字符交给 input 事件（含输入法上屏）
    }
    // Shift+Tab：反向补全
    if (k === "Tab" && shift) payload = "\x1b[Z";
    if (payload !== null) {
      e.preventDefault();
      this.onData(payload);
      this.focusInput();
    }
  }
}

/* ============================================================
   2. 应用状态
   ============================================================ */
/* 移动端判定：窄屏，或触屏设备（手机横屏 / 平板）。
   条件必须与 app.css 里的媒体查询保持一致。 */
const MOBILE_MQ = "(max-width: 900px), ((pointer: coarse) and (max-width: 1100px))";
function isMobileLayout() {
  return window.matchMedia(MOBILE_MQ).matches;
}

const state = {
  user: null,
  guestEnabled: true,
  hosts: [],
  presets: { groups: [], total: 0 },
  settings: {},
  engine: {},
  sessions: [],
  activeHostId: null,
  activeTabId: null,
  tabs: new Map(),     // tabId -> {hostId, name, term, ws, wrap, state}
  files: { hostId: null, path: ".", items: [], parent: "." },
  activePreset: null,
  presetValues: {},
  authMode: "login",   // login | register
  monitor: { timer: null, data: null, busy: false },
};

/* ============================================================
   3. 启动与账号
   ============================================================ */
window.__errors = [];
window.addEventListener("error", (e) => {
  window.__errors.push(String(e.message || e.error || "error"));
});
window.addEventListener("unhandledrejection", (e) => {
  window.__errors.push("unhandledrejection: " + String(e.reason));
});

async function boot() {
  try {
    const me = await api("/api/me");
    if (me.user && me.user.logged_in) {
      state.user = me.user;
      state.guestEnabled = !!(me.engine && me.engine.guest_enabled);
      await loadState();
      return;
    }
    state.guestEnabled = !!(me.engine && me.engine.guest_enabled);
    state.settings = me.settings || {};
    // 没登录但允许游客：自动进一个匿名身份，不走登录页，零门槛直接用
    if (state.guestEnabled) {
      try {
        await api("/api/guest", { method: "POST", body: "{}" });
        await loadState();
        return;
      } catch (e) {
        // 游客被关闭或创建失败，退回登录页
        showAuth(e.message);
        return;
      }
    }
    showAuth();
  } catch (e) {
    if (!/登录/.test(e.message)) toast(e.message, true);
    showAuth(e.message);
  }
}

/** 手动进入游客模式（登录页上的「不登录，先直接用」）。 */
async function enterGuest() {
  const btn = $("#btnGuest");
  if (btn) { btn.disabled = true; btn.textContent = "正在进入…"; }
  try {
    await api("/api/guest", { method: "POST", body: "{}" });
    await loadState();
  } catch (e) {
    setAuthMsg(e.message, "err");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "不登录，先直接用"; }
  }
}

/** 登录后的完整状态加载。 */
async function loadState() {
  const s = await api("/api/state");
  state.user = s.user || state.user;
  state.hosts = s.hosts;
  state.presets = s.presets;
  state.settings = s.settings || {};
  state.engine = s.engine || {};
  state.sessions = s.sessions || [];
  $("#engineHint").textContent =
    `${state.engine.paramiko ? "paramiko " + (state.engine.paramiko_version || "") : "缺少 paramiko"
    } · ${state.engine.crypto || ""}`;
  renderUser();
  renderHosts();
  renderGroups();
  renderPresets();
  renderSessions();
  applySettings();
  updateGuestBar();
  applyAuthPolicy();
  if (state.hosts.length) selectHost(state.hosts[0].id, true);
  applyDeepLink();
  $("#auth").classList.add("hidden");
}

/** 游客态显示顶部提示条，并把需要登录的功能置灰/拦截。 */
function updateGuestBar() {
  const isGuest = !!(state.user && state.user.role === "guest");
  const bar = $("#guestBar");
  if (bar) bar.classList.toggle("hidden", !isGuest || bar.dataset.dismissed === "1");

  // 新增自定义指令按钮：游客点了引导去登录
  const btnNew = $("#btnNewPreset");
  if (btnNew) {
    btnNew.classList.toggle("locked", isGuest);
    btnNew.title = isGuest ? "登录后可保存自定义指令" : "新增自定义指令";
  }
  // 监控页签：游客看到说明而不是数据
  const monTab = $$(".panel-tabs button").find((b) => b.dataset.panel === "monitor");
  if (monTab) monTab.classList.toggle("locked", isGuest);
  if (isGuest && $("#panelMonitor") && !$("#panelMonitor").classList.contains("hidden")) {
    renderMonitorLocked();
  }
}

/** 监控页在游客态显示的引导。 */
function renderMonitorLocked() {
  const body = $("#monBody");
  if (!body) return;
  stopMonitor();
  body.innerHTML = `
    <div class="lock-box">
      <div class="lock-icon">🔒</div>
      <b>系统监控需要登录</b>
      <p>CPU、内存、网络、磁盘等实时数据属于高级功能，
         注册账号后即可查看，同时解锁「保存主机」和「自定义指令同步」。</p>
      <button id="monGoLogin" class="primary">注册 / 登录</button>
    </div>`;
  const btn = $("#monGoLogin");
  if (btn) btn.addEventListener("click", () => showAuth("注册或登录后即可查看系统监控"));
}

/* ---------------- 登录 / 注册 ---------------- */
function showAuth(msg = "") {
  const box = $("#auth");
  if (!box) return;
  box.classList.remove("hidden");
  setAuthMsg(msg, msg ? "err" : "");
  // 会话失效时清掉本地视图，避免旧数据残留
  state.user = null;
  state.hosts = [];
  state.tabs.forEach((t) => {
    try { if (t.ws) t.ws.close(); } catch (e) { /* ignore */ }
  });
  state.tabs.clear();
  state.activeTabId = null;
  stopMonitor();
  renderTabs();
  renderHosts();
  renderSessions();
  renderUser();
  // 游客提示条只在主界面出现，回登录页时收起（并清掉「已关闭」记忆）
  const bar = $("#guestBar");
  if (bar) {
    bar.classList.add("hidden");
    bar.dataset.dismissed = "";
  }
  // 游客模式关闭时不显示「不登录」按钮
  const gb = $("#btnGuest");
  if (gb) gb.classList.toggle("hidden", !state.guestEnabled);
  applyAuthPolicy();
  setTimeout(() => { const el = $("#authUser"); if (el) el.focus(); }, 60);
}

function setAuthMsg(msg, cls = "") {
  const el = $("#authMsg");
  if (!el) return;
  el.textContent = msg || "";
  el.className = "form-msg" + (cls ? " " + cls : "");
}

function setAuthMode(mode) {
  state.authMode = mode;
  $$(".auth-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === mode));
  $("#authPass2Wrap").classList.toggle("hidden", mode !== "register");
  $("#authSubmit").textContent = mode === "register" ? "注册并登录" : "登录";
  $("#authPass").setAttribute("autocomplete", mode === "register" ? "new-password" : "current-password");
  $("#authHint").innerHTML = mode === "register"
    ? "用户名 3-24 位字母数字；密码至少 6 位"
    : '初始账号 <b>admin / admin888</b>，登录后请在「账号」里改密码';
  setAuthMsg("");
}

async function submitAuth(e) {
  if (e) e.preventDefault();
  const username = ($("#authUser").value || "").trim();
  const password = $("#authPass").value || "";
  const isReg = state.authMode === "register";
  if (!username) { setAuthMsg("请输入用户名", "err"); return; }
  if (!password) { setAuthMsg("请输入密码", "err"); return; }
  if (isReg) {
    const p2 = $("#authPass2").value || "";
    if (password !== p2) { setAuthMsg("两次输入的密码不一致", "err"); return; }
    if (password.length < 6) { setAuthMsg("密码至少 6 位", "err"); return; }
  }
  const btn = $("#authSubmit");
  btn.disabled = true;
  btn.textContent = isReg ? "注册中…" : "登录中…";
  try {
    const r = await api(isReg ? "/api/register" : "/api/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    state.user = r.user;
    $("#authPass").value = "";
    if ($("#authPass2")) $("#authPass2").value = "";
    await loadState();
    toast(isReg ? `注册成功，欢迎 ${r.user.username}` : `欢迎回来，${r.user.username}`);
  } catch (err) {
    setAuthMsg(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = state.authMode === "register" ? "注册并登录" : "登录";
  }
}

async function doLogout() {
  try { await api("/api/logout", { method: "POST", body: "{}" }); } catch (e) { /* ignore */ }
  $("#modalUser").classList.add("hidden");
  showAuth("已退出登录");
}

function renderUser() {
  const u = state.user;
  const name = $("#userName");
  const role = $("#userRole");
  const avatar = $("#userAvatar");
  if (!name) return;
  if (!u) {
    name.textContent = "未登录";
    role.textContent = "—";
    avatar.textContent = "?";
    return;
  }
  if (u.role === "guest") {
    name.textContent = "游客";
    role.textContent = "未登录 · 数据仅存本浏览器";
    avatar.textContent = "◔";
    return;
  }
  name.textContent = u.username;
  role.textContent = u.role === "admin" ? "管理员" : "普通账号";
  avatar.textContent = (u.username || "?").slice(0, 1);
}

function openUserMenu() {
  const u = state.user;
  if (!u) return;
  const isGuest = u.role === "guest";
  $("#muName").textContent = isGuest ? "游客（未登录）" : u.username;
  $("#muRole").textContent = isGuest ? "访客"
    : (u.role === "admin" ? "管理员" : "普通账号");
  $("#muHosts").textContent = state.hosts.length;
  $("#muPresets").textContent = (state.presets.custom_total ?? 0);

  // 游客没有密码可改，引导去注册；正式账号照常显示改密表单
  $("#muGuestBlock").classList.toggle("hidden", !isGuest);
  $("#muPwBlock").classList.toggle("hidden", isGuest);
  $("#btnChangePw").classList.toggle("hidden", isGuest);
  $("#btnAdmin").classList.toggle("hidden", !isAdmin());
  $("#btnLogout").textContent = isGuest ? "退出游客模式" : "退出登录";

  $("#pwOld").value = "";
  $("#pwNew").value = "";
  $("#pwNew2").value = "";
  $("#pwMsg").textContent = "";
  $("#pwMsg").className = "form-msg";
  $("#modalUser").classList.remove("hidden");
}

async function changePassword() {
  const oldPw = $("#pwOld").value || "";
  const newPw = $("#pwNew").value || "";
  const newPw2 = $("#pwNew2").value || "";
  const msg = $("#pwMsg");
  const say = (t, cls) => { msg.textContent = t; msg.className = "form-msg " + cls; };
  if (!oldPw) return say("请输入当前密码", "err");
  if (newPw.length < 6) return say("新密码至少 6 位", "err");
  if (newPw !== newPw2) return say("两次输入的新密码不一致", "err");
  try {
    const r = await api("/api/password", {
      method: "POST",
      body: JSON.stringify({ old: oldPw, new: newPw }),
    });
    say(r.message || "已修改", "ok");
    $("#pwOld").value = ""; $("#pwNew").value = ""; $("#pwNew2").value = "";
  } catch (e) {
    say(e.message, "err");
  }
}

/* 深链接：?host=1&preset=docker:ps&panel=files&path=/var/log
   支持把常用「主机 + 指令」组合存成书签，或在工单里直接贴链接。 */
function applyDeepLink() {
  const q = new URLSearchParams(location.search);
  const hostId = q.get("host") || "";
  if (hostId && state.hosts.some((h) => String(h.id) === String(hostId))) {
    selectHost(hostId, true);
    if (q.get("term") === "1") openTerminal(hostId);
  }
  const presetId = q.get("preset");
  if (presetId) {
    // 允许用 ?v_name=value 预填参数
    pickPreset(presetId);
    if (state.activePreset) {
      for (const p of state.activePreset.params || []) {
        const v = q.get("v_" + p.name);
        if (v !== null) state.presetValues[p.name] = v;
      }
      renderDetail();
    }
  }
  const panel = q.get("panel");
  if (panel === "files") {
    $$(".panel-tabs button").forEach((x) => x.classList.toggle("active", x.dataset.panel === "files"));
    $("#panelRun").classList.add("hidden");
    $("#panelFiles").classList.remove("hidden");
    if (q.get("path")) state.files.path = q.get("path");
    refreshFiles();
    // 移动端：链接直接指向文件面板时把抽屉打开
    if (isMobileLayout()) {
      const p = $("#app .panel");
      if (p) { p.classList.add("open"); $("#drawerMask").classList.remove("hidden"); }
    }
  }
}

/* ============================================================
   4. 主机
   ============================================================ */
function renderHosts() {
  const ul = $("#hostList");
  ul.innerHTML = "";
  $("#hostCount").textContent = state.hosts.length;
  if (!state.hosts.length) {
    const tip = state.user && state.user.role === "guest"
      ? "还没有主机，点右上角 ＋ 添加（游客的主机只存本次会话）"
      : "还没有主机，点右上角 ＋ 添加";
    ul.innerHTML = `<li class="muted" style="padding:8px">${esc(tip)}</li>`;
    return;
  }
  const groups = {};
  for (const h of state.hosts) (groups[h.group] = groups[h.group] || []).push(h);
  for (const [g, list] of Object.entries(groups)) {
    const head = document.createElement("li");
    head.style.cssText = "cursor:default;font-size:10px;color:var(--fg-dim);padding:6px 8px 2px;letter-spacing:1px";
    head.textContent = g.toUpperCase();
    ul.appendChild(head);
    for (const h of list) {
      const li = document.createElement("li");
      li.dataset.id = h.id;
      if (String(h.id) === String(state.activeHostId)) li.classList.add("active");
      const badge = h.ephemeral ? `<span class="tmp-badge">临时</span>` : "";
      li.innerHTML = `
        <span class="dot" style="background:${h.color || "#5f7391"}"></span>
        <span class="meta"><b>${esc(h.name)}${badge}</b>
          <small>${esc(h.username)}@${esc(h.host)}:${h.port}</small></span>
        <span class="acts">
          <button data-act="test" title="测试连接">⚡</button>
          <button data-act="edit" title="编辑">✎</button>
          <button data-act="del" title="删除">🗑</button>
        </span>`;
      li.addEventListener("click", (e) => {
        const act = e.target.dataset && e.target.dataset.act;
        if (act === "test") { e.stopPropagation(); testHost(h.id); return; }
        if (act === "edit") { e.stopPropagation(); openHostModal(h); return; }
        if (act === "del") { e.stopPropagation(); deleteHost(h); return; }
        selectHost(h.id);
        openTerminal(h.id);
      });
      ul.appendChild(li);
    }
  }
}

function selectHost(id, silent = false) {
  const changed = String(state.activeHostId) !== String(id);
  state.activeHostId = id;
  $$("#hostList li").forEach((li) =>
    li.classList.toggle("active", li.dataset.id != null && li.dataset.id === String(id)));
  const h = state.hosts.find((x) => String(x.id) === String(id));
  if (h) {
    $("#connTarget").textContent = `${h.username}@${h.host}:${h.port}`;
    if (String(state.files.hostId) !== String(id)) {
      state.files = { hostId: id, path: ".", items: [], parent: "." };
      refreshFiles();
    }
  }
  // 切换主机时，如果正停在监控页就重新采集，否则会显示上一台的数据
  if (changed && $("#panelMonitor") && !$("#panelMonitor").classList.contains("hidden")) {
    if (state.user && state.user.role === "guest") renderMonitorLocked();
    else startMonitor();
  }
  if (!silent) renderDetail();
}

const hostModal = {
  open: false,
  editing: null,
};

function openHostModal(host = null) {
  hostModal.editing = host;
  $("#hostModalTitle").textContent = host ? "编辑主机" : "新增主机";
  $("#hName").value = host ? host.name : "";
  $("#hGroup").value = host ? host.group : "default";
  $("#hHost").value = host ? host.host : "";
  $("#hPort").value = host ? host.port : 22;
  $("#hUser").value = host ? host.username : "";
  $("#hAuth").value = host ? host.auth : "password";
  $("#hKeyPath").value = host ? host.key_path : "~/.ssh/id_ed25519";
  $("#hSecret").value = "";
  $("#hPass").value = "";
  $("#hSecret").placeholder = host && host.has_secret
    ? "已保存凭据，留空表示不修改" : "密码或私钥内容";
  syncAuthFields();
  $("#modalHost").classList.remove("hidden");
  setTimeout(() => $("#hHost").focus(), 50);
}

function syncAuthFields() {
  const isKey = $("#hAuth").value === "key";
  $("#lblKeyPath").style.display = isKey ? "" : "none";
  $("#lblPass").style.display = isKey ? "" : "none";
}

async function saveHost() {
  const payload = {
    name: $("#hName").value.trim(),
    group: $("#hGroup").value.trim() || "default",
    host: $("#hHost").value.trim(),
    port: Number($("#hPort").value || 22),
    username: $("#hUser").value.trim(),
    auth: $("#hAuth").value,
    key_path: $("#hKeyPath").value.trim(),
    note: $("#hNote").value.trim(),
  };
  if (hostModal.editing) payload.id = hostModal.editing.id;
  const secret = $("#hSecret").value;
  const pass = $("#hPass").value;
  if (secret) payload.secret = secret;
  if (pass) payload.passphrase = pass;
  if (!payload.host || !payload.username) { toast("地址和用户名必填", true); return; }
  try {
    const r = await api("/api/hosts", { method: "POST", body: JSON.stringify(payload) });
    $("#modalHost").classList.add("hidden");
    toast("已保存");
    await reloadState();
    selectHost(r.host.id);
  } catch (e) { toast(e.message, true); }
}

async function deleteHost(host) {
  if (!confirm(`删除主机「${host.name}」？`)) return;
  try {
    await api(`/api/hosts/${host.id}`, { method: "DELETE" });
    toast("已删除");
    await reloadState();
  } catch (e) { toast(e.message, true); }
}

async function testHost(id) {
  toast("正在测试连接…");
  try {
    const r = await api(`/api/hosts/${id}/test`, { method: "POST", body: "{}" });
    toast(`连接成功 ${r.banner || ""} ${r.elapsed}s`);
  } catch (e) { toast(e.message, true); }
}

async function reloadState() {
  const s = await api("/api/state");
  state.hosts = s.hosts;
  state.sessions = s.sessions || [];
  renderHosts();
  renderSessions();
}

/* ============================================================
   5. 会话 / 终端
   ============================================================ */
function renderTabs() {
  const box = $("#tabs");
  box.innerHTML = "";
  for (const [id, tab] of state.tabs) {
    const el = document.createElement("div");
    el.className = "tab" + (id === state.activeTabId ? " active" : "");
    el.innerHTML = `<span>${esc(tab.name)}</span><span class="x">×</span>`;
    el.addEventListener("click", (e) => {
      if (e.target.classList.contains("x")) { closeTab(id); return; }
      activateTab(id);
    });
    box.appendChild(el);
  }
}

function activateTab(id) {
  state.activeTabId = id;
  for (const [tid, tab] of state.tabs) {
    tab.wrap.style.display = tid === id ? "block" : "none";
  }
  renderTabs();
  const tab = state.tabs.get(id);
  if (tab) {
    // 移动端不自动聚焦，避免一打开就弹出软键盘盖住终端
    if (!isMobileLayout()) {
      tab.term.focusInput();
    }
    $("#connState").className = "state " + tab.status;
    $("#connState").textContent = tab.statusText;
    $("#connTarget").textContent = tab.target;
    $("#termSize").textContent = `${tab.term.cols}×${tab.term.rows}`;
    selectHost(tab.hostId, true);
    syncMobileBar();
  }
}

/** 把当前会话信息同步到移动端顶栏。 */
function syncMobileBar() {
  const name = $("#moName");
  const target = $("#moTarget");
  if (!name || !target) return;
  const tab = activeTab();
  if (!tab) {
    name.textContent = "SSHPilot";
    target.textContent = state.hosts.length ? "点 ☰ 选择主机" : "还没有主机";
    return;
  }
  name.textContent = tab.name || "SSH";
  target.textContent = `${tab.target} · ${tab.statusText}`;
}

function openTerminal(hostId) {
  const host = state.hosts.find((h) => String(h.id) === String(hostId));
  if (!host) return;
  const existing = [...state.tabs.entries()].find(([, t]) => t.hostId === hostId);
  if (existing) { activateTab(existing[0]); return; }

  const id = "t" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  const wrap = document.createElement("div");
  wrap.style.cssText = "width:100%;height:100%;display:none";
  $("#termHost").appendChild(wrap);

  const term = new Terminal({
    cols: 100, rows: 28,
    onResize: (c, r) => {
      const tab = state.tabs.get(id);
      if (tab && tab.ws && tab.ws.readyState === 1) {
        tab.ws.send(JSON.stringify({ t: "resize", cols: c, rows: r }));
      }
      $("#termSize").textContent = `${c}×${r}`;
    },
    onData: (d) => {
      const tab = state.tabs.get(id);
      if (tab && tab.ws && tab.ws.readyState === 1) {
        if (d === "\t") {
          // 记录本次 Tab，若远端只回了 BEL（多个候选）就自动补一次，见 onmessage
          tab.tabAt = Date.now();
          tab.tabRetried = false;
        }
        tab.ws.send(JSON.stringify({ t: "in", d }));
      }
    },
    onBell: () => {},
  });
  term.attach(wrap);

  const tab = {
    id, hostId, name: host.name, wrap, term, ws: null,
    status: "busy", statusText: "连接中",
    target: `${host.username}@${host.host}:${host.port}`,
  };
  state.tabs.set(id, tab);
  activateTab(id);
  setTimeout(() => {
    term.fitTo($("#termHost"));
    connectWs(tab, host);
  }, 30);
}

function connectWs(tab, host) {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const url = `${proto}://${location.host}/ws/term?host_id=${host.id}` +
    `&cols=${tab.term.cols}&rows=${tab.term.rows}`;
  let ws;
  try { ws = new WebSocket(url); } catch (e) {
    setTabStatus(tab, "err", "连接失败");
    return;
  }
  tab.ws = ws;

  ws.onopen = () => {
    setTabStatus(tab, "ok", "已连接");
    // 桌面端连上即可打字；移动端等用户点终端再弹键盘
    if (!isMobileLayout()) {
      tab.term.focusInput();
    }
  };
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (e) { return; }
    if (msg.t === "out") {
      tab.term.write(msg.d);
      /* Tab 补全增强：bash 遇到多候选时只回一个 BEL（0x07），
         用户要再按一两次才看得到候选列表。这里检测「Tab 后只收到纯响铃」，
         自动补发一次 Tab，等于按一下就能列出候选。可用设置关闭。 */
      if (msg.d === "\x07" && state.settings.tab_retry !== false &&
          tab.tabAt && !tab.tabRetried &&
          Date.now() - tab.tabAt < 600 && tab.ws.readyState === 1) {
        tab.tabRetried = true;
        tab.ws.send(JSON.stringify({ t: "in", d: "\t" }));
      } else if (msg.d !== "\x07") {
        tab.tabAt = 0;
      }
    } else if (msg.t === "closed") {
      tab.term.write(`\r\n\x1b[33m[会话结束] ${msg.reason || ""}\x1b[0m\r\n`);
      setTabStatus(tab, "idle", "已断开");
    }
  };
  ws.onerror = () => setTabStatus(tab, "err", "连接错误");
  ws.onclose = (ev) => {
    if (tab.status !== "idle") setTabStatus(tab, "idle", ev.wasClean ? "已关闭" : "异常断开");
  };
}

function setTabStatus(tab, cls, text) {
  tab.status = cls;
  tab.statusText = text;
  if (state.activeTabId === tab.id) {
    $("#connState").className = "state " + cls;
    $("#connState").textContent = text;
    syncMobileBar();
  }
  renderTabs();
}

function closeTab(id) {
  const tab = state.tabs.get(id);
  if (!tab) return;
  try {
    if (tab.ws && tab.ws.readyState === 1) tab.ws.send(JSON.stringify({ t: "close" }));
    if (tab.ws) tab.ws.close();
  } catch (e) { /* ignore */ }
  tab.wrap.remove();
  state.tabs.delete(id);
  if (state.activeTabId === id) {
    const next = state.tabs.keys().next();
    state.activeTabId = next.done ? null : next.value;
    if (state.activeTabId) activateTab(state.activeTabId);
    else {
      $("#connState").className = "state idle";
      $("#connState").textContent = "未连接";
      $("#termSize").textContent = "—";
    }
  }
  renderTabs();
}

function activeTab() {
  return state.tabs.get(state.activeTabId) || null;
}

function renderSessions() {
  const ul = $("#sessionList");
  ul.innerHTML = "";
  $("#sessCount").textContent = state.sessions.length;
  if (!state.sessions.length) {
    ul.innerHTML = `<li class="muted" style="padding:6px 8px;font-size:11px">暂无活动会话</li>`;
    return;
  }
  for (const s of state.sessions) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="dot" style="background:var(--accent-2)"></span>
      <span class="meta"><b>${esc(s.host)}</b><small>${esc(s.target)}</small></span>`;
    li.addEventListener("click", () => {
      const tab = [...state.tabs.values()].find((t) => t.id === s.id);
      if (tab) activateTab(tab.id);
    });
    ul.appendChild(li);
  }
}

/* ============================================================
   6. 快捷指令
   ============================================================ */
function renderGroups() {
  const sel = $("#presetGroup");
  sel.innerHTML = `<option value="">全部分组</option>` +
    state.presets.groups.map((g) =>
      `<option value="${g.id}">${g.icon} ${g.name} (${g.count})</option>`).join("");
}

function currentPresets() {
  const q = $("#presetSearch").value.trim().toLowerCase();
  const g = $("#presetGroup").value;
  const os = $("#presetOs").value;
  const flat = [];
  for (const grp of state.presets.groups) {
    if (g && grp.id !== g) continue;
    for (const it of grp.items) {
      if (os && it.os !== os && it.os !== "any") continue;
      if (q) {
        const tags = it.tags || [];
        const hay = `${it.title} ${it.desc} ${it.cmd} ${tags.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) continue;
      }
      flat.push({ ...it, groupName: grp.name, groupIcon: grp.icon });
    }
  }
  return flat;
}

/** 指令的唯一键：内置用 id，自定义用 preset_id（u{uid}:{n}） */
function presetKey(it) {
  return it.preset_id || it.id;
}

function renderPresets() {
  const box = $("#presetList");
  const items = currentPresets();
  box.innerHTML = "";
  if (!items.length) {
    box.innerHTML = `<div class="empty">没有匹配的指令<br>
      <small>点右上「＋ 指令」可以自己加一条</small></div>`;
    return;
  }
  for (const it of items) {
    const el = document.createElement("div");
    const active = state.activePreset && presetKey(state.activePreset) === presetKey(it);
    el.className = "preset-card" + (it.danger ? " danger" : "") +
      (it.custom ? " custom" : "") + (active ? " active" : "");
    el.title = (it.desc || it.title) + (it.custom ? "（自定义）" : "");
    el.innerHTML = `<span class="g">${it.groupIcon}</span>${esc(it.title)}` +
      (it.custom ? `<span class="mine">我的</span>` : "");
    el.addEventListener("click", (e) => {
      if (e.target.classList && e.target.classList.contains("mine")) {
        e.stopPropagation();
        openPresetEditorById(presetKey(it));
        return;
      }
      pickPreset(presetKey(it));
    });
    el.addEventListener("dblclick", () => {
      if (it.custom) openPresetEditorById(presetKey(it));
    });
    box.appendChild(el);
  }
}

function pickPreset(id) {
  let found = null;
  for (const g of state.presets.groups) {
    const it = g.items.find((x) => presetKey(x) === id || x.id === id);
    if (it) { found = { ...it, groupName: g.name, groupIcon: g.icon }; break; }
  }
  if (!found) return;
  state.activePreset = found;
  state.presetValues = {};
  for (const p of found.params || []) state.presetValues[p.name] = p.default;
  renderPresets();
  // 选中指令后确保右侧停在「执行」页（移动端尤其重要，否则面板停在文件页看不到参数）
  selectPanelTab("run");
  renderDetail();
}

/** 切换右侧面板页签：run（执行） / files（文件） / monitor（监控） */
function selectPanelTab(name) {
  $$(".panel-tabs button").forEach((x) => x.classList.toggle("active", x.dataset.panel === name));
  $("#panelRun").classList.toggle("hidden", name !== "run");
  $("#panelFiles").classList.toggle("hidden", name !== "files");
  $("#panelMonitor").classList.toggle("hidden", name !== "monitor");
  if (name === "files") refreshFiles();
  if (name === "monitor") {
    if (state.user && state.user.role === "guest") {
      renderMonitorLocked();      // 游客：显示需要登录的说明
    } else {
      startMonitor();
    }
  } else {
    stopMonitor();
  }
}

function renderDetail() {
  const host = state.hosts.find((h) => String(h.id) === String(state.activeHostId));
  const box = $("#presetDetail");
  const p = state.activePreset;
  if (!p) {
    box.innerHTML = `<div class="empty">选择一条快捷指令<br><small>左侧主机 → 点选底部指令 → 右侧填参数执行</small></div>`;
    return;
  }
  const params = p.params || [];
  const paramHtml = params.length ? params.map((f) => {
    const val = state.presetValues[f.name] ?? f.default ?? "";
    if (f.type === "bool") {
      const on = String(val).toLowerCase() === "true" || val === "1" ? "checked" : "";
      return `<label style="display:flex;align-items:center;gap:6px;margin-bottom:6px">
        <input type="checkbox" data-param="${f.name}" data-bool="1" ${on}
          style="width:auto;margin:0" /> ${esc(f.label)}${f.help ? ` <small>${esc(f.help)}</small>` : ""}</label>`;
    }
    if (f.type === "choice") {
      return `<label>${esc(f.label)}<select data-param="${f.name}">` +
        f.choices.map((c) => `<option value="${esc(c)}" ${c === val ? "selected" : ""}>${esc(c)}</option>`).join("") +
        `</select></label>`;
    }
    const t = f.type === "password" ? "password" : (f.type === "int" ? "number" : "text");
    const req = f.required ? `<em class="req-mark">*</em>` : "";
    return `<label>${esc(f.label)}${req}${f.help ? ` <small>${esc(f.help)}</small>` : ""}
      <input type="${t}" data-param="${f.name}" value="${esc(val)}"
        placeholder="${esc(f.placeholder || "")}" /></label>`;
  }).join("") : `<div class="hint">该指令没有参数，可直接执行。</div>`;

  box.className = "";
  box.innerHTML = `<div class="detail">
    <h2>${esc(p.title)}</h2>
    <div class="sub">${esc(p.groupName)} · ${p.os}${p.desc ? " · " + esc(p.desc) : ""}</div>
    ${p.tags && p.tags.length ? `<div class="tags">${p.tags.map((t) => `<span>${esc(t)}</span>`).join("")}</div>` : ""}
    ${paramHtml}
    <div class="hint">预览</div>
    <pre id="presetPreview"></pre>
    ${p.danger ? `<div class="hint warn">⚠ 该指令会改变系统状态，执行前请确认目标主机</div>` : ""}
    <div class="actions">
      <button id="btnRunPreset" class="primary">在主机执行</button>
      <button id="btnSendPreset" class="ghost">写入终端</button>
      ${p.custom ? `<button id="btnEditPreset" class="ghost">编辑</button>` : ""}
    </div>
    <div class="hint" id="runHint">${host ? `目标：${esc(host.name)} (${esc(host.username)}@${esc(host.host)})` : "先在左侧选择主机"}</div>
    <pre id="runResult" style="display:none"></pre>
  </div>`;

  box.querySelectorAll("[data-param]").forEach((el) => {
    const name = el.dataset.param;
    const handler = () => {
      state.presetValues[name] = el.dataset.bool ? (el.checked ? "true" : "") : el.value;
      updatePreview(p);
    };
    el.addEventListener(el.dataset.bool ? "change" : "input", handler);
  });
  updatePreview(p);
  $("#btnRunPreset").addEventListener("click", () => runPreset(p, false));
  $("#btnSendPreset").addEventListener("click", () => runPreset(p, true));
  const btnEditPreset = $("#btnEditPreset");
  if (btnEditPreset) {
    btnEditPreset.addEventListener("click", () => openPresetEditorById(presetKey(p)));
  }
}

function renderLocal(preset, values) {
  // 与后端 presets.render 语义一致：只替换已声明参数，其余花括号原样保留
  const declared = new Set((preset.params || []).map((p) => p.name));
  const has = (n) => Object.prototype.hasOwnProperty.call(values, n);
  let text = String(preset.cmd);
  text = text.replace(/\{\?([a-z][a-z0-9_]*)\}([\s\S]*?)\{\/\1\}/g, (m, name, body) => {
    if (!declared.has(name)) return m;
    const v = String(values[name] ?? "");
    return /^(1|true|yes|on)$/i.test(v) ? body : "";
  });
  text = text.replace(/\{([a-z][a-z0-9_]*)\}/g, (m, name) => {
    if (!declared.has(name)) return m;
    return has(name) && values[name] !== "" ? values[name] : m;
  });
  return text.replace(/\n{3,}/g, "\n\n").trim();
}

function updatePreview(p) {
  const pre = $("#presetPreview");
  if (pre) pre.textContent = renderLocal(p, state.presetValues);
}

async function runPreset(p, toTerminal) {
  const host = state.hosts.find((h) => String(h.id) === String(state.activeHostId));
  if (!host) { toast("先选择一台主机", true); return; }
  const cmd = renderLocal(p, state.presetValues);

  if (toTerminal) {
    const tab = activeTab() && activeTab().hostId === host.id ? activeTab() : null;
    if (!tab) { toast("请先为这台主机打开终端", true); return; }
    tab.ws.send(JSON.stringify({ t: "in", d: cmd.replace(/\n/g, "\r") + "\r" }));
    toast("已写入终端");
    return;
  }

  if (p.danger && state.settings.confirm_danger !== false) {
    if (!confirm(`「${p.title}」会修改 ${host.name} 的状态，继续？\n\n${cmd.slice(0, 400)}`)) return;
  }
  const btn = $("#btnRunPreset");
  btn.disabled = true;
  btn.textContent = "执行中…";
  const out = $("#runResult");
  out.style.display = "block";
  out.textContent = "$ " + cmd + "\n\n…";
  try {
    const r = await api("/api/exec", {
      method: "POST",
      body: JSON.stringify({ host_id: host.id, command: cmd, timeout: 120 }),
    });
    let body = `$ ${cmd}\n\n`;
    if (r.stdout) body += r.stdout;
    if (r.stderr) body += `\n[stderr]\n${r.stderr}`;
    body += `\n[退出码 ${r.code} · ${r.elapsed}s]`;
    out.textContent = body;
  } catch (e) {
    out.textContent = `$ ${cmd}\n\n[失败] ${e.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "在主机执行";
  }
}

/* ============================================================
   7. 文件（SFTP）
   ============================================================ */
async function refreshFiles() {
  if (!state.files.hostId) {
    $("#fileList").innerHTML = `<div class="empty">先选择主机</div>`;
    return;
  }
  $("#filePath").textContent = state.files.path || ".";
  $("#fileList").innerHTML = `<div class="empty">加载中…</div>`;
  try {
    const r = await api(`/api/files?host_id=${state.files.hostId}&path=${encodeURIComponent(state.files.path)}`);
    state.files.items = r.items || [];
    state.files.parent = r.parent || ".";
    if (!r.sftp_ok) {
      $("#fileList").innerHTML = `<div class="empty">SFTP 不可用<br><small>${esc(r.error || "")}</small></div>`;
      return;
    }
    renderFiles();
  } catch (e) {
    $("#fileList").innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

function renderFiles() {
  const box = $("#fileList");
  box.innerHTML = "";
  if (!state.files.items.length) {
    box.innerHTML = `<div class="empty">空目录</div>`;
    return;
  }
  for (const f of state.files.items) {
    const el = document.createElement("div");
    el.className = "f";
    el.innerHTML = `<span>${f.dir ? "📁" : f.link ? "🔗" : "📄"}</span>
      <span class="n" title="${esc(f.path)}">${esc(f.name)}</span>
      <span class="s">${f.dir ? "" : fmtSize(f.size)}</span>
      <span class="ops">
        ${f.dir ? "" : `<button data-op="get">↓</button>`}
        <button data-op="ren">✎</button>
        <button data-op="del">🗑</button>
      </span>`;
    el.addEventListener("click", (e) => {
      const op = e.target.dataset && e.target.dataset.op;
      if (op === "get") { e.stopPropagation(); downloadFile(f); return; }
      if (op === "ren") { e.stopPropagation(); renameFile(f); return; }
      if (op === "del") { e.stopPropagation(); deleteFile(f); return; }
      if (f.dir) { state.files.path = f.path; refreshFiles(); }
    });
    box.appendChild(el);
  }
}

async function downloadFile(f) {
  const url = `/api/files/download?host_id=${state.files.hostId}&path=${encodeURIComponent(f.path)}`;
  const a = document.createElement("a");
  a.href = url; a.download = f.name;
  document.body.appendChild(a); a.click(); a.remove();
  toast(`开始下载 ${f.name}`);
}

async function deleteFile(f) {
  if (!confirm(`删除 ${f.path}？`)) return;
  try {
    await api("/api/files/mutate", {
      method: "POST",
      body: JSON.stringify({ host_id: state.files.hostId, action: f.dir ? "rmdir" : "delete", path: f.path }),
    });
    toast("已删除");
    refreshFiles();
  } catch (e) { toast(e.message, true); }
}

async function renameFile(f) {
  const target = prompt("重命名为（完整路径）", f.path);
  if (!target || target === f.path) return;
  try {
    await api("/api/files/mutate", {
      method: "POST",
      body: JSON.stringify({ host_id: state.files.hostId, action: "rename", path: f.path, target }),
    });
    toast("已重命名");
    refreshFiles();
  } catch (e) { toast(e.message, true); }
}

async function mkdirFile() {
  if (!state.files.hostId) return;
  const name = prompt("新目录名");
  if (!name) return;
  const base = state.files.path === "." ? "" : state.files.path.replace(/\/$/, "");
  try {
    await api("/api/files/mutate", {
      method: "POST",
      body: JSON.stringify({
        host_id: state.files.hostId, action: "mkdir", path: `${base}/${name}`,
      }),
    });
    toast("已创建");
    refreshFiles();
  } catch (e) { toast(e.message, true); }
}

function uploadFiles(files) {
  const hostId = state.files.hostId;
  if (!hostId || !files.length) return;
  const base = state.files.path === "." ? "" : state.files.path.replace(/\/$/, "");
  let i = 0;
  const next = () => {
    if (i >= files.length) { refreshFiles(); toast("上传完成"); return; }
    const file = files[i++];
    if (file.size > 128 * 1024 * 1024) { toast(`${file.name} 超过 128 MiB，跳过`, true); next(); return; }
    const reader = new FileReader();
    reader.onload = async () => {
      const b64 = String(reader.result).split(",")[1] || "";
      try {
        await api("/api/files/upload", {
          method: "POST",
          body: JSON.stringify({ host_id: hostId, path: `${base}/${file.name}`, content_b64: b64 }),
        });
        toast(`已上传 ${file.name}`);
      } catch (e) { toast(`${file.name}: ${e.message}`, true); }
      next();
    };
    reader.readAsDataURL(file);
  };
  next();
}

/* ============================================================
   8. 审计 / 设置
   ============================================================ */
async function showAudit() {
  const r = await api("/api/audit?limit=200");
  const rows = r.items.map((a) => `<tr>
      <td>${fmtTime(a.ts)}</td>
      <td>${esc(a.host || "—")}</td>
      <td>${esc(a.action)}</td>
      <td style="word-break:break-all">${esc(a.detail)}</td>
      <td style="color:${a.ok ? "var(--accent-2)" : "var(--danger)"}">${a.ok ? "OK" : "FAIL"}</td>
    </tr>`).join("");
  $("#infoTitle").textContent = "审计日志";
  $("#infoBody").innerHTML = `<table>
      <thead><tr><th>时间</th><th>主机</th><th>动作</th><th>详情</th><th>结果</th></tr></thead>
      <tbody>${rows || `<tr><td colspan="5">暂无记录</td></tr>`}</tbody></table>
    <div class="modal-actions" style="margin-top:10px">
      <button id="btnClearAudit" class="ghost">清空日志</button></div>`;
  $("#modalInfo").classList.remove("hidden");
  const btn = $("#btnClearAudit");
  if (btn) btn.addEventListener("click", async () => {
    if (!confirm("清空全部审计日志？")) return;
    await api("/api/audit/clear", { method: "POST", body: "{}" });
    $("#modalInfo").classList.add("hidden");
    toast("已清空");
  });
}

function showSettings() {
  const s = state.settings;
  $("#infoTitle").textContent = "设置";
  $("#infoBody").innerHTML = `
    <div class="kv"><span>只读模式（拦截一切写操作）</span>
      <input type="checkbox" id="sReadOnly" ${s.read_only ? "checked" : ""} /></div>
    <div class="kv"><span>危险指令二次确认</span>
      <input type="checkbox" id="sConfirm" ${s.confirm_danger !== false ? "checked" : ""} /></div>
    <div class="kv"><span>Tab 按一次即列出候选（自动补发）</span>
      <input type="checkbox" id="sTabRetry" ${s.tab_retry !== false ? "checked" : ""} /></div>
    <div class="kv"><span>终端字号</span>
      <input type="number" id="sFont" min="10" max="20" value="${s.font_size || 13}" /></div>
    <div class="kv"><span>凭据加密后端</span><span>${esc(state.engine.crypto || "")}</span></div>
    <div class="kv"><span>paramiko</span><span>${esc(state.engine.paramiko_version || "未安装")}</span></div>
    <div class="modal-actions" style="margin-top:12px;justify-content:flex-start">
      <button id="sSave" class="primary">保存设置</button></div>`;
  $("#modalInfo").classList.remove("hidden");
  $("#sSave").addEventListener("click", async () => {
    const payload = {
      read_only: $("#sReadOnly").checked,
      confirm_danger: $("#sConfirm").checked,
      tab_retry: $("#sTabRetry").checked,
      font_size: Number($("#sFont").value || 13),
    };
    try {
      await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
      Object.assign(state.settings, payload);
      applySettings();
      $("#modalInfo").classList.add("hidden");
      toast("已保存");
    } catch (e) { toast(e.message, true); }
  });
}

function applySettings() {
  const size = Number(state.settings.font_size || 13);
  document.documentElement.style.setProperty("--term-font", size + "px");
  // 字号变了必须重新测量字符宽度并重算行列，否则光标会错位
  for (const tab of state.tabs.values()) {
    tab.term.root.style.fontSize = size + "px";
    tab.term.fitTo($("#termHost"));
  }
}

/* ============================================================
   9. 事件绑定
   ============================================================ */
function bindUI() {
  /* 全局按键路由：焦点不在表单控件上时，把所有按键交给当前终端。
     否则点过快捷指令卡片/按钮之后，Tab 会被浏览器拿去切换焦点，
     表现就是「Tab 补全没反应」。 */
  document.addEventListener("keydown", (e) => {
    const tab = activeTab();
    if (!tab || !tab.term) return;
    if (!$("#modalHost").classList.contains("hidden")) return;
    if (!$("#modalInfo").classList.contains("hidden")) return;

    const el = document.activeElement;
    const tag = el ? el.tagName : "";
    const isFormField = /^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (el && el.isContentEditable);
    if (isFormField) return;          // 正在填参数，交给浏览器

    if (e.key === "Escape") return;    // 留给弹窗关闭
    tab.term._onKey(e, false);
  }, true);

  $("#btnNewHost").addEventListener("click", () => openHostModal(null));
  $("#btnAudit").addEventListener("click", showAudit);
  $("#btnSettings").addEventListener("click", showSettings);

  /* ---- 账号 ---- */
  $$(".auth-tabs button").forEach((b) => {
    b.addEventListener("click", () => setAuthMode(b.dataset.tab));
  });
  const authForm = $("#authForm");
  if (authForm) authForm.addEventListener("submit", submitAuth);

  const btnUserMenu = $("#btnUserMenu");
  if (btnUserMenu) btnUserMenu.addEventListener("click", openUserMenu);
  $("#userChip").addEventListener("click", (e) => {
    if (e.target.id !== "btnUserMenu") openUserMenu();
  });
  $("#userCancel").addEventListener("click", () => $("#modalUser").classList.add("hidden"));
  $("#btnLogout").addEventListener("click", doLogout);
  $("#btnChangePw").addEventListener("click", changePassword);

  /* ---- 管理后台 ---- */
  $("#btnAdmin").addEventListener("click", openAdmin);
  $("#adminClose").addEventListener("click", () => $("#modalAdmin").classList.add("hidden"));
  $("#adminRefresh").addEventListener("click", adminLoad);
  $$(".admin-tabs button").forEach((b) => {
    b.addEventListener("click", () => adminSelectTab(b.dataset.atab));
  });
  $("#adminUserSearch").addEventListener("input", renderAdminUsers);
  $("#adminShowGuests").addEventListener("change", renderAdminUsers);
  $("#setAllowRegister").addEventListener("change", adminSaveSettings);
  $("#setAllowGuest").addEventListener("change", adminSaveSettings);

  /* ---- 游客模式 ---- */
  const btnGuest = $("#btnGuest");
  if (btnGuest) btnGuest.addEventListener("click", enterGuest);
  const gbLogin = $("#gbLogin");
  if (gbLogin) gbLogin.addEventListener("click", () => {
    showAuth("注册或登录后，数据可跨设备同步");
  });
  const gbClose = $("#gbClose");
  if (gbClose) gbClose.addEventListener("click", () => {
    const bar = $("#guestBar");
    bar.dataset.dismissed = "1";
    bar.classList.add("hidden");
  });
  const muGoLogin = $("#muGoLogin");
  if (muGoLogin) muGoLogin.addEventListener("click", () => {
    $("#modalUser").classList.add("hidden");
    showAuth("注册或登录后，数据可跨设备同步");
  });

  /* ---- 自定义指令 ---- */
  $("#btnNewPreset").addEventListener("click", () => {
    if (!state.user) { showAuth(); return; }
    if (state.user.role === "guest") {
      showAuth("游客可以随意使用内置指令；注册账号后可保存自己的指令并跨设备同步");
      return;
    }
    openPresetEditor();
  });
  $("#presetCancel").addEventListener("click", () => $("#modalPreset").classList.add("hidden"));
  $("#presetSave").addEventListener("click", savePreset);
  $("#presetDelete").addEventListener("click", deletePreset);

  /* ---- 监控 ---- */
  $("#btnMonRefresh").addEventListener("click", fetchMetrics);
  $("#monAuto").addEventListener("change", () => {
    if ($("#monAuto").checked) fetchMetrics();
  });

  $("#hAuth").addEventListener("change", syncAuthFields);
  $("#hostCancel").addEventListener("click", () => $("#modalHost").classList.add("hidden"));
  $("#hostSave").addEventListener("click", saveHost);
  $("#infoClose").addEventListener("click", () => $("#modalInfo").classList.add("hidden"));

  $("#presetSearch").addEventListener("input", renderPresets);
  $("#presetGroup").addEventListener("change", renderPresets);
  $("#presetOs").addEventListener("change", renderPresets);

  $$(".panel-tabs button").forEach((b) => {
    b.addEventListener("click", () => selectPanelTab(b.dataset.panel || "run"));
  });

  $("#btnUp").addEventListener("click", () => {
    state.files.path = state.files.parent || ".";
    refreshFiles();
  });
  $("#btnRefresh").addEventListener("click", refreshFiles);
  $("#btnMkdir").addEventListener("click", mkdirFile);
  $("#btnUpload").addEventListener("click", () => $("#uploadInput").click());
  $("#uploadInput").addEventListener("change", (e) => {
    uploadFiles(Array.from(e.target.files || []));
    e.target.value = "";
  });

  window.addEventListener("resize", () => {
    const tab = activeTab();
    if (tab) tab.term.fitTo($("#termHost"));
  });

  /* ============ 移动端：抽屉 + 按键条 ============ */
  const isMobile = () => isMobileLayout();

  function closeDrawers() {
    $("#app .side").classList.remove("open");
    $("#app .panel").classList.remove("open");
    document.body.classList.remove("show-presets");
    $("#drawerMask").classList.add("hidden");
  }

  function openDrawer(name) {
    const side = $("#app .side");
    const panel = $("#app .panel");
    const mask = $("#drawerMask");
    document.body.classList.remove("show-presets");
    side.classList.toggle("open", name === "side");
    panel.classList.toggle("open", name === "panel");
    mask.classList.toggle("hidden", name === null);
    if (name === "panel") refreshFiles();
  }

  function togglePresets() {
    const on = !document.body.classList.contains("show-presets");
    document.body.classList.toggle("show-presets", on);
    if (on) {
      // 预设区是底部弹出层，遮罩一起显示
      $("#app .side").classList.remove("open");
      $("#app .panel").classList.remove("open");
      $("#drawerMask").classList.remove("hidden");
      // 让预设列表滚到顶部
      const list = $("#presetList");
      if (list) list.scrollTop = 0;
    } else {
      $("#drawerMask").classList.add("hidden");
    }
    const btn = $("#mBtnCmds");
    if (btn) btn.classList.toggle("active", on);
  }

  const mHosts = $("#mBtnHosts");
  if (mHosts) mHosts.addEventListener("click", () => {
    const isOpen = $("#app .side").classList.contains("open");
    openDrawer(isOpen ? null : "side");
  });
  const mPanel = $("#mBtnPanel");
  if (mPanel) mPanel.addEventListener("click", () => {
    const isOpen = $("#app .panel").classList.contains("open");
    openDrawer(isOpen ? null : "panel");
  });
  const mCmds = $("#mBtnCmds");
  if (mCmds) mCmds.addEventListener("click", togglePresets);

  const maskEl = $("#drawerMask");
  if (maskEl) maskEl.addEventListener("click", closeDrawers);

  // 触屏：点主机后收起抽屉；点操作按钮（测试/编辑/删除）不收起
  $("#hostList").addEventListener("click", (e) => {
    if (!isMobile()) return;
    const inActs = e.target.closest && e.target.closest(".acts");
    if (!inActs) closeDrawers();
  });
  document.addEventListener("click", (e) => {
    if (isMobile() && e.target.closest && e.target.closest(".preset-card")) {
      closeDrawers();
      // 选完指令直接打开参数面板
      setTimeout(() => openDrawer("panel"), 60);
    }
  });

  /* 底部按键条：虚拟键盘打不出的键 */
  const KEY_MAP = {
    esc: "\x1b", tab: "\t", ctrlc: "\x03", enter: "\r",
    left: "\x1b[D", up: "\x1b[A", down: "\x1b[B", right: "\x1b[C",
  };
  const keybar = $("#keybar");
  if (keybar) {
    // 按键条按钮不应抢走焦点（否则点一下方向键软键盘就收起来）；
    // 用 pointerdown 阻止默认行为，click 仍然会触发。
    keybar.addEventListener("pointerdown", (e) => {
      if (e.target.closest && e.target.closest("button")) e.preventDefault();
    });
    keybar.addEventListener("click", (e) => {
      const btn = e.target.closest ? e.target.closest("button[data-key]") : null;
      if (!btn) return;
      const k = btn.dataset.key;
      const tab = activeTab();
      if (k === "kb") {
        // 收起/弹出软键盘
        if (tab && tab.term && tab.term.ime) {
          if (document.activeElement === tab.term.ime) {
            tab.term.ime.blur();
          } else {
            tab.term.focusInput();
          }
        }
        btn.classList.toggle("active", !!(tab && tab.term && tab.term.ime &&
          document.activeElement === tab.term.ime));
        return;
      }
      if (!tab || !tab.ws || tab.ws.readyState !== 1) return;
      if (k === "ctrl") {
        // 粘滞 Ctrl：先点 Ctrl 再打字母
        tab.term.stickyCtrl = !tab.term.stickyCtrl;
        btn.classList.toggle("active", tab.term.stickyCtrl);
        if (tab.term.stickyCtrl) {
          tab.term.onCtrlConsumed = () => btn.classList.remove("active");
          tab.term.focusInput();
        }
        return;
      }
      const seq = KEY_MAP[k];
      if (seq) tab.term.onData(seq);
    });
  }

  // 软键盘弹出会改变可视区高度：重新适配终端行列数
  if (window.visualViewport) {
    const onVPResize = () => {
      const tab = activeTab();
      if (tab) tab.term.fitTo($("#termHost"));
    };
    window.visualViewport.addEventListener("resize", onVPResize);
    window.visualViewport.addEventListener("scroll", onVPResize);
  }

  // 切到 PC 宽度时自动收起抽屉
  window.addEventListener("resize", () => {
    if (!isMobile()) closeDrawers();
  });

  // 首次进入移动端：若已有会话，把目标同步到顶栏
  syncMobileBar();

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeDrawers();
      $("#modalHost").classList.add("hidden");
      $("#modalInfo").classList.add("hidden");
    }
  });
}

/* ============================================================
   10. 自定义指令（我的指令）
   ============================================================ */
let editingPresetId = null;

function openPresetEditor() {
  editingPresetId = null;
  $("#presetModalTitle").textContent = "新增指令";
  $("#pTitle").value = "";
  $("#pDesc").value = "";
  $("#pOs").value = "linux";
  $("#pGroup").value = "custom";
  $("#pCmd").value = "";
  $("#pParams").value = "";
  $("#pTags").value = "";
  $("#pDanger").checked = false;
  $("#presetDelete").classList.add("hidden");
  setPresetMsg("");
  $("#modalPreset").classList.remove("hidden");
  setTimeout(() => $("#pTitle").focus(), 60);
}

function openPresetEditorById(pid) {
  let found = null;
  for (const g of state.presets.groups) {
    const it = g.items.find((x) => presetKey(x) === pid);
    if (it) { found = it; break; }
  }
  if (!found || !found.custom) return;
  editingPresetId = found.id;
  $("#presetModalTitle").textContent = "编辑指令";
  $("#pTitle").value = found.title || "";
  $("#pDesc").value = found.desc || "";
  $("#pOs").value = found.os || "linux";
  $("#pGroup").value = found.group === "mine" ? "custom" : (found.group || "custom");
  $("#pCmd").value = found.cmd || "";
  $("#pParams").value = (found.params && found.params.length)
    ? JSON.stringify(found.params, null, 2) : "";
  $("#pTags").value = (found.tags || []).join(", ");
  $("#pDanger").checked = !!found.danger;
  $("#presetDelete").classList.remove("hidden");
  setPresetMsg("");
  $("#modalPreset").classList.remove("hidden");
}

function setPresetMsg(msg, cls = "") {
  const el = $("#presetMsg");
  el.textContent = msg || "";
  el.className = "form-msg" + (cls ? " " + cls : "");
}

async function savePreset() {
  let params = [];
  const rawParams = $("#pParams").value.trim();
  if (rawParams) {
    try {
      params = JSON.parse(rawParams);
    } catch (e) {
      setPresetMsg("参数定义不是合法 JSON", "err");
      return;
    }
    if (!Array.isArray(params)) {
      setPresetMsg("参数定义必须是 JSON 数组，例如 [{...}]", "err");
      return;
    }
  }
  const payload = {
    title: $("#pTitle").value.trim(),
    desc: $("#pDesc").value.trim(),
    os: $("#pOs").value,
    group: $("#pGroup").value.trim() || "custom",
    cmd: $("#pCmd").value,
    params,
    tags: $("#pTags").value,
    danger: $("#pDanger").checked,
  };
  if (editingPresetId) payload.id = editingPresetId;
  const btn = $("#presetSave");
  btn.disabled = true;
  try {
    await api("/api/presets/custom", { method: "POST", body: JSON.stringify(payload) });
    $("#modalPreset").classList.add("hidden");
    toast(editingPresetId ? "已更新指令" : "已新增指令");
    const s = await api("/api/state");
    state.presets = s.presets;
    renderGroups();
    renderPresets();
    if (state.user) renderUser();
  } catch (e) {
    setPresetMsg(e.message, "err");
  } finally {
    btn.disabled = false;
  }
}

async function deletePreset() {
  if (!editingPresetId) return;
  if (!confirm("删除这条自定义指令？")) return;
  try {
    await api(`/api/presets/custom/${editingPresetId}`, { method: "DELETE" });
    $("#modalPreset").classList.add("hidden");
    if (state.activePreset && state.activePreset.custom) {
      state.activePreset = null;
      renderDetail();
    }
    toast("已删除");
    const s = await api("/api/state");
    state.presets = s.presets;
    renderGroups();
    renderPresets();
  } catch (e) {
    setPresetMsg(e.message, "err");
  }
}

/* ============================================================
   11. 资源监控（CPU / 内存 / 网络 / 磁盘）
   ============================================================ */
function monitorHostId() {
  return state.activeHostId || null;
}

function startMonitor() {
  stopMonitor();
  const hid = monitorHostId();
  if (!hid) {
    $("#monTarget").textContent = "先在左侧选择主机";
    $("#monBody").innerHTML = `<div class="empty">选择主机后查看 CPU / 内存 / 网络 / 磁盘</div>`;
    return;
  }
  const host = state.hosts.find((h) => String(h.id) === String(hid));
  $("#monTarget").textContent = host
    ? `${host.name} · ${host.username}@${host.host}`
    : "未知主机";
  fetchMetrics();
  const sec = Math.max(2, Math.min(30, Number(state.settings.monitor_interval || 3)));
  state.monitor.timer = setInterval(() => {
    if ($("#monAuto").checked) fetchMetrics();
  }, sec * 1000);
}

function stopMonitor() {
  if (state.monitor.timer) {
    clearInterval(state.monitor.timer);
    state.monitor.timer = null;
  }
}

async function fetchMetrics() {
  const hid = monitorHostId();
  if (!hid || state.monitor.busy) return;
  state.monitor.busy = true;
  try {
    const d = await api(`/api/metrics?host_id=${hid}`);
    if (!d.ok) {
      $("#monBody").innerHTML =
        `<div class="empty">${esc(d.error || "采集失败")}</div>`;
      return;
    }
    state.monitor.data = d;
    renderMetrics(d);
  } catch (e) {
    $("#monBody").innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  } finally {
    state.monitor.busy = false;
  }
}

function fmtBytes(n) {
  if (!n && n !== 0) return "—";
  const u = ["B", "K", "M", "G", "T"];
  let i = 0;
  let v = Number(n);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (v >= 100 ? v.toFixed(0) : v.toFixed(i ? 1 : 0)) + u[i];
}

function fmtRate(bps) {
  return fmtBytes(bps) + "/s";
}

function fmtUptime(sec) {
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d) return `${d}天 ${h}小时`;
  if (h) return `${h}小时 ${m}分`;
  return `${m}分`;
}

function barCls(pct) {
  if (pct >= 90) return "bar crit";
  if (pct >= 70) return "bar warn";
  return "bar";
}

function renderMetrics(d) {
  const cpu = d.cpu || {};
  const mem = d.mem || {};
  const swap = d.swap || {};
  const net = d.net || {};
  const load = d.load || [0, 0, 0];
  const pct = cpu.pct;
  const cpuTxt = pct === null || pct === undefined ? "采样中" : `${pct}%`;
  const loadPct = Math.min(100, (load[0] / (cpu.cores || 1)) * 100);

  const disks = (d.disks || []).map((k) => `
    <div>
      <div class="mon-kv">
        <span class="mp">${esc(k.mount)}</span>
        <b>${fmtBytes(k.used)} / ${fmtBytes(k.total)}（${k.pct}%）</b>
      </div>
      <div class="${barCls(k.pct)}"><i style="width:${Math.min(100, k.pct)}%"></i></div>
    </div>`).join("") || `<div class="mon-kv"><span>无可用分区数据</span></div>`;

  const top = (d.top || []).map((t) => `
    <div class="row2"><span>${t.cpu.toFixed(1)}%</span><span>${esc(t.name)}</span></div>`
  ).join("") || `<div class="mon-kv"><span>—</span></div>`;

  const detail = cpu.detail ? `
    <div class="mon-kv" style="margin-top:4px">
      <span>user ${cpu.detail.user}% · sys ${cpu.detail.system}% · iowait ${cpu.detail.iowait}%</span>
    </div>` : "";

  $("#monBody").innerHTML = `
    <div class="mon-card">
      <h4>CPU <b>${cpuTxt}</b><span class="grow"></span>
        <span>${cpu.cores || 1} 核</span></h4>
      <div class="${barCls(pct || 0)}"><i style="width:${Math.min(100, pct || 0)}%"></i></div>
      ${detail}
      <div class="mon-kv" style="margin-top:6px">
        <span>负载 1/5/15 分钟</span>
        <b>${load[0].toFixed(2)} / ${load[1].toFixed(2)} / ${load[2].toFixed(2)}</b>
      </div>
      <div class="${barCls(loadPct)}"><i style="width:${loadPct}%"></i></div>
    </div>

    <div class="mon-card">
      <h4>内存 <b>${mem.pct || 0}%</b><span class="grow"></span>
        <span>${fmtBytes(mem.used)} / ${fmtBytes(mem.total)}</span></h4>
      <div class="${barCls(mem.pct || 0)}"><i style="width:${Math.min(100, mem.pct || 0)}%"></i></div>
      ${swap.total ? `
        <div class="mon-kv" style="margin-top:8px">
          <span>Swap</span><b>${fmtBytes(swap.total - swap.free)} / ${fmtBytes(swap.total)}</b>
        </div>
        <div class="${barCls(swap.pct || 0)}"><i style="width:${Math.min(100, swap.pct || 0)}%"></i></div>` : ""}
    </div>

    <div class="mon-card">
      <h4>网络<span class="grow"></span>
        <span>${(net.ifaces || []).join(" ") || "—"}</span></h4>
      <div class="mon-net">
        <div class="dir"><small>下行</small><b>${fmtRate(net.rx_bps || 0)}</b></div>
        <div class="dir"><small>上行</small><b>${fmtRate(net.tx_bps || 0)}</b></div>
      </div>
    </div>

    <div class="mon-card">
      <h4>磁盘<span class="grow"></span></h4>
      <div class="mon-disk">${disks}</div>
    </div>

    <div class="mon-card">
      <h4>占用最高的进程<span class="grow"></span></h4>
      <div class="mon-top">${top}</div>
    </div>

    <div class="mon-card">
      <div class="mon-kv"><span>主机名</span><b>${esc(d.hostname || "—")}</b></div>
      <div class="mon-kv"><span>运行时长</span><b>${fmtUptime(d.uptime || 0)}</b></div>
      <div class="mon-updated">更新于 ${new Date((d.at || 0) * 1000).toLocaleTimeString()}</div>
    </div>`;
}

/* ============================================================
   12. 管理后台（仅管理员）
   ============================================================ */
const adminState = { users: [], overview: null, settings: {}, tab: "overview" };

function isAdmin() {
  return !!(state.user && state.user.role === "admin");
}

function openAdmin() {
  if (!isAdmin()) { toast("需要管理员权限", true); return; }
  $("#modalUser").classList.add("hidden");
  $("#modalAdmin").classList.remove("hidden");
  adminSelectTab(adminState.tab || "overview");
  adminLoad();
}

function adminSelectTab(name) {
  adminState.tab = name;
  $$(".admin-tabs button").forEach((b) =>
    b.classList.toggle("active", b.dataset.atab === name));
  $("#adminOverview").classList.toggle("hidden", name !== "overview");
  $("#adminUsers").classList.toggle("hidden", name !== "users");
  $("#adminSettings").classList.toggle("hidden", name !== "settings");
}

async function adminLoad() {
  try {
    const [ov, us] = await Promise.all([
      api("/api/admin/overview"),
      api("/api/admin/users"),
    ]);
    adminState.overview = ov.overview;
    adminState.users = us.users || [];
    renderAdminStats();
    renderAdminUsers();
    const s = (ov.overview && ov.overview.settings) || {};
    adminState.settings = s;
    $("#setAllowRegister").checked = !!s.allow_register;
    const g = $("#setAllowGuest");
    g.checked = !!s.allow_guest;
    g.disabled = !!s.guest_cli_disabled;
  } catch (e) {
    toast(e.message, true);
  }
}

function renderAdminStats() {
  const o = adminState.overview || {};
  const cards = [
    ["账号总数", o.users, "含游客"],
    ["注册用户", o.members, "不含游客"],
    ["游客", o.guests, "临时身份"],
    ["已停用", o.disabled, "无法登录"],
    ["主机", o.hosts, "全部账号合计"],
    ["自定义指令", o.presets, ""],
    ["审计记录", o.audits, ""],
    ["在线会话", o.sessions, "14 天内有效"],
  ];
  $("#adminStats").innerHTML = cards.map(([label, val, hint]) => `
    <div class="stat-card">
      <span class="stat-label">${esc(label)}</span>
      <b class="stat-value">${val == null ? "—" : val}</b>
      <span class="stat-hint">${esc(hint || "")}</span>
    </div>`).join("");
}

function fmtTs(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function renderAdminUsers() {
  const q = ($("#adminUserSearch").value || "").trim().toLowerCase();
  const showGuests = $("#adminShowGuests").checked;
  const rows = adminState.users.filter((u) => {
    if (!showGuests && u.role === "guest") return false;
    if (q && !u.username.toLowerCase().includes(q)) return false;
    return true;
  });
  const body = $("#adminUserRows");
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="7" class="empty">没有匹配的账号</td></tr>`;
    return;
  }
  body.innerHTML = rows.map((u) => {
    const roleText = u.role === "admin" ? "管理员" : (u.role === "guest" ? "游客" : "普通");
    const roleCls = u.role === "admin" ? "r-admin" : (u.role === "guest" ? "r-guest" : "r-user");
    const statusText = u.status === "active" ? "正常" : "已停用";
    const statusCls = u.status === "active" ? "s-on" : "s-off";
    const acts = [];
    if (u.can_disable) {
      acts.push(u.status === "active"
        ? `<button data-act="disable" data-id="${u.id}" class="mini">停用</button>`
        : `<button data-act="enable" data-id="${u.id}" class="mini">启用</button>`);
    }
    if (u.can_reset) {
      acts.push(`<button data-act="reset" data-id="${u.id}" class="mini">重置密码</button>`);
    }
    if (u.can_delete) {
      acts.push(`<button data-act="delete" data-id="${u.id}" class="mini danger-text">删除</button>`);
    }
    const selfTag = u.is_self ? `<span class="self-tag">当前</span>` : "";
    return `<tr class="${u.status === "active" ? "" : "row-off"}">
      <td class="u-name">${esc(u.username)}${selfTag}</td>
      <td><span class="role-badge ${roleCls}">${roleText}</span></td>
      <td><span class="status-badge ${statusCls}">${statusText}</span></td>
      <td class="num">${u.hosts}</td>
      <td class="num">${u.presets}</td>
      <td class="num">${fmtTs(u.last_login_at)}</td>
      <td class="u-acts">${acts.join("") || "<span class='muted'>—</span>"}</td>
    </tr>`;
  }).join("");

  body.querySelectorAll("[data-act]").forEach((el) => {
    el.addEventListener("click", () => adminUserAction(el.dataset.act, Number(el.dataset.id)));
  });
}

function adminMsg(text, cls = "") {
  const el = $("#adminUserMsg");
  el.textContent = text || "";
  el.className = "form-msg" + (cls ? " " + cls : "");
}

async function adminUserAction(act, uid) {
  const user = adminState.users.find((u) => u.id === uid);
  const name = user ? user.username : `#${uid}`;
  try {
    if (act === "disable" || act === "enable") {
      const status = act === "disable" ? "disabled" : "active";
      if (act === "disable" && !confirm(`停用「${name}」？该账号会立即被踢下线且无法登录。`)) return;
      await api(`/api/admin/users/${uid}`, {
        method: "POST", body: JSON.stringify({ action: "status", status }),
      });
      adminMsg(act === "disable" ? `已停用 ${name}` : `已启用 ${name}`, "ok");
    } else if (act === "reset") {
      const pw = prompt(`为「${name}」设置新密码（至少 6 位）`);
      if (!pw) return;
      if (pw.length < 6) { adminMsg("密码至少 6 位", "err"); return; }
      await api(`/api/admin/users/${uid}`, {
        method: "POST", body: JSON.stringify({ action: "reset_password", password: pw }),
      });
      adminMsg(`已重置 ${name} 的密码`, "ok");
    } else if (act === "delete") {
      if (!confirm(`彻底删除「${name}」及其全部主机、指令、审计？不可恢复。`)) return;
      await fetch(`/api/admin/users/${uid}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "delete" }),
      }).then(async (r) => {
        const d = await r.json().catch(() => ({}));
        if (!r.ok || d.ok === false) throw new Error(d.error || `HTTP ${r.status}`);
      });
      adminMsg(`已删除 ${name}`, "ok");
    }
    await adminLoad();
  } catch (e) {
    adminMsg(e.message, "err");
  }
}

async function adminSaveSettings() {
  const msg = $("#adminSetMsg");
  const say = (t, cls) => { msg.textContent = t; msg.className = "form-msg " + cls; };
  const payload = {
    allow_register: $("#setAllowRegister").checked,
    allow_guest: $("#setAllowGuest").checked,
  };
  try {
    const r = await api("/api/admin/settings", {
      method: "POST", body: JSON.stringify(payload),
    });
    say("设置已保存", "ok");
    adminState.settings = r.settings;
    state.engine = { ...(state.engine || {}), ...r.settings };
    applyAuthPolicy();
  } catch (e) {
    say(e.message, "err");
  }
}

/** 根据站点开关调整登录页：注册关了就隐藏注册入口。 */
function applyAuthPolicy() {
  const allowReg = state.engine && state.engine.allow_register !== false;
  const regTab = $('.auth-tabs button[data-tab="register"]');
  if (regTab) {
    regTab.classList.toggle("hidden", !allowReg);
    if (!allowReg && state.authMode === "register") setAuthMode("login");
  }
  const guestBtn = $("#btnGuest");
  if (guestBtn) guestBtn.classList.toggle("hidden", !(state.engine && state.engine.guest_enabled));
}

document.addEventListener("DOMContentLoaded", () => {
  bindUI();
  boot();
  setInterval(async () => {
    if (!state.user) return;
    try {
      const r = await api("/api/sessions");
      state.sessions = r.sessions;
      renderSessions();
    } catch (e) { /* ignore */ }
  }, 15000);
});
