"""Update the dedicated public Django release, keeping the operator installation and enrollment in place."""
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import time

ROOT = Path("/opt/solar_scada/jezsolar-web")
CURRENT = ROOT / "current"
LOCAL = Path("/opt/solar_scada/jezsolar/current")
CONF = Path("/etc/jezsolar-web")
SERVICE = "jezsolar-public-web.service"
HERE = Path(__file__).resolve().parent
PREVIOUS = {
    "views.py": "7a845b9f0c32a92aee2ecf09cce8d5e8a861a00ab69eec8f50a71a010d261b69",
    "urls.py": "a85907fcfecc0c012c6ade3c54e4bf43bc94f706d65b99fcf7e5215d3a3fc502",
    "icons/180.png": "89ea87a9e9d50f2be33f028fc74383df39cec022faf9ca76b978943b49f17676",
    "icons/192.png": "ab81c07ffa2ecaef7be72b52495194db1d67a6bb89cba79eeef9651ddcbbac5e",
    "icons/512.png": "68fe1d8601faa5e7ba185b967c0a776cf25fdc8e5ed89cbd03ca5d125cadd51f",
}


def apply(stage, source):
    changes = []
    for file in sorted(source.rglob("*")):
        if not file.is_file():
            continue
        name = file.relative_to(source).as_posix()
        target = stage / "webapp" / name
        if target.resolve() != target or (target.exists() and not target.is_file()):
            raise RuntimeError(f"Неподдерживаемый путь в релизе: {name}")
        if target.is_file():
            old = target.read_bytes()
            if old == file.read_bytes():
                continue
            if hashlib.sha256(old).hexdigest() != PREVIOUS.get(name):
                raise RuntimeError(f"В действующем релизе есть отдельные изменения в {name}.")
        elif name in PREVIOUS:
            raise RuntimeError(f"Не найден файл установленного публичного сайта: {name}")
        changes.append((file, target))
    for file, target in changes:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, target)
        target.chmod(0o644)
    return bool(changes)


def switch(stage):
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        link = Path(tmp) / "current"
        link.symlink_to(stage)
        os.replace(link, CURRENT)


def check_django(stage):
    name = (CONF / "station-name").read_text().strip()
    args = ["runuser", "-u", "scada", "--", "env", f"JEZ_PUBLIC_NAME={name}",
            "DJANGO_SETTINGS_MODULE=webapp.settings", f"PYTHONPATH={stage}:{LOCAL}:/opt/solar_scada/app",
            "/opt/solar_scada/venv/bin/python", "-B"]
    subprocess.run([*args, "-m", "django", "check"], cwd=stage, check=True)
    code = """import django; django.setup()
from django.conf import settings
from django.test import Client
from webapp.mobile import PUBLIC_PATHS
c = Client(HTTP_HOST=settings.PUBLIC_NAME)
def get(path): return c.get(path, secure=True)
assert b'/mobile/app.js' in get('/login/').content
assert get('/manifest.webmanifest').json()['display'] == 'standalone'
for url in (*PUBLIC_PATHS, '/app-icon-180.png', '/app-icon-192.png', '/app-icon-512.png'):
    r = get(url); assert r.status_code == 200, url
    assert b''.join(r.streaming_content), url
for url in ('/', '/data/', '/forecast/', '/alarms/', '/camera/current/', '/admin/'):
    r = get(url); assert r.status_code == 302 and r['Location'].startswith('/login/'), url
"""
    subprocess.run([*args, "-c", code], check=True, cwd=stage)


def endpoint():
    command = subprocess.check_output(["systemctl", "show", "--property=ExecStart", "--value", SERVICE], text=True)
    binding = re.search(r"--bind(?:=|\s+)([\w.-]+):(\d+)(?:\s|;)", command)
    if not binding:
        raise RuntimeError("Не найден адрес HTTPS действующей службы JezSolar.")
    return binding[1], int(binding[2])


def check_service(address):
    context = ssl.create_default_context(cafile=str(CONF / "station/ca.pem"))
    deadline = time.monotonic() + 25
    while True:
        try:
            with socket.create_connection(address, 2) as sock, context.wrap_socket(sock, server_hostname="jezsolar-origin"):
                break
        except ssl.SSLError as exc:
            if exc.reason in {"TLSV13_ALERT_CERTIFICATE_REQUIRED", "SSLV3_ALERT_HANDSHAKE_FAILURE"}:
                break  # Expected from the station when the gateway client certificate is absent.
            raise
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.5)
    subprocess.run(["systemctl", "is-active", "--quiet", SERVICE], check=True)


def deploy():
    if not CURRENT.is_symlink():
        raise RuntimeError("Не найден установленный публичный сайт JezSolar.")
    previous = CURRENT.resolve(strict=True)
    address = endpoint()
    check_service(address)
    stage = Path(tempfile.mkdtemp(prefix="mobile-", dir=ROOT))
    switched = False
    try:
        subprocess.run(["cp", "-a", str(previous) + "/.", str(stage)], check=True)
        stage.chmod(0o755)
        changed = apply(stage, HERE / "files")
        check_django(stage)
        if changed:
            switch(stage)
            switched = True
            subprocess.run(["systemctl", "restart", SERVICE], check=True)
            check_service(address)
            print("Предыдущий релиз:", previous)
    except BaseException:
        if switched:
            switch(previous)
            switched = False
            subprocess.run(["systemctl", "restart", SERVICE], check=True)
            check_service(address)
        raise
    finally:
        if not switched:
            shutil.rmtree(stage)
    print("JEZSOLAR MOBILE OK")


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit("Запустите установщик от имени администратора станции.")
    os.umask(0o022)
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deploy()
