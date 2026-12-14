# -*- coding: utf-8 -*-
"""验证局域网地址上的 WebSocket 终端 + 认证。

    python tests/lan_check.py                 # 自动取本机第一个内网 IPv4
    python tests/lan_check.py 10.0.1.29
"""
from __future__ import annotations

import json
import os
import socket
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
sys.path.insert(0, ROOT)

from smoke import WS, _token, http_login  # noqa: E402
import urllib.request  # noqa: E402

PORT = int(os.environ.get("SSHPILOT_PORT", "8790"))


def lan_ips() -> list[str]:
    try:
        from sshpilot.server import lan_addresses
        return lan_addresses()
    except Exception:
        return []


COOKIE = ""


def get(url: str, cookie: str = "") -> int:
    try:
        headers = {"Cookie": cookie} if cookie else {}
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:  # noqa: BLE001
        print(f"    连接失败: {e}")
        return 0


def main():
    ip = sys.argv[1] if len(sys.argv) > 1 else (lan_ips() or ["127.0.0.1"])[0]
    port = int(sys.argv[2]) if len(sys.argv) > 2 else PORT
    token = _token()
    base = f"http://{ip}:{port}"
    cookie = http_login(base, token)
    print(f"目标: {base}   口令: {'已设置' if token else '无'}"
          f"   登录: {'✔' if cookie else '✘'}")

    code = get(f"{base}/api/state")
    print(f"  无凭据 /api/state            -> {code}  {'✔ 401' if code == 401 else '✘ 期望 401'}")
    code = get(f"{base}/api/state", cookie)
    print(f"  登录后 /api/state            -> {code}  {'✔' if code == 200 else '✘'}")
    code = get(f"{base}/" + (f"?token={token}" if token else ""))
    print(f"  页面 /                       -> {code}  {'✔' if code == 200 else '✘'}")

    # 找一个演示主机
    with urllib.request.urlopen(
            urllib.request.Request(f"{base}/api/state", headers={"Cookie": cookie}),
            timeout=8) as r:
        st = json.load(r)
    host = (next((h for h in st["hosts"] if h["host"] == "127.0.0.1"), None)
            or (st["hosts"][0] if st["hosts"] else None))
    if host is None:
        print("  [跳过] 主机表为空，无法测终端")
        return

    # 无凭据的 WS 应被拒
    try:
        w = WS(f"ws://{ip}:{port}/ws/term?host_id={host['id']}&cols=80&rows=24")
        print(f"  无凭据 WS 握手               -> {w.status}  "
              f"{'✔ 被拒' if w.status != 101 else '✘ 不该成功'}")
        w.sock.close()
    except Exception as e:  # noqa: BLE001
        print(f"  无凭据 WS 握手               -> 异常（也算被拒）: {e}")

    # 带 ?token= 的 WS 应可用
    w = WS(f"ws://{ip}:{port}/ws/term?host_id={host['id']}&cols=100&rows=30",
           timeout=30, cookie=cookie)
    print(f"  带口令 WS 握手               -> {w.status}  "
          f"{'✔ 101' if w.status == 101 else '✘'}")
    if w.status == 101:
        # 不依赖提示符字符（root 用 #，普通用户用 $）
        w.send({"t": "in", "d": "echo lan-check-$((20+22))\r"})
        out = w.read_until("lan-check-42", max_frames=120)
        print(f"  终端回显 lan-check-42        -> {'✔' if 'lan-check-42' in out else '✘'}")
    w.close()


if __name__ == "__main__":
    main()
