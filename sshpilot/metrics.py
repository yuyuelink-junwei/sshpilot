# -*- coding: utf-8 -*-
"""远端资源监控采集。

一次 SSH exec 取回全部原始数据（CPU / 内存 / 交换 / 网络 / 磁盘 / 负载 / 进程），
在服务端解析并计算速率。

为什么在服务端算差值
--------------------
CPU 使用率和网络速率都是「两次采样之间的变化量」，单次快照算不出来。
这里按 host_id 缓存上一次的 jiffies 与网卡字节数，两次调用相减即可。
第一次调用只会返回 0，属于正常现象。
"""
from __future__ import annotations

import re
import threading
import time

# 分段标记：远端输出里用 @XXX 行切块，避免依赖固定行号
_CMD = r"""
echo "@STAT"; head -n 1 /proc/stat 2>/dev/null
echo "@UPTIME"; cat /proc/uptime 2>/dev/null
echo "@LOAD"; cat /proc/loadavg 2>/dev/null
echo "@NPROC"; (nproc 2>/dev/null || grep -c ^processor /proc/cpuinfo 2>/dev/null)
echo "@MEM"; grep -E '^(MemTotal|MemFree|MemAvailable|Buffers|Cached|SReclaimable)' /proc/meminfo 2>/dev/null
echo "@SWAP"; grep -E '^(SwapTotal|SwapFree)' /proc/meminfo 2>/dev/null
echo "@NET"; cat /proc/net/dev 2>/dev/null
echo "@DISK"; df -P -k 2>/dev/null | tail -n +2
echo "@TOP"; ps -eo pcpu,pmem,comm --sort=-pcpu 2>/dev/null | head -n 7
echo "@HOSTN"; hostname 2>/dev/null
echo "@END"
"""

_lock = threading.Lock()
_prev: dict[int, dict] = {}


def _num(text: str, default=0.0) -> float:
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def _sections(raw: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    cur = None
    for line in raw.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        m = re.fullmatch(r"@([A-Z]+)", s)
        if m:
            cur = m.group(1)
            out.setdefault(cur, [])
            continue
        if cur and s:
            out[cur].append(s)
    return out


def _kv_lines(lines: list[str]) -> dict[str, float]:
    """`MemTotal:  16384000 kB` -> {'MemTotal': 16384000}（单位 kB）"""
    out = {}
    for line in lines:
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        out[k.strip()] = _num(v.strip().split()[0] if v.strip() else 0)
    return out


def parse(raw: str, host_id: int, now: float | None = None) -> dict:
    """解析一次采样，并结合上次采样算出 CPU% 与网络速率。"""
    now = now if now is not None else time.time()
    sec = _sections(raw)

    # ---- CPU
    cpu_pct = None
    cpu_detail = None
    stat = sec.get("STAT") or []
    if stat and stat[0].startswith("cpu"):
        parts = [_num(x) for x in stat[0].split()[1:]]
        if len(parts) >= 4:
            user, nice, system, idle = parts[0], parts[1], parts[2], parts[3]
            iowait = parts[4] if len(parts) > 4 else 0.0
            irq = parts[5] if len(parts) > 5 else 0.0
            softirq = parts[6] if len(parts) > 6 else 0.0
            steal = parts[7] if len(parts) > 7 else 0.0
            total = user + nice + system + idle + iowait + irq + softirq + steal
            idle_all = idle + iowait
            with _lock:
                prev = _prev.get(host_id)
                if prev and total > prev["total"]:
                    d_total = total - prev["total"]
                    d_idle = idle_all - prev["idle"]
                    if d_total > 0:
                        cpu_pct = max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0))
                        cpu_detail = {
                            "user": round((user - prev["user"]) / d_total * 100, 1),
                            "system": round((system - prev["system"]) / d_total * 100, 1),
                            "iowait": round((iowait - prev["iowait"]) / d_total * 100, 1),
                            "steal": round((steal - prev["steal"]) / d_total * 100, 1),
                        }

    # ---- 内存
    mem = _kv_lines(sec.get("MEM") or [])
    swap = _kv_lines(sec.get("SWAP") or [])
    mem_total = mem.get("MemTotal", 0)
    mem_avail = mem.get("MemAvailable")
    if not mem_avail:
        mem_avail = (mem.get("MemFree", 0) + mem.get("Buffers", 0)
                     + mem.get("Cached", 0) + mem.get("SReclaimable", 0))
    mem_used = max(0.0, mem_total - mem_avail)

    # ---- 网络（排除 lo）
    rx_total = tx_total = 0.0
    ifaces = []
    for line in sec.get("NET") or []:
        if ":" not in line:
            continue
        name, _, rest = line.partition(":")
        name = name.strip()
        fields = rest.split()
        if name == "lo" or len(fields) < 9:
            continue
        rx = _num(fields[0])
        tx = _num(fields[8])
        rx_total += rx
        tx_total += tx
        ifaces.append({"name": name, "rx": rx, "tx": tx})

    net = {"rx_bps": 0.0, "tx_bps": 0.0}
    with _lock:
        prev = _prev.get(host_id)
        if prev and now > prev["ts"]:
            dt = now - prev["ts"]
            net["rx_bps"] = max(0.0, (rx_total - prev["rx"]) / dt)
            net["tx_bps"] = max(0.0, (tx_total - prev["tx"]) / dt)

    # ---- 磁盘
    disks = []
    for line in sec.get("DISK") or []:
        parts = line.split()
        if len(parts) < 6:
            continue
        fs, total_kb, used_kb, avail_kb = parts[0], parts[1], parts[2], parts[3]
        mount = " ".join(parts[5:])
        # 跳过虚拟文件系统
        if fs.startswith(("tmpfs", "devtmpfs", "overlay", "shm", "none")):
            continue
        total_kb = _num(total_kb)
        used_kb = _num(used_kb)
        if total_kb <= 0:
            continue
        disks.append({
            "fs": fs, "mount": mount,
            "total": int(total_kb * 1024), "used": int(used_kb * 1024),
            "avail": int(_num(avail_kb) * 1024),
            "pct": round(used_kb / total_kb * 100, 1),
        })
    # 同一挂载点去重，优先保留根分区
    seen = set()
    uniq = []
    for d in sorted(disks, key=lambda x: (x["mount"] != "/", x["mount"])):
        if d["mount"] in seen:
            continue
        seen.add(d["mount"])
        uniq.append(d)
    disks = uniq[:6]

    # ---- 负载 / 进程 / 运行时长
    load = [float(x) for x in (sec.get("LOAD") or ["0 0 0"])[0].split()[:3]] \
        if sec.get("LOAD") else [0.0, 0.0, 0.0]
    while len(load) < 3:
        load.append(0.0)
    cores = int(_num((sec.get("NPROC") or ["0"])[0], 0)) or 1
    uptime = _num((sec.get("UPTIME") or ["0"])[0].split()[0]) if sec.get("UPTIME") else 0.0

    top = []
    for line in (sec.get("TOP") or [])[1:]:
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        top.append({"cpu": _num(parts[0]), "mem": _num(parts[1]),
                    "name": parts[2].strip()[:40]})

    hostname = (sec.get("HOSTN") or [""])[0]

    # ---- 保存本次样本供下次算差值
    if stat and stat[0].startswith("cpu"):
        with _lock:
            _prev[host_id] = {
                "ts": now, "total": total, "idle": idle_all, "user": user,
                "system": system, "iowait": iowait, "steal": steal,
                "rx": rx_total, "tx": tx_total,
            }

    return {
        "ok": True,
        "at": int(now),
        "hostname": hostname,
        "cpu": {
            "pct": round(cpu_pct, 1) if cpu_pct is not None else None,
            "cores": cores,
            "detail": cpu_detail,
        },
        "load": [round(x, 2) for x in load],
        "uptime": int(uptime),
        "mem": {
            "total": int(mem_total * 1024), "used": int(mem_used * 1024),
            "avail": int(mem_avail * 1024),
            "pct": round(mem_used / mem_total * 100, 1) if mem_total else 0.0,
        },
        "swap": {
            "total": int(swap.get("SwapTotal", 0) * 1024),
            "free": int(swap.get("SwapFree", 0) * 1024),
            "pct": round((swap.get("SwapTotal", 0) - swap.get("SwapFree", 0))
                         / swap["SwapTotal"] * 100, 1) if swap.get("SwapTotal") else 0.0,
        },
        "net": {
            "rx_bps": round(net["rx_bps"]), "tx_bps": round(net["tx_bps"]),
            "ifaces": [i["name"] for i in ifaces],
        },
        "disks": disks,
        "top": top,
        "unsupported": not stat or not mem_total,
    }


def command() -> str:
    return _CMD


def collect(pool, uid: int, host: dict, timeout: int = 20) -> dict:
    """执行一次采集。"""
    result = pool.run(uid, host, _CMD, timeout=timeout)
    raw = result.get("stdout") or ""
    if not raw.strip():
        return {"ok": False, "error": result.get("stderr") or "远端没有返回数据"}
    data = parse(raw, host["id"])
    if data.get("unsupported"):
        return {"ok": False, "unsupported": True,
                "error": "该主机不是 Linux（或无法读取 /proc），暂不支持资源采集"}
    return data


def reset(host_id: int | None = None):
    with _lock:
        if host_id is None:
            _prev.clear()
        else:
            _prev.pop(host_id, None)
