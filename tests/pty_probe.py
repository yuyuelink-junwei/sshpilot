# -*- coding: utf-8 -*-
"""PTY 与 Tab 补全诊断：直接连 SSH 验证窗口尺寸与 readline 行为。

    python tests/pty_probe.py [--host 127.0.0.1] [--port 22] [--user root]

会做三件事：
  1. 开 PTY 后执行 `stty size` / `tput cols`，确认真实窗口尺寸
  2. 连续两次 Tab，抓原始字节，看 readline 是否输出候选列表
  3. 打印原始字节的 repr，便于定位是哪类控制序列

账号密码从 sshpilot 主机库读取（与网页端一致）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "vendor"))

import paramiko  # noqa: E402

from sshpilot import crypto  # noqa: E402
from sshpilot.store import Store  # noqa: E402


def load_host(host_id: int | None):
    store = Store(os.path.join(ROOT, "data", "sshpilot.db"))
    hosts = store.list_hosts()
    if not hosts:
        raise SystemExit("主机库为空")
    host = next((h for h in hosts if h["id"] == host_id), hosts[0]) if host_id else hosts[0]
    secret = store.get_host_secret(host["id"])
    return host, secret


def connect(host, secret, cols=124, rows=28):
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs = dict(hostname=host["host"], port=host["port"], username=host["username"],
                  timeout=15, allow_agent=True, look_for_keys=False)
    if host["auth"] == "password":
        kwargs["password"] = secret["secret"]
    else:
        keyfile = os.path.expanduser(host["key_path"] or "~/.ssh/id_ed25519")
        kwargs["key_filename"] = keyfile
        if secret.get("passphrase"):
            kwargs["passphrase"] = secret["passphrase"]
    client.connect(**kwargs)
    chan = client.invoke_shell(term="xterm-256color", width=cols, height=rows)
    chan.settimeout(0.3)
    return client, chan


def drain(chan, seconds=2.0) -> str:
    buf = ""
    end = time.time() + seconds
    while time.time() < end:
        try:
            data = chan.recv(65536)
            if not data:
                break
            buf += data.decode("utf-8", "replace")
        except Exception:
            time.sleep(0.05)
    return buf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host-id", type=int, default=0)
    ap.add_argument("--cols", type=int, default=124)
    ap.add_argument("--rows", type=int, default=28)
    args = ap.parse_args()

    host, secret = load_host(args.host_id or None)
    print(f"连接 {host['username']}@{host['host']}:{host['port']}  请求尺寸 {args.cols}x{args.rows}")
    client, chan = connect(host, secret, args.cols, args.rows)
    try:
        time.sleep(2.5)
        drain(chan, 1.5)

        # ---- 1. 远端看到的窗口尺寸
        chan.send("stty size; echo COLS=$COLUMNS; echo TERM=$TERM; echo LINES=$LINES\r")
        out = drain(chan, 2.5)
        print("\n== stty size / 环境变量 ==")
        for line in out.replace("\r\n", "\n").split("\n"):
            line = line.strip("\r")
            if line and "stty" not in line:
                print("  " + line)

        # ---- 2. 多次 Tab 的原始字节
        cases = ["ls /u", "ls /us", "ec", "cd /etc/sys"]
        for prefix in cases:
            chan.send("\x15")           # Ctrl-U 清行
            drain(chan, 0.6)
            chan.send(prefix)
            drain(chan, 0.6)
            chan.send("\t")
            first = drain(chan, 1.4)
            chan.send("\t")
            second = drain(chan, 2.2)
            print(f"\n== {prefix!r} + Tab ==")
            print("  1st:", repr(first[:200]))
            print("  2nd:", repr(second[:500]))

        # ---- 3. 另一种多候选场景（命令前缀）
        chan.send("\x15")
        drain(chan, 0.5)
        chan.send("ec")
        drain(chan, 0.5)
        chan.send("\t\t")
        third = drain(chan, 2.0)
        print("\n== 命令前缀 'ec' + Tab Tab 原始字节 ==")
        print("  " + repr(third[:400]))

        # ---- 4. 检查 bash 版本与 completion 设置
        chan.send("\x15")
        chan.send("bash --version | head -1; bind -p 2>/dev/null | grep -i 'complete\\|possible' | head -5\r")
        out4 = drain(chan, 3.0)
        print("\n== bash / 补全绑定 ==")
        for line in out4.replace("\r\n", "\n").split("\n"):
            line = line.strip("\r")
            if line and not line.startswith("bash --version"):
                print("  " + line)
    finally:
        try:
            chan.close()
        except Exception:
            pass
        client.close()


if __name__ == "__main__":
    main()
