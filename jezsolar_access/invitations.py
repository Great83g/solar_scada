"""Time-limited invitations coupled to the public web service's existing device/version."""
from contextlib import closing
import base64
import hashlib
import secrets
import sqlite3
import time

from django.conf import settings

TTL_MINUTES = 30


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def digest(user, token):
    # Tie the invitation to this account, including its creation time.
    material = "\0".join((str(user.pk), user.get_username(), user.date_joined.isoformat(), token))
    return hashlib.sha256(material.encode()).hexdigest()


def connect():
    # The published site owns this database. An absent database indicates a configuration error.
    from pathlib import Path
    path = Path(getattr(settings, "OTP_FILE", "/var/lib/jezsolar-public-auth/devices.sqlite3"))
    return sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)


def issue(user, replacing=None):
    """Return (token, None) or (None, active version) to ask for replacement confirmation."""
    uid = str(user.pk)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT version FROM device WHERE uid=?", (uid,)).fetchone()
        if row is None:
            # A maximum replay counter makes sign-in impossible until activation. The
            # existing revoke command deletes the row, cancelling this invitation too.
            version = "pending:" + secrets.token_hex(16)
            db.execute("INSERT INTO device(uid,secret,version,used) VALUES (?,?,?,9223372036854775807)", (uid, new_secret(), version))
        else:
            version = row[0]
            if not version.startswith("pending:") and replacing != version:
                return None, version
        token = secrets.token_urlsafe(32)
        db.execute("""CREATE TABLE IF NOT EXISTS device_invite (
            uid TEXT PRIMARY KEY, device_version TEXT NOT NULL, digest TEXT NOT NULL, expires INTEGER NOT NULL)""")
        db.execute("DELETE FROM device_invite WHERE expires <= ?", (int(time.time()),))
        db.execute("INSERT OR REPLACE INTO device_invite VALUES (?,?,?,?)",
                   (uid, version, digest(user, token), int(time.time()) + TTL_MINUTES * 60))
        return token, None


def valid(db, user, token):
    # Do not require a new schema or write anything for a pre-existing operator installation.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='device_invite'").fetchone():
        return False
    return db.execute("""SELECT 1 FROM device_invite i JOIN device d ON d.uid=i.uid AND d.version=i.device_version
                         WHERE i.uid=? AND i.digest=? AND i.expires>?""",
                      (str(user.pk), digest(user, token), int(time.time()))).fetchone() is not None


def confirm(user, token, secret, step):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not valid(db, user, token):
            return None
        version = secrets.token_hex(16)
        db.execute("UPDATE device SET secret=?,version=?,used=? WHERE uid=?", (secret, version, step, str(user.pk)))
        db.execute("DELETE FROM device_invite WHERE uid=?", (str(user.pk),))
        return version
