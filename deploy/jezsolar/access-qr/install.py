"""Install into a copy of the current station release, shared by private and public Django."""
import fcntl
import os
from pathlib import Path
import shutil
import tempfile

from station_release import APP, BASE, CURRENT, PUBLIC, PY, WEB, active, as_scada, check_web, checked_path, run, switch

HERE = Path(__file__).resolve().parent
PUBLIC_ROOT = Path("/opt/solar_scada/jezsolar-web/current")
PRIVATE_CHECK = """import django; django.setup()
from django.urls import reverse
from django.template.loader import get_template
from jezsolar_access.qr import png_data
assert reverse("jezsolar_issue_qr",args=[1]).startswith("/admin/")
assert 'jezsolar_access' in get_template('admin/auth/user/change_form.html').origin.name
assert png_data("https://example.org/").startswith("data:image/png;base64,")
"""
PUBLIC_CHECK = """import django; django.setup()
from django.conf import settings
from django.test import Client
from contextlib import closing
from jezsolar_access.invitations import connect
from webapp import otp
from django.urls import resolve
with closing(connect()) as db:
    db.execute('SELECT uid,secret,version,used FROM device LIMIT 0')
assert resolve('/login/').url_name == 'public_login'
c=Client(HTTP_HOST=settings.PUBLIC_NAME)
assert 'Подключить телефон'.encode() in c.get('/login/?connect=1',secure=True).content
assert c.get('/',secure=True).status_code==302
"""


def apply(stage):
    changed = False
    for file in sorted((HERE / "jezsolar_access").rglob("*")):
        if not file.is_file():
            continue
        dest = checked_path(stage, file.relative_to(HERE))
        if dest.exists():
            if dest.read_bytes() != file.read_bytes():
                raise RuntimeError(f"На станции есть отдельные изменения в {dest.name}.")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, dest)
        changed = True
    for conf, inc in (("site_settings.py", "settings.inc"), ("site_urls.py", "urls.inc")):
        dest = checked_path(stage, conf)
        snippet = (HERE / inc).read_text().strip()
        if snippet not in dest.read_text():
            with dest.open("a") as f:
                f.write("\n" + snippet + "\n")
            changed = True
    return changed


def check_public(stage):
    host = Path("/etc/jezsolar-web/station-name").read_text().strip()
    run("runuser", "-u", "scada", "--", "env", f"JEZ_PUBLIC_NAME={host}",
        "DJANGO_SETTINGS_MODULE=webapp.settings", f"PYTHONPATH={PUBLIC_ROOT}:{stage}:{APP}",
        PY, "-B", "-c", PUBLIC_CHECK, cwd=stage)


def install():
    if not CURRENT.is_symlink() or not PUBLIC_ROOT.is_symlink() or not active(WEB) or not active(PUBLIC):
        raise RuntimeError("Нужны запущенные админка и публичный сайт JezSolar.")
    previous = CURRENT.resolve(strict=True)
    stage = Path(tempfile.mkdtemp(prefix="phone-qr-", dir=BASE / "releases"))
    switched = False
    try:
        run("cp", "-a", str(previous) + "/.", stage)
        stage.chmod(0o755)
        changed = apply(stage)
        as_scada(stage, "-c", PRIVATE_CHECK)
        check_public(stage)
        if changed:
            switch(stage)
            switched = True
            run("systemctl", "restart", WEB, PUBLIC)
            check_web()
            run("systemctl", "is-active", "--quiet", PUBLIC)
    except BaseException:
        if switched:
            switch(previous)
            switched = False
            run("systemctl", "restart", WEB, PUBLIC)
            check_web()
        raise
    finally:
        if not switched:
            shutil.rmtree(stage)
    print("JEZSOLAR PHONE QR OK")


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit("Требуется sudo.")
    os.umask(0o022)
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        install()
