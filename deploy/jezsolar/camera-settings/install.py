"""Install only the camera changes on top of the active JezSolar release."""
import fcntl
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE = Path("/opt/solar_scada/jezsolar")
CURRENT = BASE / "current"
APP = Path("/opt/solar_scada/app")
PY = "/opt/solar_scada/venv/bin/python"
SRC = Path(__file__).resolve().parent
WEB = "jezsolar-dashboard.service"
PUBLIC = "jezsolar-public-web.service"
TIMER = "jezsolar-camera.timer"
UNITS = Path("/etc/systemd/system")


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def switch(release):
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        link = Path(tmp) / "current"
        link.symlink_to(release)
        os.replace(link, CURRENT)


def checked_path(stage, relative):
    path = stage / relative
    if path.resolve() != path:
        raise RuntimeError(f"Файл релиза является ссылкой: {relative}")
    return path


def overlay(stage, src):
    for delta in sorted((src / "patches").glob("*.diff")):
        content = delta.read_bytes()
        relative = content.splitlines()[0].decode().removeprefix("--- ")
        path = checked_path(stage, relative)
        if not path.is_file():
            raise RuntimeError(f"Отсутствует установленный модуль {relative}")
        options = ["patch", "--batch", "--fuzz=0", "--no-backup-if-mismatch", str(path)]
        check = dict(input=content, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if subprocess.run([*options, "--forward", "--dry-run"], **check).returncode == 0:
            run(*options, "--forward", input=content)
        elif subprocess.run([*options, "--reverse", "--dry-run", "--force"], **check).returncode:
            raise RuntimeError(f"Есть другие изменения в {relative}. Действующий релиз сохранён.")
    for file in sorted((src / "new").rglob("*")):
        if not file.is_file():
            continue
        dest = checked_path(stage, file.relative_to(src / "new"))
        if dest.exists() and dest.read_bytes() != file.read_bytes():
            raise RuntimeError(f"Установлен другой вариант {dest.name}.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, dest)
        dest.chmod(0o644)
    settings = checked_path(stage, "site_settings.py")
    snippet = (src / "settings.inc").read_text()
    if snippet.strip() not in settings.read_text():
        with settings.open("a") as handle:
            handle.write("\n" + snippet)


def as_scada(stage, *args):
    run("runuser", "-u", "scada", "--", "env", f"PYTHONPATH={stage}:{APP}",
        "DJANGO_SETTINGS_MODULE=site_settings", PY, "-B", *args, cwd=stage)


def save_unit(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        os.fchmod(tmp.fileno(), 0o644)
    os.replace(tmp.name, path)


def active(unit):
    return subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0


def check_web():
    for _ in range(25):
        http = subprocess.run(["curl", "-s", "--noproxy", "*", "-o", "/dev/null", "-w", "%{http_code}",
                               "--max-time", "2", "http://127.0.0.1:8003/camera/current/"], stdout=subprocess.PIPE)
        if http.stdout == b"302":
            return
        time.sleep(0.5)
    raise RuntimeError("После обновления SCADA не ответила")


def install():
    if not CURRENT.is_symlink():
        raise RuntimeError("Не найден активный релиз JezSolar.")
    previous = CURRENT.resolve(strict=True)
    for unit in (WEB, TIMER, "jezsolar-camera-manual.socket"):
        run("systemctl", "is-active", "--quiet", unit)
    public_active = active(PUBLIC)
    stage = Path(tempfile.mkdtemp(prefix="camera-settings-", dir=BASE / "releases"))
    dropins = {UNITS / f"jezsolar-camera.{kind}.d" / "40-jezsolar-settings.conf":
               (SRC / f"{kind}.conf").read_bytes() for kind in ("timer", "service")}
    before = {path: path.read_bytes() if path.exists() else None for path in dropins}
    changing = switched = False
    try:
        if any(data is not None and data != dropins[path] for path, data in before.items()):
            raise RuntimeError("На станции уже есть другая версия настроек таймера.")
        run("cp", "-a", str(previous) + "/.", stage)
        stage.chmod(0o755)
        installed_settings = (previous / "jezsolar_camera/migrations/0001_initial.py").is_file()
        overlay(stage, SRC / "window" if installed_settings else SRC)
        as_scada(stage, "-m", "django", "check")
        as_scada(stage, "-m", "django", "migrate", "jezsolar_camera", "--noinput")
        as_scada(stage, "-c", """import django; django.setup()
from django.urls import reverse
from jezsolar_camera.models import CameraSchedule, ManualPhoto
from django.template.loader import get_template
from jezsolar_camera.manual_client import ask
schedule = CameraSchedule.objects.get(pk=1)
assert schedule.hourly_start is not None and schedule.hourly_end is not None
ManualPhoto.objects.exists()
assert reverse('admin:jezsolar_camera_cameraschedule_change', args=[1])
get_template('admin/jezsolar_camera/change_form.html')
assert ask('PING') == 'READY'""")
        run("runuser", "-u", "scada", "--", "/usr/bin/python3", "-B", "-m", "jezsolar_camera.capture", "--help", cwd=stage)
        changing = True
        run("systemctl", "stop", TIMER)
        # Allow a capture already in progress to finish with its original release.
        for _ in range(65):
            state = run("systemctl", "show", "-p", "ActiveState", "--value", "jezsolar-camera.service",
                        stdout=subprocess.PIPE, text=True).stdout.strip()
            if state in {"inactive", "failed"}:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Камера занята. Повторите установку позже.")
        for path, data in dropins.items():
            save_unit(path, data)
        run("systemctl", "daemon-reload")
        switch(stage)
        switched = True
        run("systemctl", "restart", WEB)
        check_web()
        if public_active:
            run("systemctl", "is-active", "--quiet", PUBLIC)
        run("systemctl", "start", TIMER)
        run("systemctl", "is-active", "--quiet", TIMER)
    except BaseException:
        if switched:
            switch(previous)
        if changing:
            for path, data in before.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    save_unit(path, data)
            run("systemctl", "daemon-reload")
            run("systemctl", "restart", TIMER)
        if switched:
            run("systemctl", "restart", WEB)
        shutil.rmtree(stage)
        raise
    print("Previous release:", previous)
    print("CAMERA WINDOW OK")


if __name__ == "__main__":
    if os.geteuid() != 0:
        sys.exit("Требуется sudo.")
    os.umask(0o022)
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        install()
