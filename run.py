# -*- coding: utf-8 -*-
"""SSHPilot 启动入口。

    python run.py                       # 仅本机 http://127.0.0.1:8790
    python run.py --host 0.0.0.0        # 局域网可访问
    python run.py --host 0.0.0.0 --no-guest   # 强制注册/登录
    python run.py --port 9000 --no-browser

认证只有账号一层：游客可不登录直接用（主机仅存内存），
登录后解锁「保存主机 / 自定义指令 / 系统监控」并跨设备同步。

如果当前环境没有安装 paramiko，会自动尝试从项目内 vendor/ 目录加载，
vendor/ 下的依赖由 `python -m pip install --target vendor paramiko` 生成。
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(ROOT, "vendor")
DATA = os.environ.get("SSHPILOT_DATA", os.path.join(ROOT, "data"))

# 重定向到文件时也按行刷新，否则日志要等缓冲区满才可见
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(line_buffering=True, encoding="utf-8", errors="replace")
    except Exception:
        pass


def _setup_import_paths() -> str:
    """优先使用包内 vendor/（离线分发包），不可用时回退到系统已装依赖。

    注意：必须无条件把 ROOT 加进 sys.path。
    嵌入式 Python（python312._pth）是隔离模式，不会自动把脚本所在目录加进去，
    少这一步 `import sshpilot` 就会直接失败。
    """
    source = "system"
    if os.path.isdir(VENDOR):
        sys.path.insert(0, VENDOR)
        try:
            import paramiko  # noqa: F401
            source = "vendor"
        except Exception as exc:
            # 清掉可能已部分导入的模块，避免污染后续回退
            for name in [m for m in list(sys.modules) if m.split(".")[0] in
                         ("paramiko", "cryptography", "nacl", "bcrypt", "cffi",
                          "_cffi_backend")]:
                sys.modules.pop(name, None)
            try:
                sys.path.remove(VENDOR)
            except ValueError:
                pass
            source = f"system（内置依赖与本机 Python 不匹配：{type(exc).__name__}）"
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    return source


DEP_SOURCE = _setup_import_paths()


def main():
    ap = argparse.ArgumentParser(
        description="SSHPilot · Web SSH 控制台（浏览器连 SSH + 运维快捷指令）")
    ap.add_argument("--host", default=os.environ.get("SSHPILOT_HOST", "127.0.0.1"),
                    help="监听地址；局域网访问用 0.0.0.0")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("SSHPILOT_PORT", "8790")))
    ap.add_argument("--no-guest", action="store_true",
                    help="关闭游客模式，强制注册或登录后才能使用")
    ap.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = ap.parse_args()

    from sshpilot.server import serve

    if DEP_SOURCE != "vendor" and os.path.isdir(VENDOR):
        # 内置依赖存在但加载失败：要么 Python 版本/平台不符，要么内置目录损坏
        print(f"[依赖] {DEP_SOURCE}", flush=True)
        print("[依赖] 内置 vendor/ 用不了。请执行："
              "python -m pip install -r requirements.txt", flush=True)

    if not args.no_browser:
        threading.Timer(1.4, lambda: webbrowser.open(
            f"http://{web_host(args.host)}:{args.port}/")).start()

    serve(args.host, args.port, allow_guest=not args.no_guest)


def web_host(bind_host: str) -> str:
    """自动打开的浏览器一律走本机地址。"""
    if bind_host in ("0.0.0.0", "::", ""):
        return "127.0.0.1"
    return bind_host


if __name__ == "__main__":
    main()
