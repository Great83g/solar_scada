"""Install the daily-report app alongside the station's active release."""
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from station_release import BASE, CURRENT, WEB, PUBLIC, UNITS, active, as_scada, check_web, checked_path, overlay, run, save_unit, switch

HERE = Path(__file__).resolve().parent
TIMER = "jezsolar-daily-report.timer"
SERVICE = "jezsolar-daily-report.service"


def install_report_files(stage, src):
    overlay(stage, src)
    # Older station releases keep plan selection inside the dashboard view.
    # Supply its standalone reader only if the station has none of its own.
    reader = stage / "dashboard/forecast_plan.py"
    if not reader.is_file():
        checked_path(stage, "dashboard/forecast_plan.py")
        shutil.copyfile(src / "fallback/forecast_plan.py", reader)
        reader.chmod(0o644)


def install():
    if os.geteuid() != 0 or not CURRENT.is_symlink():
        raise SystemExit("Запустите пакет через sudo на сервере SCADA JezSolar.")
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deploy()


def deploy():
    run("systemctl", "is-active", "--quiet", WEB)
    previous = CURRENT.resolve(strict=True)
    definitions = {UNITS / name: (HERE / name).read_bytes() for name in (TIMER, SERVICE)}
    old_units = {p: p.read_bytes() if p.exists() else None for p in definitions}
    if any(v is not None and v != definitions[p] for p, v in old_units.items()):
        raise RuntimeError("На станции уже есть другие настройки службы суточных отчётов.")
    enabled = subprocess.run(["systemctl", "is-enabled", "--quiet", TIMER]).returncode == 0
    running, public = active(TIMER), active(PUBLIC)
    stage = Path(tempfile.mkdtemp(prefix="daily-report-", dir=BASE / "releases"))
    changed = switched = False
    try:
        run("cp", "-a", str(previous) + "/.", stage)
        stage.chmod(0o755)
        install_report_files(stage, HERE)
        as_scada(stage, "-m", "django", "check")
        as_scada(stage, "-m", "django", "migrate", "jezsolar_reports", "--noinput")
        as_scada(stage, "-c", """import django; django.setup()
from datetime import timedelta
from django.urls import reverse
from django.utils import timezone
from dashboard.live import LOCAL
from jezsolar_reports.report import preview
from jezsolar_reports.models import ReportSettings
assert ReportSettings.objects.get(pk=1)
assert reverse('admin:jezsolar_daily_preview')
report = preview(timezone.now().astimezone(LOCAL).date() - timedelta(days=1))
assert bytes(report.workbook).startswith(b'PK')
print(report.subject)
""")
        changed = True
        for path, data in definitions.items():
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
        if changed:
            if not running:
                run("systemctl", "stop", TIMER)
            if not enabled:
                run("systemctl", "disable", TIMER)
            for path, data in old_units.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    save_unit(path, data)
            run("systemctl", "daemon-reload")
            if running:
                run("systemctl", "start", TIMER)
        if switched:
            run("systemctl", "restart", WEB)
        shutil.rmtree(stage)
        raise
    print("Предыдущий релиз:", previous)
    print("DAILY REPORT OK")
