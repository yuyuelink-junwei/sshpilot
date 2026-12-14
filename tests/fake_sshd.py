# -*- coding: utf-8 -*-
"""本地测试用 SSH 服务（paramiko ServerInterface）。

用途：没有真实主机时，验证 SSHPilot 的连接 / 终端 / exec / SFTP 全链路。

    python tests/fake_sshd.py --port 2222 --user demo --password demo1234 --root ./sandbox

支持：
  * password 认证（publickey 也放行，便于测私钥流程）
  * shell 交互（回显 + 简单内置命令）
  * exec 单次命令（交给系统 shell 执行，工作目录为 --root）
  * sftp 子系统（沙箱目录内读写）

默认账号 demo/demo1234，端口 2222。
"""
from __future__ import annotations

import argparse
import os
import posixpath
import socket
import stat as statmod
import subprocess
import sys
import threading
import time

VENDOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor")
if os.path.isdir(VENDOR):
    sys.path.insert(0, VENDOR)

import paramiko  # noqa: E402
from paramiko import SFTPAttributes, SFTPHandle, SFTPServer, SFTPServerInterface  # noqa: E402


# ============================================================ 认证 / 通道
class Server(paramiko.ServerInterface):
    def __init__(self, user: str, password: str):
        self.user = user
        self.password = password
        self.event = threading.Event()
        self.mode = ""          # shell | exec | sftp
        self.command = ""

    def check_auth_password(self, username, password):
        return (paramiko.AUTH_SUCCESSFUL
                if username == self.user and password == self.password
                else paramiko.AUTH_FAILED)

    def check_auth_publickey(self, username, key):
        # 测试夹具：放行任何公钥，只校验用户名
        return (paramiko.AUTH_SUCCESSFUL if username == self.user
                else paramiko.AUTH_FAILED)

    def get_allowed_auths(self, username):
        return "password,publickey"

    def check_channel_request(self, kind, chanid):
        return (paramiko.OPEN_SUCCEEDED if kind == "session"
                else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED)

    def check_channel_pty_request(self, channel, term, width, height,
                                  pixelwidth, pixelheight, modes):
        return True

    def check_channel_shell_request(self, channel):
        self.mode = "shell"
        self.event.set()
        return True

    def check_channel_exec_request(self, channel, command):
        self.mode = "exec"
        self.command = command.decode("utf-8", "replace")
        self.event.set()
        return True

    def check_channel_subsystem_request(self, channel, name):
        if name == "sftp":
            # 必须交给父类，由它从 subsystem_table 里取出并启动 SFTP 处理线程；
            # 直接返回 True 只会应答成功却没人处理数据，客户端就会报 Garbage packet。
            ok = super().check_channel_subsystem_request(channel, name)
            if ok:
                self.mode = "sftp"
                self.event.set()
            return ok
        return super().check_channel_subsystem_request(channel, name)


# ============================================================ SFTP
class Handle(SFTPHandle):
    """把打开的 Python 文件对象挂到 paramiko 的句柄上。"""

    def stat(self):
        try:
            return SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)

    def chattr(self, attr):
        try:
            SFTPServer.set_file_attr(self.filename, attr)
            return paramiko.SFTP_OK
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)


class SFTP(SFTPServerInterface):
    ROOT = "."

    # ---- 路径
    def _real(self, path: str) -> str:
        p = (path or "/").replace("\\", "/")
        rel = posixpath.normpath("/" + p).lstrip("/")
        full = os.path.abspath(os.path.join(self.ROOT, rel))
        root = os.path.abspath(self.ROOT)
        if full != root and not full.startswith(root + os.sep):
            raise OSError(13, "path outside sandbox")
        return full

    def canonicalize(self, path):
        p = (path or "/").replace("\\", "/")
        return posixpath.normpath("/" + p)

    def _rel(self, path):
        return self.canonicalize(path)

    # ---- 目录
    def list_folder(self, path):
        try:
            real = self._real(path)
            out = []
            for name in sorted(os.listdir(real)):
                attr = SFTPAttributes.from_stat(os.stat(os.path.join(real, name)))
                attr.filename = name
                out.append(attr)
            return out
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)

    def stat(self, path):
        try:
            return SFTPAttributes.from_stat(os.stat(self._real(path)))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)

    def lstat(self, path):
        try:
            return SFTPAttributes.from_stat(os.lstat(self._real(path)))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)

    # ---- 文件
    def open(self, path, flags, attr):
        try:
            real = self._real(path)
            binary = getattr(os, "O_BINARY", 0)
            mode = 0o666
            if attr is not None and attr.st_mode:
                mode = attr.st_mode
            fd = os.open(real, flags | binary, mode)
            fobj = os.fdopen(fd, "r+b" if flags & (os.O_RDWR | os.O_CREAT | os.O_APPEND) else "rb")
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        handle = Handle(flags)
        handle.filename = real
        handle.readfile = fobj
        handle.writefile = fobj
        return handle

    def remove(self, path):
        try:
            os.remove(self._real(path))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return paramiko.SFTP_OK

    def rename(self, oldpath, newpath):
        try:
            os.rename(self._real(oldpath), self._real(newpath))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return paramiko.SFTP_OK

    def mkdir(self, path, attr):
        try:
            os.mkdir(self._real(path))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return paramiko.SFTP_OK

    def rmdir(self, path):
        try:
            os.rmdir(self._real(path))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return paramiko.SFTP_OK

    def chattr(self, path, attr):
        try:
            SFTPServer.set_file_attr(self._real(path), attr)
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return paramiko.SFTP_OK

    def symlink(self, source, dest):
        return paramiko.SFTP_OP_UNSUPPORTED

    def readlink(self, path):
        return paramiko.SFTP_OP_UNSUPPORTED


# ============================================================ 会话处理
BANNER = "\r\nSSHPilot test sshd · 输入 help 查看示例\r\n"


def run_command(cmd: str, root: str) -> bytes:
    """在沙箱目录里用系统 shell 执行命令。"""
    shell = os.environ.get("COMSPEC", "cmd.exe")
    try:
        proc = subprocess.run([shell, "/c", cmd] if os.name == "nt" else ["/bin/sh", "-c", cmd],
                              cwd=root, capture_output=True, timeout=30)
        return proc.stdout + proc.stderr
    except subprocess.TimeoutExpired:
        return b"[timeout]\n"
    except Exception as exc:  # pragma: no cover
        return f"[exec error: {exc}]\n".encode()


def handle_client(conn, key, user, password, root):
    transport = paramiko.Transport(conn)
    transport.add_server_key(key)
    # 注意：不要向子系统处理器传 kwargs —— paramiko 5.x 的
    # SFTPServerInterface.__init__ 会把多余参数透传给 object.__init__ 而报错。
    # 沙箱根目录通过类属性 SFTP.ROOT 传入。
    transport.set_subsystem_handler("sftp", SFTPServer, SFTP)
    server = Server(user, password)
    try:
        transport.start_server(server=server)
        chan = transport.accept(20)
        if chan is None:
            return
        server.event.wait(10)

        if server.mode == "exec":
            out = run_command(server.command, root)
            chan.sendall(out)
            chan.send_exit_status(0)
            chan.close()
            return

        if server.mode == "sftp":
            # 交给 set_subsystem_handler 启动的 SFTP 服务线程，这里等它结束
            while transport.is_active() and not chan.closed:
                time.sleep(0.1)
            return

        # shell 模式
        chan.sendall(BANNER)
        chan.sendall(b"$ ")
        buf = ""
        while True:
            data = chan.recv(4096)
            if not data:
                break
            text = data.decode("utf-8", "replace")
            for ch in text:
                if ch in "\r\n":
                    line = buf.strip()
                    buf = ""
                    chan.sendall(b"\r\n")
                    if line in ("exit", "logout", "quit"):
                        chan.sendall(b"bye\r\n")
                        chan.close()
                        return
                    if line == "help":
                        chan.sendall(b"help: echo / whoami / pwd / uname / exit\r\n$ ")
                    elif line:
                        chan.sendall(run_command(line, root).replace(b"\n", b"\r\n") + b"$ ")
                    else:
                        chan.sendall(b"$ ")
                elif ch in ("\x7f", "\b"):
                    if buf:
                        buf = buf[:-1]
                        chan.sendall(b"\b \b")
                elif ch == "\x03":
                    buf = ""
                    chan.sendall(b"^C\r\n$ ")
                elif ch >= " ":
                    buf += ch
                    chan.sendall(ch.encode("utf-8"))
    except Exception:
        pass
    finally:
        try:
            transport.close()
        except Exception:
            pass
        try:
            conn.close()
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=2222)
    ap.add_argument("--user", default="demo")
    ap.add_argument("--password", default="demo1234")
    ap.add_argument("--root", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "sandbox"))
    args = ap.parse_args()

    os.makedirs(args.root, exist_ok=True)
    seed = os.path.join(args.root, "hello.txt")
    if not os.path.isfile(seed):
        with open(seed, "w", encoding="utf-8") as fh:
            fh.write("SSHPilot SFTP 测试文件\n")

    key = paramiko.RSAKey.generate(2048)
    SFTP.ROOT = args.root
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", args.port))
    sock.listen(20)
    print(f"fake sshd 127.0.0.1:{args.port}  账号 {args.user}/{args.password}  root={args.root}",
          flush=True)
    try:
        while True:
            conn, _ = sock.accept()
            threading.Thread(target=handle_client,
                             args=(conn, key, args.user, args.password, args.root),
                             daemon=True).start()
    except KeyboardInterrupt:
        print("\n停止")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
