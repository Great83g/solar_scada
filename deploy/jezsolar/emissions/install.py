"""Stage the CO₂ app on a copy of the installed station release."""
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from hooks import HOOKS, apply_hooks
from station_release import BASE, CURRENT, WEB, PUBLIC, UNITS, active, as_scada, check_web, checked_path, overlay, run, save_unit, switch

HERE = Path(__file__).resolve().parent
TIMER = "jezsolar-emissions.timer"
SERVICE = "jezsolar-emissions.service"


def stage_files(stage, source):
    overlay(stage, source)
    for path, hooks in HOOKS.items():
        apply_hooks(checked_path(stage, path), hooks)


def deploy():
    if os.geteuid() != 0 or not CURRENT.is_symlink() or not active(WEB):
        raise SystemExit("Для установки нужен работающий сервер SCADA JezSolar и sudo.")
    previous = CURRENT.resolve(strict=True)
    units = {UNITS / name: (HERE / name).read_bytes() for name in (TIMER, SERVICE)}
    old = {path: path.read_bytes() if path.exists() else None for path in units}
    if any(data is not None and data != units[path] for path, data in old.items()):
        raise RuntimeError("На станции уже есть другие настройки службы CO₂.")
    public, running = active(PUBLIC), active(TIMER)
    enabled = subprocess.run(["systemctl", "is-enabled", "--quiet", TIMER]).returncode == 0
    stage = Path(tempfile.mkdtemp(prefix="co2-", dir=BASE / "releases"))
    switched = installing = False
    try:
        run("cp", "-a", str(previous) + "/.", stage)
        stage.chmod(0o755)
        stage_files(stage, HERE)
        as_scada(stage, "-m", "django", "check")
        as_scada(stage, "-m", "django", "migrate", "jezsolar_emissions", "--noinput")
        as_scada(stage, "-m", "django", "jezsolar_sync_emissions", "--full")
        as_scada(stage, "-c", """import django; django.setup()
from django.urls import reverse
from django.template.loader import render_to_string
assert reverse('admin:jezsolar_emissions_gridfactor_add')
assert 'co2-amount' in render_to_string('dashboard/live.html')
""")
        installing = True
        for path, data in units.items():
            save_unit(path, data)
        run("systemctl", "daemon-reload")
        switch(stage)
        switched = True
        run("systemctl", "restart", WEB)
        check_web()
        if public:
            run("systemctl", "is-active", "--quiet", PUBLIC)
        run("systemctl", "enable", "--now", TIMER)
        run("systemctl", "is-active", "--quiet", TIMER)
    except BaseException:
        if switched:
            switch(previous)
            run("systemctl", "restart", WEB)
        if installing:
            if not running:
                run("systemctl", "stop", TIMER)
            if not enabled:
                run("systemctl", "disable", TIMER)
            for path, data in old.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    save_unit(path, data)
            run("systemctl", "daemon-reload")
        shutil.rmtree(stage)
        raise
    print("Предыдущий релиз:", previous)
    print("JEZSOLAR CO2 OK")


def install():
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deploy()
