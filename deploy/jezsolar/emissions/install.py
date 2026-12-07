"""Stage the CO₂ app on a copy of the installed station release."""
import fcntl
import hashlib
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


# Exact files shipped in the first CO₂ package (commit e921f46).
FIRST_RELEASE = {
    "jezsolar_emissions/admin.py": "372f1ec9b35574ca19cfd37777b71cc049b8fe3f62a40442dc33cee1ad564516",
    "jezsolar_emissions/history.py": "6e3f46c9bd1f60d8b817a85643ffd2733d098be89fc01d27cdbc9e163c2dd911",
    "jezsolar_emissions/management/commands/jezsolar_sync_emissions.py":
        "18469f98d3ae1163b7ee3524a2bf4dcf106ee931d0e5e1d36c4df6d71dc6fb90",
    "dashboard/templates/dashboard/emissions_display.html":
        "6718455669e7890a478ae3fe88c30a1dbc118b61e8d859bbb9b6eb9c965c5c11",
}


def stage_files(stage, source):
    for relative, digest in FIRST_RELEASE.items():
        target = checked_path(stage, relative)
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            shutil.copyfile(source / "new" / relative, target)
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
        if (previous / "jezsolar_emissions/history.py").is_file():
            as_scada(stage, "-m", "django", "jezsolar_sync_emissions", "--factors-only")
        else:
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
        try:
            run("systemctl", "start", SERVICE)
        except subprocess.CalledProcessError:
            subprocess.run(["journalctl", "--unit", SERVICE, "-n", "25", "--no-pager"])
            raise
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
