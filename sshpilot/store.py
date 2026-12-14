# -*- coding: utf-8 -*-
"""SQLite 存储层：账号、会话、主机、自定义指令、审计、用户设置。

只依赖标准库 + 本包的 crypto 模块。

多用户模型
----------
* `users`      账号，密码用 PBKDF2-HMAC-SHA256（18 万轮）加盐存储，绝不明文
* `sessions`   会话令牌，HttpOnly Cookie 携带，14 天有效
* `hosts` / `custom_presets` / `audit` / `user_kv` 全部带 user_id，
  不同账号之间互相看不到对方的主机、指令、日志与设置

老库迁移
--------
早期版本没有账号体系，`hosts` 没有 user_id、设置存在全局 `kv` 表。
启动时会自动补齐列，并把已有数据划给第一个账号，不会丢数据。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time

from . import crypto

PBKDF2_ROUNDS = 180_000
SESSION_TTL = 60 * 60 * 24 * 14          # 14 天

DEFAULT_USER = "admin"
DEFAULT_PASSWORD = "admin888"

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    pw_hash       TEXT    NOT NULL,
    role          TEXT    NOT NULL DEFAULT 'user',   -- user | admin
    status        TEXT    NOT NULL DEFAULT 'active', -- active | disabled
    created_at    INTEGER NOT NULL,
    last_login_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT    PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    ip         TEXT    NOT NULL DEFAULT '',
    ua         TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS hosts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL DEFAULT 1,
    name        TEXT    NOT NULL,
    host        TEXT    NOT NULL,
    port        INTEGER NOT NULL DEFAULT 22,
    username    TEXT    NOT NULL,
    auth        TEXT    NOT NULL DEFAULT 'password',
    secret_enc  TEXT    NOT NULL DEFAULT '',
    key_path    TEXT    NOT NULL DEFAULT '',
    passphrase_enc TEXT NOT NULL DEFAULT '',
    group_name  TEXT    NOT NULL DEFAULT 'default',
    color       TEXT    NOT NULL DEFAULT '',
    note        TEXT    NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL,
    last_used_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS custom_presets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    group_id    TEXT    NOT NULL DEFAULT 'custom',
    title       TEXT    NOT NULL,
    desc        TEXT    NOT NULL DEFAULT '',
    cmd         TEXT    NOT NULL,
    params_json TEXT    NOT NULL DEFAULT '[]',
    os          TEXT    NOT NULL DEFAULT 'linux',
    danger      INTEGER NOT NULL DEFAULT 0,
    tags_json   TEXT    NOT NULL DEFAULT '[]',
    note        TEXT    NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id  INTEGER NOT NULL DEFAULT 1,
    ts       INTEGER NOT NULL,
    host_id  INTEGER,
    host     TEXT    NOT NULL DEFAULT '',
    action   TEXT    NOT NULL,
    detail   TEXT    NOT NULL DEFAULT '',
    ok       INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS user_kv (
    user_id INTEGER NOT NULL,
    key     TEXT    NOT NULL,
    value   TEXT    NOT NULL,
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS app_kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_presets_user ON custom_presets(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_exp ON sessions(expires_at);
"""

# 老版本遗留的全局 kv 表（迁移后保留，不再写入）
LEGACY_KV = "kv"


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             salt.encode("utf-8"), PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, rounds, salt, digest = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             salt.encode("utf-8"), int(rounds))
    return hmac.compare_digest(dk.hex(), digest)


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
            self._migrate()

    # ---------------------------------------------------------- 低层
    def one(self, sql: str, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchone()

    def all(self, sql: str, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def run(self, sql: str, args=()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid or 0

    # ---------------------------------------------------------- 迁移
    def _columns(self, table: str) -> set[str]:
        try:
            return {r["name"] for r in self.all(f"PRAGMA table_info({table})")}
        except sqlite3.Error:
            return set()

    def _migrate(self):
        """给老库补列。数据归属的迁移要等账号建好，见 migrate_legacy_data()。"""
        with self.lock:
            if "user_id" not in self._columns("hosts"):
                self.conn.execute(
                    "ALTER TABLE hosts ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
            if "user_id" not in self._columns("audit"):
                self.conn.execute(
                    "ALTER TABLE audit ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
            # 依赖 user_id 的索引必须等补完列再建，否则老库会报表不存在列
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_user ON audit(user_id, id DESC)")
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_hosts_user ON hosts(user_id)")
            self.conn.commit()

    def migrate_legacy_data(self):
        """把老版本的全局设置并到第一个账号名下。必须在 seed() 建好账号之后调用。"""
        with self.lock:
            if not self.conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (LEGACY_KV,)).fetchone():
                return False
            admin = self.conn.execute(
                "SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
            if admin is None:
                return False
            uid = admin["id"]
            rows = self.conn.execute("SELECT key, value FROM kv").fetchall()
            for r in rows:
                self.conn.execute(
                    "INSERT INTO user_kv (user_id,key,value) VALUES (?,?,?) "
                    "ON CONFLICT(user_id,key) DO NOTHING",
                    (uid, r["key"], r["value"]))
            self.conn.execute(f"DROP TABLE {LEGACY_KV}")
            self.conn.commit()
            return bool(rows)

    # ---------------------------------------------------------- 账号
    def create_user(self, username: str, password: str, role: str = "user") -> dict:
        username = (username or "").strip()
        if not (3 <= len(username) <= 24):
            raise ValueError("用户名需 3-24 位")
        if not all(c.isalnum() or c in "_-." for c in username):
            raise ValueError("用户名只能用字母、数字、下划线、点、减号")
        if len(password or "") < 6:
            raise ValueError("密码至少 6 位")
        if self.find_user(username):
            raise ValueError("用户名已被占用")
        uid = self.run(
            "INSERT INTO users (username,pw_hash,role,created_at) VALUES (?,?,?,?)",
            (username, hash_password(password), role, int(time.time())))
        return self.user_by_id(uid)

    def find_user(self, username: str):
        return self.one("SELECT * FROM users WHERE username=?", ((username or "").strip(),))

    def user_by_id(self, uid: int):
        return self.one("SELECT * FROM users WHERE id=?", (uid,))

    def public_user(self, row) -> dict:
        if row is None:
            return {"logged_in": False}
        return {
            "logged_in": True,
            "id": row["id"], "username": row["username"], "role": row["role"],
            "status": row["status"],
            "created_at": row["created_at"], "last_login_at": row["last_login_at"],
        }

    def authenticate(self, username: str, password: str):
        row = self.find_user(username)
        if row is None or not verify_password(password or "", row["pw_hash"]):
            return None
        if row["status"] != "active":
            raise PermissionError("账号已被停用")
        return row

    # ---------------------------------------------------------- 游客账号
    def create_guest(self) -> dict:
        """建一个匿名账号：没有密码、只能靠会话 Cookie 访问，数据与其他账号隔离。

        用途是「不想注册也能用」。同一浏览器靠 14 天有效的 Cookie 保持同一个身份，
        所以游客存的主机、自定义指令在下次打开时还在。
        """
        name = "guest_" + secrets.token_hex(4)
        uid = self.run(
            "INSERT INTO users (username,pw_hash,role,created_at,last_login_at)"
            " VALUES (?,?,?,?,?)",
            (name, "", "guest", int(time.time()), int(time.time())))
        return self.user_by_id(uid)

    def count_guests(self) -> int:
        row = self.one("SELECT COUNT(*) AS n FROM users WHERE role='guest'")
        return row["n"] if row else 0

    def delete_user(self, uid: int) -> bool:
        """删账号及其名下所有数据（游客回收用）。"""
        with self.lock:
            row = self.conn.execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()
            if row is None or row["role"] == "admin":
                return False
            for table in ("sessions", "hosts", "custom_presets", "audit", "user_kv"):
                col = "user_id"
                self.conn.execute(f"DELETE FROM {table} WHERE {col}=?", (uid,))
            self.conn.execute("DELETE FROM users WHERE id=?", (uid,))
            self.conn.commit()
            return True

    def cleanup_guests(self, keep_days: int = 7, max_guests: int = 300) -> int:
        """回收长期不用的游客账号，避免数据库无限增长。"""
        removed = 0
        cutoff = int(time.time()) - keep_days * 86400
        stale = self.all(
            "SELECT id FROM users WHERE role='guest' AND created_at < ?", (cutoff,))
        for r in stale:
            if self.delete_user(r["id"]):
                removed += 1
        # 仍然太多就按最旧的删
        extra = self.count_guests() - max_guests
        if extra > 0:
            olds = self.all(
                "SELECT id FROM users WHERE role='guest' ORDER BY created_at ASC LIMIT ?",
                (extra,))
            for r in olds:
                if self.delete_user(r["id"]):
                    removed += 1
        return removed

    def set_password(self, uid: int, old: str, new: str):
        row = self.user_by_id(uid)
        if row is None:
            raise KeyError("账号不存在")
        if not verify_password(old or "", row["pw_hash"]):
            raise PermissionError("原密码不正确")
        if len(new or "") < 6:
            raise ValueError("新密码至少 6 位")
        self.run("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(new), uid))
        # 改密后踢掉其它会话
        self.drop_user_sessions(uid)

    def touch_login(self, uid: int):
        self.run("UPDATE users SET last_login_at=? WHERE id=?", (int(time.time()), uid))

    def list_users(self) -> list[dict]:
        return [dict(r) for r in self.all("SELECT * FROM users ORDER BY id")]

    # ---------------------------------------------------------- 会话
    def new_session(self, uid: int, ip: str = "", ua: str = "") -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        self.run("INSERT INTO sessions (token,user_id,created_at,expires_at,ip,ua)"
                 " VALUES (?,?,?,?,?,?)",
                 (token, uid, now, now + SESSION_TTL, (ip or "")[:64], (ua or "")[:255]))
        self.run("DELETE FROM sessions WHERE expires_at < ?", (now,))
        return token

    def session_user(self, token: str):
        if not token:
            return None
        row = self.one("SELECT * FROM sessions WHERE token=?", (token,))
        if row is None or row["expires_at"] < int(time.time()):
            if row is not None:
                self.run("DELETE FROM sessions WHERE token=?", (token,))
            return None
        return self.user_by_id(row["user_id"])

    def drop_session(self, token: str):
        self.run("DELETE FROM sessions WHERE token=?", (token,))

    def drop_user_sessions(self, uid: int):
        self.run("DELETE FROM sessions WHERE user_id=?", (uid,))

    # ---------------------------------------------------------- 主机
    def list_hosts(self, uid: int) -> list[dict]:
        rows = self.all("SELECT * FROM hosts WHERE user_id=? ORDER BY group_name, name", (uid,))
        return [self._host_public(r) for r in rows]

    def get_host(self, uid: int, hid: int) -> dict | None:
        row = self.one("SELECT * FROM hosts WHERE id=? AND user_id=?", (hid, uid))
        return self._host_public(row) if row else None

    def get_host_any(self, hid: int) -> dict | None:
        row = self.one("SELECT * FROM hosts WHERE id=?", (hid,))
        return self._host_public(row) if row else None

    def get_host_secret(self, uid: int, hid: int) -> dict:
        row = self.one("SELECT * FROM hosts WHERE id=? AND user_id=?", (hid, uid))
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

    def upsert_host(self, uid: int, data: dict, hid: int | None = None) -> int:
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
            row = self.one("SELECT * FROM hosts WHERE id=? AND user_id=?", (hid, uid))
            if row is None:
                raise KeyError("主机不存在")
            sql = ("UPDATE hosts SET name=?, host=?, port=?, username=?, auth=?,"
                   " key_path=?, group_name=?, color=?, note=?")
            args = [name, host, port, username, auth,
                    data.get("key_path") or row["key_path"],
                    data.get("group") or row["group_name"],
                    data.get("color") or row["color"],
                    data.get("note") or ""]
            if secret_enc is not None:
                sql += ", secret_enc=?"
                args.append(secret_enc)
            if pass_enc is not None:
                sql += ", passphrase_enc=?"
                args.append(pass_enc)
            sql += " WHERE id=? AND user_id=?"
            args.extend([hid, uid])
            self.run(sql, tuple(args))
            return hid
        return self.run(
            "INSERT INTO hosts (user_id,name,host,port,username,auth,key_path,secret_enc,"
            "passphrase_enc,group_name,color,note,created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, name, host, port, username, auth, data.get("key_path") or "",
             secret_enc or "", pass_enc or "", data.get("group") or "default",
             data.get("color") or "", data.get("note") or "", now))

    def delete_host(self, uid: int, hid: int) -> bool:
        with self.lock:
            cur = self.conn.execute("DELETE FROM hosts WHERE id=? AND user_id=?", (hid, uid))
            self.conn.commit()
            return cur.rowcount > 0

    def touch_host(self, hid: int):
        self.run("UPDATE hosts SET last_used_at=? WHERE id=?", (int(time.time()), hid))

    # ---------------------------------------------------------- 自定义指令
    def list_custom_presets(self, uid: int) -> list[dict]:
        rows = self.all(
            "SELECT * FROM custom_presets WHERE user_id=? ORDER BY id", (uid,))
        return [self._preset_public(r) for r in rows]

    def get_custom_preset(self, uid: int, pid: int) -> dict | None:
        row = self.one("SELECT * FROM custom_presets WHERE id=? AND user_id=?", (pid, uid))
        return self._preset_public(row) if row else None

    def _preset_public(self, row: sqlite3.Row) -> dict:
        try:
            params = json.loads(row["params_json"] or "[]")
        except Exception:
            params = []
        try:
            tags = json.loads(row["tags_json"] or "[]")
        except Exception:
            tags = []
        return {
            "id": row["id"],
            "preset_id": f"u{row['user_id']}:{row['id']}",
            "group": row["group_id"],
            "title": row["title"], "desc": row["desc"], "cmd": row["cmd"],
            "params": params, "os": row["os"],
            "danger": bool(row["danger"]), "tags": tags, "note": row["note"],
            "custom": True,
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    def save_custom_preset(self, uid: int, data: dict, pid: int | None = None) -> int:
        title = (data.get("title") or "").strip()
        cmd = (data.get("cmd") or "").strip()
        if not title:
            raise ValueError("标题必填")
        if len(title) > 60:
            raise ValueError("标题最长 60 字")
        if not cmd:
            raise ValueError("命令内容必填")
        if len(cmd) > 8000:
            raise ValueError("命令过长（上限 8000 字符）")
        os_name = data.get("os") or "linux"
        if os_name not in ("linux", "windows", "any"):
            raise ValueError("平台只能是 linux / windows / any")
        params = data.get("params") or []
        if not isinstance(params, list):
            raise ValueError("params 必须是数组")
        tags = data.get("tags") or []
        if not isinstance(tags, list):
            tags = []
        group_id = (data.get("group") or "custom").strip() or "custom"
        now = int(time.time())
        payload = (
            group_id, title, (data.get("desc") or "")[:200], cmd,
            json.dumps(params, ensure_ascii=False), os_name,
            1 if data.get("danger") else 0,
            json.dumps([str(t)[:20] for t in tags][:10], ensure_ascii=False),
            (data.get("note") or "")[:500],
        )
        if pid:
            row = self.one("SELECT * FROM custom_presets WHERE id=? AND user_id=?", (pid, uid))
            if row is None:
                raise KeyError("指令不存在")
            self.run(
                "UPDATE custom_presets SET group_id=?,title=?,desc=?,cmd=?,params_json=?,"
                "os=?,danger=?,tags_json=?,note=?,updated_at=? WHERE id=? AND user_id=?",
                payload + (now, pid, uid))
            return pid
        return self.run(
            "INSERT INTO custom_presets (user_id,group_id,title,desc,cmd,params_json,os,"
            "danger,tags_json,note,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid,) + payload + (now, now))

    def delete_custom_preset(self, uid: int, pid: int) -> bool:
        with self.lock:
            cur = self.conn.execute(
                "DELETE FROM custom_presets WHERE id=? AND user_id=?", (pid, uid))
            self.conn.commit()
            return cur.rowcount > 0

    def count_custom_presets(self, uid: int) -> int:
        row = self.one("SELECT COUNT(*) AS n FROM custom_presets WHERE user_id=?", (uid,))
        return row["n"] if row else 0

    # ---------------------------------------------------------- 审计
    def add_audit(self, uid: int, host_id, host, action, detail="", ok=True):
        detail = (detail or "")[:2000]
        self.run("INSERT INTO audit (user_id,ts,host_id,host,action,detail,ok)"
                 " VALUES (?,?,?,?,?,?,?)",
                 (uid, int(time.time()), host_id, host or "", action, detail, 1 if ok else 0))

    def list_audit(self, uid: int, limit=100, host_id=None) -> list[dict]:
        if host_id:
            rows = self.all(
                "SELECT * FROM audit WHERE user_id=? AND host_id=? ORDER BY id DESC LIMIT ?",
                (uid, host_id, limit))
        else:
            rows = self.all("SELECT * FROM audit WHERE user_id=? ORDER BY id DESC LIMIT ?",
                            (uid, limit))
        return [dict(r) for r in rows]

    def clear_audit(self, uid: int):
        self.run("DELETE FROM audit WHERE user_id=?", (uid,))

    # ---------------------------------------------------------- 用户设置
    def kv_get(self, uid: int, key: str, default=None):
        row = self.one("SELECT value FROM user_kv WHERE user_id=? AND key=?", (uid, key))
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return row["value"]

    def kv_set(self, uid: int, key: str, value):
        blob = json.dumps(value, ensure_ascii=False)
        self.run("INSERT INTO user_kv (user_id,key,value) VALUES (?,?,?)"
                 " ON CONFLICT(user_id,key) DO UPDATE SET value=?",
                 (uid, key, blob, blob))

    # ---------------------------------------------------------- 全站设置
    def app_get(self, key: str, default=None):
        row = self.one("SELECT value FROM app_kv WHERE key=?", (key,))
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return row["value"]

    def app_set(self, key: str, value):
        blob = json.dumps(value, ensure_ascii=False)
        self.run("INSERT INTO app_kv (key,value) VALUES (?,?)"
                 " ON CONFLICT(key) DO UPDATE SET value=?", (key, blob, blob))

    def app_all(self) -> dict:
        out = {}
        for r in self.all("SELECT key,value FROM app_kv"):
            try:
                out[r["key"]] = json.loads(r["value"])
            except Exception:
                out[r["key"]] = r["value"]
        return out

    # ---------------------------------------------------------- 管理后台
    def admin_list_users(self) -> list[dict]:
        """带统计的用户列表：主机数、自定义指令数、审计条数、有效会话数。"""
        rows = self.all(
            "SELECT u.id,u.username,u.role,u.status,u.created_at,u.last_login_at,"
            "  (SELECT COUNT(*) FROM hosts h WHERE h.user_id=u.id) AS hosts,"
            "  (SELECT COUNT(*) FROM custom_presets p WHERE p.user_id=u.id) AS presets,"
            "  (SELECT COUNT(*) FROM audit a WHERE a.user_id=u.id) AS audits,"
            "  (SELECT COUNT(*) FROM sessions s WHERE s.user_id=u.id"
            "     AND s.expires_at > ?) AS sessions"
            " FROM users u ORDER BY u.id", (int(time.time()),))
        return [dict(r) for r in rows]

    def admin_overview(self) -> dict:
        def scalar(sql, args=()):
            row = self.one(sql, args)
            return (list(row)[0] if row else 0) or 0

        return {
            "users": scalar("SELECT COUNT(*) FROM users"),
            "members": scalar("SELECT COUNT(*) FROM users WHERE role!='guest'"),
            "guests": scalar("SELECT COUNT(*) FROM users WHERE role='guest'"),
            "disabled": scalar("SELECT COUNT(*) FROM users WHERE status!='active'"),
            "hosts": scalar("SELECT COUNT(*) FROM hosts"),
            "presets": scalar("SELECT COUNT(*) FROM custom_presets"),
            "audits": scalar("SELECT COUNT(*) FROM audit"),
            "sessions": scalar(
                "SELECT COUNT(*) FROM sessions WHERE expires_at > ?", (int(time.time()),)),
        }

    def set_user_status(self, uid: int, status: str) -> bool:
        if status not in ("active", "disabled"):
            raise ValueError("状态只能是 active / disabled")
        row = self.user_by_id(uid)
        if row is None:
            raise KeyError("账号不存在")
        if row["role"] == "admin":
            raise ValueError("不能停用管理员账号")
        self.run("UPDATE users SET status=? WHERE id=?", (status, uid))
        if status == "disabled":
            self.drop_user_sessions(uid)     # 停用后立刻踢下线
        return True

    def reset_user_password(self, uid: int, new_password: str) -> bool:
        row = self.user_by_id(uid)
        if row is None:
            raise KeyError("账号不存在")
        if row["role"] == "guest":
            raise ValueError("游客账号没有密码，无需重置")
        if len(new_password or "") < 6:
            raise ValueError("新密码至少 6 位")
        self.run("UPDATE users SET pw_hash=? WHERE id=?",
                 (hash_password(new_password), uid))
        self.drop_user_sessions(uid)
        return True

    def admin_delete_user(self, uid: int) -> bool:
        """管理员删号：不允许删管理员自己，其余走 delete_user。"""
        row = self.user_by_id(uid)
        if row is None:
            raise KeyError("账号不存在")
        if row["role"] == "admin":
            raise ValueError("不能删除管理员账号")
        return self.delete_user(uid)

    # ---------------------------------------------------------- 种子数据
    def seed(self):
        """首次启动：建管理员账号，并给它塞一份演示主机。"""
        admin = self.find_user(DEFAULT_USER)
        created = False
        if admin is None:
            admin = self.create_user(DEFAULT_USER, DEFAULT_PASSWORD, role="admin")
            created = True
        uid = admin["id"]

        # 老版本的全局设置此时才有人可以归属
        self.migrate_legacy_data()

        if self.one("SELECT 1 FROM hosts WHERE user_id=? LIMIT 1", (uid,)):
            return {"user": admin["username"], "created": created, "seeded_hosts": False}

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
            self.upsert_host(uid, {**h, "secret_enc": crypto.encrypt(secret, self.data_dir)
                                   if secret else None})
        return {"user": admin["username"], "created": created, "seeded_hosts": True}
