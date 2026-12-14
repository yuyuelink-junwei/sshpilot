# -*- coding: utf-8 -*-
"""本地凭据加密：Fernet（AES-128-CBC + HMAC）。

密钥落在 data/secret.key（首次启动生成，权限尽量收紧）。
没有 cryptography 时退化为「本机密钥流加密」并明确标注强度不足，
保证程序在裸 Python 环境也能跑起来。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import stat

_MAGIC_FERNET = "f1:"
_MAGIC_FALLBACK = "x1:"

_key_cache: tuple[str, bytes] | None = None


def _key_file(data_dir: str) -> str:
    return os.path.join(data_dir, "secret.key")


def _load_key_bytes(data_dir: str) -> bytes:
    global _key_cache
    path = _key_file(data_dir)
    if _key_cache and _key_cache[0] == path:
        return _key_cache[1]
    os.makedirs(data_dir, exist_ok=True)
    if os.path.isfile(path):
        with open(path, "rb") as fh:
            raw = fh.read().strip()
    else:
        raw = base64.urlsafe_b64encode(secrets.token_bytes(32))
        with open(path, "wb") as fh:
            fh.write(raw)
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
    _key_cache = (path, raw)
    return raw


def _fernet(data_dir: str):
    try:
        from cryptography.fernet import Fernet
    except Exception:
        return None
    key = _load_key_bytes(data_dir)
    return Fernet(key)


def encrypt(plain: str, data_dir: str) -> str:
    if not plain:
        return ""
    f = _fernet(data_dir)
    if f is not None:
        return _MAGIC_FERNET + f.encrypt(plain.encode("utf-8")).decode("ascii")
    key = hashlib.sha256(_load_key_bytes(data_dir)).digest()
    raw = plain.encode("utf-8")
    nonce = secrets.token_bytes(16)
    stream = _keystream(key, nonce, len(raw))
    body = bytes(a ^ b for a, b in zip(raw, stream))
    mac = hmac.new(key, nonce + body, hashlib.sha256).digest()[:16]
    blob = nonce + mac + body
    return _MAGIC_FALLBACK + base64.urlsafe_b64encode(blob).decode("ascii")


def decrypt(token: str, data_dir: str) -> str:
    if not token:
        return ""
    if token.startswith(_MAGIC_FERNET):
        f = _fernet(data_dir)
        if f is None:
            raise RuntimeError("凭据由 cryptography 加密，当前环境缺少该库")
        from cryptography.fernet import InvalidToken
        try:
            return f.decrypt(token[len(_MAGIC_FERNET):].encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise RuntimeError("凭据解密失败，secret.key 可能已更换") from exc
    if token.startswith(_MAGIC_FALLBACK):
        blob = base64.urlsafe_b64decode(token[len(_MAGIC_FALLBACK):].encode("ascii"))
        nonce, mac, body = blob[:16], blob[16:32], blob[32:]
        key = hashlib.sha256(_load_key_bytes(data_dir)).digest()
        if not hmac.compare_digest(mac, hmac.new(key, nonce + body, hashlib.sha256).digest()[:16]):
            raise RuntimeError("凭据完整性校验失败")
        stream = _keystream(key, nonce, len(body))
        return bytes(a ^ b for a, b in zip(body, stream)).decode("utf-8")
    return token


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest()
        counter += 1
    return bytes(out[:length])


def backend_name(data_dir: str) -> str:
    return "fernet" if _fernet(data_dir) is not None else "hmac-sha256-keystream"
