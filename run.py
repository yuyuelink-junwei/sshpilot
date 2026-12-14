# -*- coding: utf-8 -*-
"""SSHPilot 启动入口。

    python run.py                                  # 仅本机 http://127.0.0.1:8790
    python run.py --host 0.0.0.0                   # 内网访问，自动生成访问口令
    python run.py --host 0.0.0.0 --password mypass # 内网访问，指定口令
    python run.py --host 0.0.0.0 --no-auth         # 内网访问且不设口令（不推荐）
    python run.py --port 9000 --no-browser

如果当前环境没有安装 paramiko，会自动尝试从项目内 vendor/ 目录加载，
vendor/ 下的依赖由 `python -m pip install --target vendor paramiko` 生成。
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys
import threading
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(ROOT, "vendor")
DATA = os.environ.get("SSHPILOT_DATA", os.path.join(ROOT, "data"))
if os.path.isdir(VENDOR):
    sys.path.insert(0, VENDOR)
sys.path.insert(0, ROOT)

TOKEN_FILE = os.path.join(DATA, "access_token.txt")

# 重定向到文件时也按行刷新，否则日志要等缓冲区满才可见
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(line_buffering=True, encoding="utf-8", errors="replace")
    except Exception:
        pass


def _load_or_make_token() -> str:
    """复用上次生成的口令，避免每次重启都变。"""
    try:
        with open(TOKEN_FILE, encoding="utf-8") as fh:
            saved = fh.read().strip()
        if len(saved) >= 8:
            return saved
    except OSError:
        pass
    token = secrets.token_urlsafe(9)
    os.makedirs(DATA, exist_ok=True)
    with open(TOKEN_FILE, "w", encoding="utf-8") as fh:
        fh.write(token)
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass
    return token


def main():
    ap = argparse.ArgumentParser(
        description="SSHPilot · Web SSH 控制台（浏览器连 SSH + 运维快捷指令）")
    ap.add_argument("--host", default=os.environ.get("SSHPILOT_HOST", "127.0.0.1"),
                    help="监听地址；局域网访问用 0.0.0.0")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("SSHPILOT_PORT", "8790")))
    ap.add_argument("--password", default=os.environ.get("SSHPILOT_PASSWORD", ""),
                    help="访问口令（HTTP Basic，用户名任意）；不填且监听非回环时自动生成")
    ap.add_argument("--no-auth", action="store_true", help="关闭访问认证（内网暴露时不推荐）")
    ap.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = ap.parse_args()

    from sshpilot.server import serve

    loopback = args.host in ("127.0.0.1", "localhost", "::1")
    token = ""
    if not args.no_auth:
        if args.password:
            token = args.password
        elif not loopback:
            token = _load_or_make_token()

    if not args.no_browser:
        threading.Timer(1.4, lambda: webbrowser.open(
            f"http://{web_host(args.host)}:{args.port}")).start()

    serve(args.host, args.port, token)


def web_host(bind_host: str) -> str:
    """自动打开的浏览器一律走本机地址。"""
    if bind_host in ("0.0.0.0", "::", ""):
        return "127.0.0.1"
    return bind_host


if __name__ == "__main__":
    main()
