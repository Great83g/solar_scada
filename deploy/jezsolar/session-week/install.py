"""Only change the lifetime of the public Django session. Keep the live OTP store."""
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import public_release as web

PREVIOUS = "cfc31dff218ac2357340c150331c4cac3dc7035c0c5557f03803861a5577984d"
OLD = b"SESSION_COOKIE_AGE = 8 * 3600\n"
NEW = b"SESSION_COOKIE_AGE = 7 * 24 * 3600\n"
CHECK = """
import django
django.setup()
from django.conf import settings
from django.test import Client
from django.contrib.sessions.backends.db import SessionStore
assert settings.SESSION_COOKIE_AGE == 604800
assert settings.SESSION_COOKIE_SECURE and settings.SESSION_COOKIE_HTTPONLY
assert not settings.SESSION_EXPIRE_AT_BROWSER_CLOSE
assert not settings.SESSION_SAVE_EVERY_REQUEST
assert 'webapp.views.PublicGate' in settings.MIDDLEWARE
assert SessionStore().get_expiry_age()==604800
c = Client(HTTP_HOST=settings.PUBLIC_NAME)
form = c.get('/login/',secure=True)
assert form.status_code==200 and b'name="otp"' in form.content
assert c.get('/askue/',secure=True).status_code==302
print('SESSION 604800 SECONDS / OTP FORM OK')
"""


def update(stage):
    path = stage / "webapp/settings.py"
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise RuntimeError("Unexpected public settings path")
    data = path.read_bytes()
    if data.count(NEW) == 1 and sha256(data.replace(NEW, OLD)).hexdigest() == PREVIOUS:
        return False
    if sha256(data).hexdigest() != PREVIOUS or data.count(OLD) != 1:
        raise RuntimeError("Public settings differ from the tested release. No changes made.")
    path.write_bytes(data.replace(OLD, NEW))
    return True


def check(stage):
    name = (web.CONF/"station-name").read_text().strip()
    subprocess.run(["runuser", "-u", "scada", "--", "env", f"JEZ_PUBLIC_NAME={name}",
                    "DJANGO_SETTINGS_MODULE=webapp.settings",
                    f"PYTHONPATH={stage}:{web.LOCAL}:/opt/solar_scada/app",
                    "/opt/solar_scada/venv/bin/python", "-B", "-c", CHECK], cwd=stage, check=True)


def deploy():
    if not web.CURRENT.is_symlink():
        raise RuntimeError("Missing active JezSolar public site")
    old = web.CURRENT.resolve(strict=True)
    address = web.endpoint()
    web.check_service(address)
    stage = Path(tempfile.mkdtemp(prefix="session-week-", dir=web.ROOT))
    try:
        subprocess.run(["cp", "-a", str(old)+"/.", stage], check=True)
        stage.chmod(0o755)
        changed = update(stage)
        web.check_django(stage)
        check(stage)
        if web.CURRENT.resolve(strict=True) != old:
            raise RuntimeError("Public site updated during check")
        if changed:
            print("Previous public release:", old, flush=True)
            web.switch(stage)
            try:
                subprocess.run(["systemctl", "restart", web.SERVICE], check=True)
                web.check_service(address)
            except BaseException:
                web.switch(old)
                subprocess.run(["systemctl", "restart", web.SERVICE], check=True)
                web.check_service(address)
                raise
    finally:
        if web.CURRENT.resolve() != stage:
            shutil.rmtree(stage)
    print("JEZSOLAR SESSION 7 DAYS OK")


if __name__ == "__main__":
    if os.geteuid():
        raise SystemExit("Use sudo on the station")
    os.umask(0o022)
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deploy()
