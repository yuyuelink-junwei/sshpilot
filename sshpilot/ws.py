# -*- coding: utf-8 -*-
"""极简 WebSocket 服务端（RFC 6455，仅服务端必需的部分）。

* 握手：Sec-WebSocket-Accept = base64(sha1(key + GUID))
* 帧：支持文本/二进制/分片/心跳，客户端帧必须带掩码
* 单连接一个读线程 + 一个写锁，够支撑终端转发
"""
from __future__ import annotations

import base64
import hashlib
import struct
import threading

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_CONT, OP_TEXT, OP_BIN = 0x0, 0x1, 0x2
OP_CLOSE, OP_PING, OP_PONG = 0x8, 0x9, 0xA

MAX_FRAME = 8 * 1024 * 1024


class WSError(Exception):
    pass


def accept_key(key: str) -> str:
    raw = hashlib.sha1((key + GUID).encode("ascii")).digest()
    return base64.b64encode(raw).decode("ascii")


def handshake_headers(environ_headers: dict, key: str) -> list[tuple[str, str]]:
    return [
        ("Upgrade", "websocket"),
        ("Connection", "Upgrade"),
        ("Sec-WebSocket-Accept", accept_key(key)),
    ]


def encode_frame(payload: bytes, opcode: int = OP_TEXT, mask: bool = False) -> bytes:
    header = bytearray()
    header.append(0x80 | opcode)
    length = len(payload)
    mask_bit = 0x80 if mask else 0
    if length < 126:
        header.append(mask_bit | length)
    elif length < 65536:
        header.append(mask_bit | 126)
        header += struct.pack(">H", length)
    else:
        header.append(mask_bit | 127)
        header += struct.pack(">Q", length)
    if mask:
        mkey = b"\x00\x00\x00\x00"
        return bytes(header) + mkey + payload
    return bytes(header) + payload


def send_text(sock, text: str, lock: threading.Lock | None = None):
    data = encode_frame(text.encode("utf-8"), OP_TEXT)
    if lock:
        with lock:
            sock.sendall(data)
    else:
        sock.sendall(data)


def send_close(sock, code: int = 1000, reason: str = ""):
    payload = struct.pack(">H", code) + reason.encode("utf-8")[:123]
    try:
        sock.sendall(encode_frame(payload, OP_CLOSE))
    except OSError:
        pass


class Reader:
    """把 socket 上的帧读成消息（自动拼分片、回 pong）。"""

    def __init__(self, rfile, sock, write_lock=None, on_ping=None):
        self.rfile = rfile
        self.sock = sock
        self.write_lock = write_lock or threading.Lock()
        self.on_ping = on_ping

    def _read_exact(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = self.rfile.read(n - len(data))
            if not chunk:
                raise WSError("连接已关闭")
            data += chunk
        return data

    def read_frame(self) -> tuple[int, bool, bytes]:
        b1, b2 = self._read_exact(2)
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._read_exact(8))[0]
        if length > MAX_FRAME:
            raise WSError("帧过大")
        mask_key = self._read_exact(4) if masked else b"\x00" * 4
        payload = bytearray(self._read_exact(length)) if length else bytearray()
        if masked:
            for i in range(length):
                payload[i] ^= mask_key[i % 4]
        return opcode, fin, bytes(payload)

    def messages(self):
        """生成器：产出 (opcode, payload)。"""
        buf = bytearray()
        op_cur = OP_TEXT
        while True:
            opcode, fin, payload = self.read_frame()
            if opcode == OP_CLOSE:
                raise WSError("客户端关闭")
            if opcode == OP_PING:
                self.sock.sendall(encode_frame(payload, OP_PONG))
                if self.on_ping:
                    self.on_ping(payload)
                continue
            if opcode == OP_PONG:
                continue
            if opcode in (OP_TEXT, OP_BIN):
                buf = bytearray(payload)
                op_cur = opcode
            elif opcode == OP_CONT:
                buf += payload
            else:
                raise WSError(f"不支持的帧类型 {opcode:#x}")
            if fin:
                yield op_cur, bytes(buf)
                buf = bytearray()
