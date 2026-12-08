"""Replace one Excel export on a staged copy of the current station release."""
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from station_release import BASE, CURRENT, PUBLIC, WEB, active, as_scada, check_web, checked_path, run, switch

HERE = Path(__file__).resolve().parent
EXPORT = json.loads((HERE / "export.json").read_text())


def export_lines(text):
    functions = [node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef)
                 and node.name == EXPORT["function"]]
    if len(functions) != 1:
        raise RuntimeError("Не удалось определить функцию выгрузки на станции.")
    return slice(functions[0].lineno - 1, functions[0].end_lineno)


def apply(stage):
    view = checked_path(stage, "dashboard/" + EXPORT["module"])
    lines = view.read_text().splitlines(keepends=True)
    segment = export_lines("".join(lines))
    old = "".join(lines[segment])
    new = (HERE / "export.txt").read_text()
    if old != new and hashlib.sha256(old.encode()).hexdigest() not in (EXPORT["original"], EXPORT.get("previous_function")):
        raise RuntimeError(f"На станции изменена функция {EXPORT['function']}. Требуется сверка.")
    target = checked_path(stage, "dashboard/" + EXPORT["writer"])
    source = (HERE / EXPORT["writer"]).read_bytes()
    existing = target.read_bytes() if target.exists() else None
    if existing is not None and existing != source:
        if hashlib.sha256(existing).hexdigest() != EXPORT.get("previous_writer"):
            raise RuntimeError(f"На станции есть другая версия {target.name}.")
    if existing == source and old == new and (stage / "xlsxwriter").is_dir():
        return False
    target.write_bytes(source)
    lines[segment] = [new]
    view.write_text("".join(lines))
    vendor = checked_path(stage, "xlsxwriter")
    if not vendor.exists():
        shutil.copytree(HERE / "xlsxwriter", vendor)
    return True


HISTORY_CHECK = """import django
django.setup()
from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile
from django.test import RequestFactory
from django.urls import resolve
from django.utils import timezone
from dashboard.live import LOCAL
day = timezone.now().astimezone(LOCAL).date() - timedelta(days=1)
for step in ('10', '60'):
    request = RequestFactory().get('/history.xlsx', {'date': str(day), 'interval': step})
    request.user = SimpleNamespace(is_authenticated=True)
    response = resolve('/history.xlsx').func(request)
    assert response.status_code == 200, response.status_code
    with ZipFile(BytesIO(response.content)) as book:
        assert book.testzip() is None and 'xl/charts/chart1.xml' in book.namelist()
"""


FORECAST_CHECK = """import django
django.setup()
from datetime import date
from xml.etree import ElementTree as ET
from io import BytesIO
from zipfile import ZipFile
from django.urls import resolve
from dashboard import forecast
assert resolve('/forecast/').func is forecast.overview
data = forecast.hourly_sheet(date(2026, 1, 1), [None, 0, 100] + [None] * 21, 'InTech')
with ZipFile(BytesIO(data)) as book:
    assert book.testzip() is None
    chart = ET.fromstring(book.read('xl/charts/chart1.xml'))
    assert len(chart.findall('.//{*}lineChart/{*}ser')) == 2
"""


def install():
    if os.geteuid() != 0 or not CURRENT.is_symlink() or not active(WEB):
        raise RuntimeError("Для обновления нужен работающий веб-интерфейс станции и sudo.")
    previous = CURRENT.resolve(strict=True)
    public = active(PUBLIC)
    stage = Path(tempfile.mkdtemp(prefix="station-excel-", dir=BASE / "releases"))
    switched = False
    try:
        run("cp", "-a", str(previous) + "/.", stage)
        stage.chmod(0o755)
        changed = apply(stage)
        as_scada(stage, "-c", FORECAST_CHECK if EXPORT["function"] == "hourly_sheet" else HISTORY_CHECK)
        if changed:
            switch(stage)
            switched = True
            run("systemctl", "restart", WEB)
            check_web()
            if public:
                run("systemctl", "is-active", "--quiet", PUBLIC)
            print("Предыдущий релиз:", previous)
    except BaseException:
        if switched:
            switch(previous)
            switched = False
            run("systemctl", "restart", WEB)
            check_web()
        raise
    finally:
        if not switched:
            shutil.rmtree(stage)
    print("JEZSOLAR PLAN FACT OK" if EXPORT["function"] == "hourly_sheet" else "JEZSOLAR EXCEL OK")


if __name__ == "__main__":
    os.umask(0o022)
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        install()
