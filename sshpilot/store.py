# -*- coding: utf-8 -*-
"""SQLite 存储层：主机、凭据（加密）、审计日志、键值设置。

只依赖标准库 + 本包的 crypto 模块。
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time

from . import crypto

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS hosts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    host        TEXT    NOT NULL,
    port        INTEGER NOT NULL DEFAULT 22,
    username    TEXT    NOT NULL,
    auth        TEXT    NOT NULL DEFAULT 'password',   -- password | key
    secret_enc  TEXT    NOT NULL DEFAULT '',            -- 密码或私钥内容（加密）
    key_path    TEXT    NOT NULL DEFAULT '',            -- 本机私钥路径（不支持 passphrase）
    passphrase_enc TEXT NOT NULL DEFAULT '',
    group_name  TEXT    NOT NULL DEFAULT 'default',
    color       TEXT    NOT NULL DEFAULT '',
    note        TEXT    NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL,
    last_used_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS audit (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       INTEGER NOT NULL,
    host_id  INTEGER,
    host     TEXT    NOT NULL DEFAULT '',
    action   TEXT    NOT NULL,
    detail   TEXT    NOT NULL DEFAULT '',
    ok       INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts DESC);
"""

WRITE_ACTIONS = {"exec", "input", "upload", "download", "delete", "rename", "mkdir"}


class Store:
    def __init__(self, path: str):
        self.path = path
        self.data_dir = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(self.data_dir, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    # ---------------------------------------------------------- 低层
    def one(self, sql: str, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            row = cur.fetchone()
            return row

    def all(self, sql: str, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            return cur.fetchall()

    def run(self, sql: str, args=()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid or 0

    # ---------------------------------------------------------- 主机
    def list_hosts(self) -> list[dict]:
        rows = self.all("SELECT * FROM hosts ORDER BY group_name, name")
        return [self._host_public(r) for r in rows]

    def get_host(self, hid: int) -> dict | None:
        row = self.one("SELECT * FROM hosts WHERE id=?", (hid,))
        return self._host_public(row) if row else None

    def get_host_secret(self, hid: int) -> dict:
        row = self.one("SELECT * FROM hosts WHERE id=?", (hid,))
        if row is None:
            raise KeyError("主机不存在")
        return {
            "secret": crypto.decrypt(row["secret_enc"], self.data_dir),
            "passphrase": crypto.decrypt(row["passphrase_enc"], self.data_dir),
        }

    def _host_public(self, row: sqlite3.Row) -> dict:
        return {
            "id": row["id"], "name": row["name"], "host": row["host"],
            "port": row["port"], "username": row["username"], "auth": row["auth"],
            "key_path": row["key_path"], "group": row["group_name"],
            "color": row["color"], "note": row["note"],
            "has_secret": bool(row["secret_enc"]),
            "has_passphrase": bool(row["passphrase_enc"]),
            "created_at": row["created_at"], "last_used_at": row["last_used_at"],
        }

    def upsert_host(self, data: dict, hid: int | None = None) -> int:
        name = (data.get("name") or "").strip()
        host = (data.get("host") or "").strip()
        username = (data.get("username") or "").strip()
        if not host or not username:
            raise ValueError("主机地址与用户名必填")
        if not name:
            name = f"{username}@{host}"
        port = int(data.get("port") or 22)
        if not 1 <= port <= 65535:
            raise ValueError("端口需在 1-65535 之间")
        auth = data.get("auth") or "password"
        if auth not in ("password", "key"):
            raise ValueError("认证方式只能是 password / key")
        secret_enc = data.get("secret_enc", None)
        pass_enc = data.get("passphrase_enc", None)
        now = int(time.time())
        if hid:
            row = self.one("SELECT * FROM hosts WHERE id=?", (hid,))
            if row is None:
                raise KeyError("主机不存在")
            fields = [name, host, port, username, auth,
                      data.get("key_path") or row["key_path"],
                      data.get("group") or row["group_name"],
                      data.get("color") or row["color"],
                      data.get("note") or ""]
            sql = ("UPDATE hosts SET name=?, host=?, port=?, username=?, auth=?, key_path=?,"
                   " group_name=?, color=?, note=?")
            args = fields
            # 空字符串表示「不改密码」，显式 clear=1 才清空
            if secret_enc is not None:
                sql += ", secret_enc=?"
                args.append(secret_enc)
            if pass_enc is not None:
                sql += ", passphrase_enc=?"
                args.append(pass_enc)
            sql += " WHERE id=?"
            args.append(hid)
            self.run(sql, tuple(args))
            return hid
        return self.run(
            "INSERT INTO hosts (name,host,port,username,auth,key_path,secret_enc,"
            "passphrase_enc,group_name,color,note,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (name, host, port, username, auth, data.get("key_path") or "",
             secret_enc or "", pass_enc or "", data.get("group") or "default",
             data.get("color") or "", data.get("note") or "", now))

    def delete_host(self, hid: int):
        self.run("DELETE FROM hosts WHERE id=?", (hid,))

    def touch_host(self, hid: int):
        self.run("UPDATE hosts SET last_used_at=? WHERE id=?", (int(time.time()), hid))

    # ---------------------------------------------------------- 审计
    def add_audit(self, host_id, host, action, detail="", ok=True):
        detail = (detail or "")[:2000]
        self.run("INSERT INTO audit (ts,host_id,host,action,detail,ok) VALUES (?,?,?,?,?,?)",
                 (int(time.time()), host_id, host or "", action, detail, 1 if ok else 0))

    def list_audit(self, limit=100, host_id=None) -> list[dict]:
        if host_id:
            rows = self.all("SELECT * FROM audit WHERE host_id=? ORDER BY id DESC LIMIT ?",
                            (host_id, limit))
        else:
            rows = self.all("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def clear_audit(self):
        self.run("DELETE FROM audit")

    # ---------------------------------------------------------- KV
    def kv_get(self, key: str, default=None):
        row = self.one("SELECT value FROM kv WHERE key=?", (key,))
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return row["value"]

    def kv_set(self, key: str, value):
        self.run("INSERT INTO kv (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=?",
                 (key, json.dumps(value, ensure_ascii=False), json.dumps(value, ensure_ascii=False)))

    # ---------------------------------------------------------- 演示数据
    def seed(self):
        if self.one("SELECT 1 FROM hosts LIMIT 1"):
            return
        demos = [
            {"name": "本机 SSH（演示）", "host": "127.0.0.1", "port": 2222,
             "username": "demo", "auth": "password", "secret": "demo1234",
             "group": "demo", "color": "#4f8cff",
             "note": "内置测试服务；运行 python tests/fake_sshd.py 后可用"},
            {"name": "生产 Web", "host": "192.0.2.10", "port": 22,
             "username": "deploy", "auth": "key", "key_path": "~/.ssh/id_ed25519",
             "group": "prod", "color": "#39d353", "note": "占位示例，请改成你的真实主机"},
            {"name": "文件服务器", "host": "192.0.2.20", "port": 22,
             "username": "ops", "auth": "password", "secret": "CHANGE_ME",
             "group": "prod", "color": "#f0a020", "note": "占位示例，密码需重新填写"},
        ]
        for h in demos:
            secret = h.pop("secret", "")
            self.upsert_host({**h, "secret_enc": crypto.encrypt(secret, self.data_dir)
                              if secret else None})
