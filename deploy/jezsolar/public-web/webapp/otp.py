import base64
from contextlib import closing
import hashlib
import hmac
import secrets
import sqlite3
import struct
import time


def code(secret, counter):
    digest = hmac.digest(base64.b32decode(secret), struct.pack(">Q", counter), hashlib.sha1)
    offset = digest[-1] & 15
    number = int.from_bytes(digest[offset:offset+4], "big") & 0x7fffffff
    return f"{number % 1000000:06d}"


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def match(secret, digits, now=None):
    if not digits.isascii() or len(digits) != 6 or not digits.isdigit():
        return None
    counter = int(time.time() if now is None else now) // 30
    for step in (counter, counter - 1, counter + 1):
        if step >= 0 and hmac.compare_digest(code(secret, step), digits):
            return step
    return None


def init(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS device
                     (uid TEXT PRIMARY KEY, secret TEXT NOT NULL, version TEXT NOT NULL, used INTEGER NOT NULL)""")


def store(path, uid, secret, used):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT OR REPLACE INTO device VALUES (?,?,?,?)",
                   (str(uid), secret, secrets.token_hex(16), used))


def version(path, uid):
    with closing(sqlite3.connect(path)) as db:
        row = db.execute("SELECT version FROM device WHERE uid=?", (str(uid),)).fetchone()
    return row[0] if row else None


def redeem(path, uid, digits, now=None):
    with closing(sqlite3.connect(path)) as db, db:
        row = db.execute("SELECT secret,version FROM device WHERE uid=?", (str(uid),)).fetchone()
        if not row:
            return None
        step = match(row[0], digits, now)
        if step is None:
            return None
        # Concurrent requests may read the same counter, but only one can update it.
        changed = db.execute("UPDATE device SET used=? WHERE uid=? AND version=? AND used<?",
                             (step,str(uid),row[1],step)).rowcount
        return row[1] if changed else None
