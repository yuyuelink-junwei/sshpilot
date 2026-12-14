# -*- coding: utf-8 -*-
"""SSH 会话池。

职责
----
* `connect()` 建立一条交互式 shell（PTY），按会话 id 缓存，供 WebSocket 双向转发
* `run()` 做一次性 exec（快捷指令默认走这里，输出完整回显）
* `sftp()` 提供文件浏览 / 上传 / 下载 / 删除 / 改名
* 所有操作写入审计日志

依赖 paramiko。若不可用，模块仍可导入，只是 connect 抛 SessionError，
Web 界面会提示「缺少 paramiko」。私钥支持内联内容与本地文件路径。
"""
from __future__ import annotations

import io
import os
import socket
import stat as statmod
import threading
import time
import uuid

try:  # paramiko 可选：缺失时给出可读错误而不是 ImportError 崩溃
    import paramiko
    PARAMIKO_OK = True
except Exception:  # pragma: no cover
    paramiko = None
    PARAMIKO_OK = False

CONNECT_TIMEOUT = 15
RUN_TIMEOUT = 120
_MAX_OUTPUT = 4 * 1024 * 1024


class SessionError(Exception):
    """连接/执行失败，带可展示的中文原因。"""


def _expand(path: str) -> str:
    return os.path.expanduser(os.path.expandvars(path or ""))


def build_client(host: dict, secret: dict) -> "paramiko.SSHClient":
    if not PARAMIKO_OK:
        raise SessionError("服务端缺少 paramiko，请先 pip install paramiko")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    kwargs = {
        "hostname": host["host"],
        "port": int(host["port"]),
        "username": host["username"],
        "timeout": CONNECT_TIMEOUT,
        "banner_timeout": CONNECT_TIMEOUT,
        "auth_timeout": CONNECT_TIMEOUT,
        "allow_agent": True,
        "look_for_keys": False,
    }

    auth = host.get("auth") or "password"
    if auth == "password":
        kwargs["password"] = secret.get("secret") or ""
    else:
        key_text = (secret.get("secret") or "").strip()
        key_path = _expand(host.get("key_path") or "")
        passphrase = secret.get("passphrase") or None
        pkey = None
        errors = []
        loaders = []
        if key_text.startswith("-----BEGIN"):
            loaders.append(("内联私钥", lambda: _load_key(key_text, passphrase)))
        if key_path:
            loaders.append((key_path, lambda: _load_key_file(key_path, passphrase)))
        default_key = os.path.join(_expand("~/.ssh"), "id_ed25519")
        if os.path.isfile(default_key):
            loaders.append((default_key, lambda: _load_key_file(default_key, passphrase)))
        for label, fn in loaders:
            try:
                pkey = fn()
                break
            except Exception as exc:  # 继续尝试下一个来源
                errors.append(f"{label}: {exc}")
        if pkey is None:
            detail = "；".join(errors) or "未提供私钥"
            raise SessionError(f"私钥加载失败（{detail}）")
        kwargs["pkey"] = pkey

    try:
        client.connect(**kwargs)
    except paramiko.AuthenticationException as exc:
        client.close()
        raise SessionError(f"认证失败：用户名 / 密码 / 私钥不匹配（{exc}）") from exc
    except paramiko.BadHostKeyException as exc:
        client.close()
        raise SessionError(f"主机指纹校验失败：{exc}") from exc
    except paramiko.SSHException as exc:
        client.close()
        msg = str(exc)
        if "banner" in msg.lower():
            raise SessionError(
                f"对方不是 SSH 服务或握手中断（{host['host']}:{host['port']}）：{msg}") from exc
        raise SessionError(f"SSH 协议错误：{msg}") from exc
    except (socket.timeout, TimeoutError) as exc:
        client.close()
        raise SessionError(f"连接超时（{host['host']}:{host['port']}）") from exc
    except socket.gaierror as exc:
        client.close()
        raise SessionError(f"域名解析失败：{host['host']}（{exc}）") from exc
    except (ConnectionRefusedError, OSError) as exc:
        client.close()
        raise SessionError(f"无法连接 {host['host']}:{host['port']}（{exc}）") from exc
    return client


def _load_key(text: str, passphrase):
    key_classes = [paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey]
    last = None
    for cls in key_classes:
        try:
            return cls.from_private_key(io.StringIO(text), password=passphrase)
        except Exception as exc:
            last = exc
    raise SessionError(f"无法识别私钥格式：{last}")


def _load_key_file(path: str, passphrase):
    key_classes = [paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey]
    last = None
    for cls in key_classes:
        try:
            return cls.from_private_key_file(path, password=passphrase)
        except Exception as exc:
            last = exc
    raise SessionError(f"读取私钥 {path} 失败：{last}")


class Session:
    """一条交互式会话：SSHClient + channel(PTY)。"""

    def __init__(self, sid: str, uid: int, host: dict, client, chan):
        self.id = sid
        self.uid = uid
        self.host = host
        self.client = client
        self.chan = chan
        self.created = time.time()
        self.last_active = time.time()
        self.closed = False
        self.lock = threading.Lock()

    def alive(self) -> bool:
        return not self.closed and self.chan is not None and not self.chan.closed

    def send(self, data: str):
        if not self.alive():
            raise SessionError("会话已关闭")
        with self.lock:
            self.chan.sendall(data.encode("utf-8", "replace"))
            self.last_active = time.time()

    def resize(self, cols: int, rows: int):
        if self.alive():
            try:
                self.chan.resize_pty(width=max(20, int(cols)), height=max(5, int(rows)))
            except Exception:
                pass

    def close(self):
        self.closed = True
        for obj in (self.chan, self.client):
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass


class SessionPool:
    def __init__(self, store):
        self.store = store
        self.sessions: dict[str, Session] = {}
        self.lock = threading.RLock()

    # ------------------------------------------------------ 交互式
    def _secret_of(self, uid: int, host: dict) -> dict:
        """取连接凭据。

        正式账号的主机凭据加密存库；游客的临时主机只活在内存里，
        明文凭据直接挂在 host["_secret"] 上，不落库、退出即清。
        """
        if host.get("_secret") is not None or host.get("_passphrase") is not None:
            return {"secret": host.get("_secret") or "",
                    "passphrase": host.get("_passphrase") or ""}
        return self.store.get_host_secret(uid, host["id"])

    def open(self, uid: int, host: dict, cols=120, rows=32) -> Session:
        secret = self._secret_of(uid, host)
        client = build_client(host, secret)
        try:
            chan = client.invoke_shell(
                term="xterm-256color",
                width=max(20, int(cols)), height=max(5, int(rows)))
            # 必须有非零超时：0 会让 recv() 立刻抛 BlockingIOError，
            # 读取线程误判为会话结束。用 0.2s 轮询既能及时响应关闭，
            # 又不会在空闲时自旋。
            chan.settimeout(0.2)
        except Exception as exc:
            client.close()
            raise SessionError(f"打开交互式 Shell 失败：{exc}") from exc
        sid = uuid.uuid4().hex
        sess = Session(sid, uid, host, client, chan)
        with self.lock:
            self.sessions[sid] = sess
        self.store.touch_host(host["id"])
        self.store.add_audit(uid, host["id"],
                             f"{host['username']}@{host['host']}:{host['port']}",
                             "connect", f"会话 {sid[:8]}")
        return sess

    def get(self, sid: str) -> Session | None:
        with self.lock:
            return self.sessions.get(sid)

    def close(self, sid: str, reason: str = "用户断开"):
        with self.lock:
            sess = self.sessions.pop(sid, None)
        if sess:
            sess.close()
            self.store.add_audit(sess.uid, sess.host["id"], sess.host["host"],
                                 "disconnect", reason)

    def close_all(self):
        for sid in list(self.sessions):
            self.close(sid, "服务停止")

    def describe(self, uid: int | None = None) -> list[dict]:
        """列出活动会话。传 uid 时只返回该账号自己的会话。"""
        with self.lock:
            out = []
            for s in self.sessions.values():
                if uid is not None and getattr(s, "uid", None) != uid:
                    continue
                out.append({"id": s.id, "host": s.host["name"],
                            "target": f"{s.host['username']}@{s.host['host']}",
                            "created": int(s.created), "alive": s.alive()})
            return out

    def owned_by(self, sid: str, uid: int) -> bool:
        with self.lock:
            s = self.sessions.get(sid)
            return bool(s) and getattr(s, "uid", None) == uid

    # ------------------------------------------------------ 一次性执行
    def run(self, uid: int, host: dict, command: str, timeout: int = RUN_TIMEOUT,
            allow_write: bool = True) -> dict:
        if not (command or "").strip():
            raise ValueError("命令为空")
        if not allow_write:
            raise PermissionError("当前为只读模式，已拦截命令执行")
        secret = self._secret_of(uid, host)
        client = build_client(host, secret)
        started = time.time()
        try:
            stdin, stdout, stderr = client.exec_command(command, timeout=timeout, get_pty=False)
            try:
                out = stdout.read().decode("utf-8", "replace")
            except Exception as exc:
                out = f"[读取 stdout 失败: {exc}]"
            try:
                err = stderr.read().decode("utf-8", "replace")
            except Exception as exc:
                err = f"[读取 stderr 失败: {exc}]"
            code = stdout.channel.recv_exit_status()
        except socket.timeout as exc:
            raise SessionError(f"命令执行超时（>{timeout}s）") from exc
        finally:
            client.close()

        truncated = False
        if len(out) > _MAX_OUTPUT:
            out = out[:_MAX_OUTPUT] + "\n...[输出被截断]"
            truncated = True
        if len(err) > _MAX_OUTPUT // 4:
            err = err[:_MAX_OUTPUT // 4] + "\n...[错误输出被截断]"
            truncated = True

        elapsed = round(time.time() - started, 2)
        self.store.touch_host(host["id"])
        self.store.add_audit(uid, host["id"], f"{host['username']}@{host['host']}",
                             "exec", f"[{code}] {command[:400]}", ok=code == 0)
        return {"stdout": out, "stderr": err, "code": code,
                "elapsed": elapsed, "truncated": truncated}

    # ------------------------------------------------------ SFTP
    def _sftp(self, uid: int, host: dict):
        secret = self._secret_of(uid, host)
        client = build_client(host, secret)
        try:
            sftp = client.open_sftp()
        except Exception as exc:
            client.close()
            raise SessionError(f"打开 SFTP 失败（服务端可能未启用 sftp 子系统）：{exc}") from exc
        self.store.touch_host(host["id"])
        return client, sftp

    def listdir(self, uid: int, host: dict, path: str = ".") -> dict:
        client, sftp = self._sftp(uid, host)
        try:
            path = path or "."
            try:
                attrs = sftp.listdir_attr(path)
            except IOError as exc:
                raise SessionError(f"无法列出 {path}：{exc}") from exc
            parent = os.path.dirname(path.rstrip("/")) or "/"
            if path in ("/", "."):
                parent = "/" if path == "/" else "."
            items = []
            for a in attrs:
                is_dir = statmod.S_ISDIR(a.st_mode or 0)
                is_link = statmod.S_ISLNK(a.st_mode or 0)
                items.append({
                    "name": a.filename,
                    "path": (path.rstrip("/") + "/" + a.filename) if path != "/" else "/" + a.filename,
                    "dir": is_dir, "link": is_link,
                    "size": a.st_size or 0,
                    "mtime": int(a.st_mtime or 0),
                    "mode": statmod.filemode(a.st_mode or 0),
                })
            items.sort(key=lambda x: (not x["dir"], x["name"].lower()))
            self.store.add_audit(uid, host["id"], host["host"], "list", path)
            return {"path": path, "parent": parent, "items": items,
                    "sftp_ok": True, "error": ""}
        finally:
            try:
                sftp.close()
            except Exception:
                pass
            client.close()

    def read_file(self, uid: int, host: dict, path: str,
                  limit: int = 2 * 1024 * 1024) -> bytes:
        client, sftp = self._sftp(uid, host)
        try:
            with sftp.open(path, "rb") as fh:
                fh.prefetch()
                data = fh.read(limit)
            self.store.add_audit(uid, host["id"], host["host"], "download", path)
            return data
        except IOError as exc:
            raise SessionError(f"读取 {path} 失败：{exc}") from exc
        finally:
            try:
                sftp.close()
            except Exception:
                pass
            client.close()

    def write_file(self, uid: int, host: dict, path: str, data: bytes):
        client, sftp = self._sftp(uid, host)
        try:
            with sftp.open(path, "wb") as fh:
                fh.write(data)
            self.store.add_audit(uid, host["id"], host["host"], "upload",
                                 f"{path} ({len(data)} B)")
            return len(data)
        except IOError as exc:
            raise SessionError(f"写入 {path} 失败：{exc}") from exc
        finally:
            try:
                sftp.close()
            except Exception:
                pass
            client.close()

    def mutate(self, uid: int, host: dict, action: str, path: str, target: str = ""):
        client, sftp = self._sftp(uid, host)
        try:
            if action == "mkdir":
                sftp.mkdir(path)
            elif action == "rmdir":
                sftp.rmdir(path)
            elif action == "delete":
                sftp.remove(path)
            elif action == "rename":
                sftp.rename(path, target)
            else:
                raise SessionError(f"未知操作 {action}")
            self.store.add_audit(uid, host["id"], host["host"], action,
                                 f"{path}{(' -> ' + target) if target else ''}")
            return True
        except IOError as exc:
            raise SessionError(f"{action} {path} 失败：{exc}") from exc
        finally:
            try:
                sftp.close()
            except Exception:
                pass
            client.close()


def probe(host: dict, secret: dict) -> dict:
    """不建会话，只验证能否连上并取一次 banner。"""
    client = build_client(host, secret)
    try:
        transport = client.get_transport()
        banner = transport.remote_version if transport else ""
        return {"ok": True, "banner": banner}
    finally:
        client.close()
