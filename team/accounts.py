"""Development site accounts. Only the owner manages membership."""

from contextlib import closing
from collections import deque
import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time

from .store import DriveError


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)


class Accounts:
    def __init__(self, folder):
        self.db = folder / "accounts.sqlite"
        self.lock = threading.RLock()
        self.failures = deque()
        self.sessions = {}
        with closing(sqlite3.connect(self.db)) as c:
            c.executescript(
                """
            create table if not exists users(name text primary key,salt blob,hash blob,owner integer,active integer);
            create table if not exists events(at text default current_timestamp,actor text,action text);
            """
            )
            self.setup = None if c.execute("select 1 from users").fetchone() else secrets.token_urlsafe(18)

    def log(self, user, action):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("insert into events(actor,action) values (?,?)", (user, action))

    def recent(self):
        with closing(sqlite3.connect(self.db)) as c:
            return c.execute("select at,actor,action from events order by rowid desc limit 30").fetchall()

    def users(self):
        with closing(sqlite3.connect(self.db)) as c:
            return c.execute("select name,owner,active from users order by owner desc,name").fetchall()

    def session(self, token):
        with self.lock:
            now = time.monotonic()
            for key, (_, absolute, idle) in list(self.sessions.items()):
                if now >= min(absolute, idle):
                    del self.sessions[key]
            if token in self.sessions:
                who, until, _ = self.sessions[token]
                self.sessions[token] = who, until, now + 1800
                return who
            return None

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def login(self, name, password, code=""):
        with self.lock:
            now = time.monotonic()
            while self.failures and self.failures[0] < now - 60:
                self.failures.popleft()
            if len(self.failures) >= 10:
                raise DriveError("登录尝试过多，请稍后再试。")
            if self.setup:
                if not secrets.compare_digest(code.encode(), self.setup.encode()):
                    self.failures.append(now)
                    raise PermissionError
                self.change(None, name, password, "setup")
                self.setup = None
            with closing(sqlite3.connect(self.db)) as c:
                rec = c.execute(
                    "select salt,hash,owner from users where name=? and active=1", (name,)
                ).fetchone()
            candidate = derive(password, rec[0] if rec else bytes(16))
            if not rec or not hmac.compare_digest(candidate, rec[1]):
                self.failures.append(now)
                raise PermissionError
            token = secrets.token_urlsafe(32)
            self.sessions[token] = (name, bool(rec[2])), now + 8 * 3600, now + 1800
            self.log(name, "登录")
            return token

    def change(self, actor, name, password, op):
        with self.lock, closing(sqlite3.connect(self.db)) as c, c:
            if actor is None:
                if op != "setup" or not self.setup or c.execute("select 1 from users").fetchone():
                    raise PermissionError
            elif (
                not actor[1]
                or op not in ("create", "reset", "disable")
                or (name == actor[0] and op != "reset")
            ):
                raise PermissionError
            if not re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]{2,31}", name):
                raise DriveError("账号须以字母开头，共 3 到 32 位，可用字母、数字、下划线和连字符。")
            exists = c.execute("select 1 from users where name=?", (name,)).fetchone()
            if op == "disable":
                if not exists:
                    raise DriveError("账号不存在。")
                c.execute("update users set active=0 where name=?", (name,))
            else:
                if not 12 <= len(password) <= 128 or not password.strip() or name.lower() == password.lower():
                    raise DriveError("请设置 12 到 128 位独立密码。")
                salt = secrets.token_bytes(16)
                ph = derive(password, salt)
                if op == "reset" and exists:
                    c.execute("update users set salt=?,hash=?,active=1 where name=?", (salt, ph, name))
                elif op in ("setup", "create") and not exists:
                    c.execute("insert into users values (?,?,?,?,1)", (name, salt, ph, int(op == "setup")))
                else:
                    raise DriveError("账号与操作不匹配，请核对。")
            c.execute(
                "insert into events(actor,action) values (?,?)",
                (actor[0] if actor else name, op + " " + name),
            )
            for key, (who, _, _) in list(self.sessions.items()):
                if who[0] == name:
                    del self.sessions[key]
