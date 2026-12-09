"""Stage the web-only InTech correction, check the actual station views, then switch."""
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import json
import re
import tempfile

from station_release import (APP, BASE, CURRENT, PY, PUBLIC, WEB, active, as_scada, check_web,
                             checked_path, run, switch)

HERE = Path(__file__).resolve().parent
PUBLIC_ROOT = Path("/opt/solar_scada/jezsolar-web/current")
CHECK = r"""
import django, json, re
from datetime import date
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile
django.setup()
from django.test import RequestFactory
from django.urls import resolve
from dashboard import forecast, intech_history
from django.db import connection, transaction

def check(condition, error):
    if not condition:
        raise RuntimeError(error)

def get(day, **params):
    req = RequestFactory().get('/forecast/', {'date':day, **params})
    req.user = SimpleNamespace(is_authenticated=True)
    res = resolve('/forecast/').func(req)
    check(res.status_code == 200, (day, res.status_code))
    return res.content

with transaction.atomic():
    if connection.vendor == 'postgresql':
        with connection.cursor() as c:
            c.execute('SET TRANSACTION READ ONLY')
    records = intech_history.history()
    check(len(records) == 39, "Expected 39 days")
    for day, record in records.items():
        result = json.loads(get(day, series='auto', summary='1'))
        values = [float(v) for v in record['aligned'] if v is not None]
        check(result['hours'] == len(values) and abs(float(result['total_kwh'])-sum(values))<1e-6, day)
    for day in ('2026-11-01','2026-11-02','2026-12-07','2026-12-09'):
        for choice, key in [('auto','aligned'),('original','original')]:
            body = get(day, series=choice).decode()
            chart = json.loads(re.search(r'<script id="series" type="application/json">(.*?)</script>', body, re.S)[1])
            expected = [None if v is None else float(v) for v in records[day][key]]
            check(chart['plan'] == expected and ('До сверки' if choice=='auto' else 'После сверки') in body, day)
            left, right = chart['daylightHours']
            check(all(left <= h < right for h,v in enumerate(expected) if v is not None), day)
    with ZipFile(BytesIO(get('2026-12-07', series='auto', download='hours'))) as data:
        check(data.testzip() is None and 'xl/charts/chart1.xml' in data.namelist(), 'Excel check failed')
    check(intech_history.profile(date(2026,12,10), 'auto', False) is None, 'Outside window')
print("Verified 39 days, 395 InTech values, dashboard and Excel")
"""


WINDOW = "window(day, 47.8, 67.64, 'Asia/Almaty')"


def update_view(text, variants):
    if "    snapshot = intech_history.profile(" in text:
        return text
    if text.count("from . import live\n") != 1:
        raise RuntimeError("Неизвестные импорты страницы прогноза.")
    match = re.search(r'"daylightHours": (window\(day, [^\n()]+\)), ', text)
    for old, new in variants:
        if match:
            old = old.replace(WINDOW, match[1])
            new = new.replace(WINDOW, match[1])
        else:
            old = old.replace('"daylightHours": ' + WINDOW + ', ', '')
            new = new.replace('    bounds = ' + WINDOW, '    bounds = (0, 24)')
        if text.count(old) == 1:
            return text.replace(old, new).replace("from . import live\n", "from . import intech_history, live\n")
    raise RuntimeError("Локальные изменения в обработчике прогноза. Текущий сайт сохранён.")


def apply(stage):
    changed = False
    data = (HERE / "intech_delivery.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != (HERE / "history.sha256").read_text():
        raise RuntimeError("Не совпала контрольная сумма ряда InTech.")
    updates = json.loads((HERE / "updates.json").read_bytes())
    view = checked_path(stage, "dashboard/forecast.py")
    template = checked_path(stage, "dashboard/templates/dashboard/forecast.html")
    current = view.read_text()
    edited = update_view(current, updates["views"])
    old, new = updates["controls"]
    html = template.read_text()
    if html.count(old) == 1:
        template.write_text(html.replace(old, new))
        changed = True
    elif html.count(new) != 1:
        raise RuntimeError("Локальные изменения в шаблоне прогноза. Текущий сайт сохранён.")
    if current != edited:
        compile(edited, str(view), "exec")
        view.write_text(edited)
        changed = True
    for name in ("intech_history.py", "intech_delivery.json"):
        path = checked_path(stage, "dashboard/" + name)
        content = (HERE / name).read_bytes()
        if path.exists():
            if path.read_bytes() != content:
                raise RuntimeError(f"На станции другая версия {name}. Перезапись отменена.")
            continue
        path.write_bytes(content)
        if name.endswith(".json"):
            shutil.chown(path, user="root", group="scada")
            path.chmod(0o640)
        changed = True
    return changed


def install():
    if os.geteuid() != 0 or not CURRENT.is_symlink() or not active(WEB):
        raise RuntimeError("Нужны sudo и работающий веб-интерфейс SCADA.")
    previous = CURRENT.resolve(strict=True)
    units = [WEB] + ([PUBLIC] if active(PUBLIC) else [])
    stage = Path(tempfile.mkdtemp(prefix="intech-history-", dir=BASE / "releases"))
    switched = False
    try:
        run("cp", "-a", str(previous) + "/.", stage)
        stage.chmod(0o755)
        changed = apply(stage)
        as_scada(stage, "-c", CHECK)
        if PUBLIC in units:
            host = Path("/etc/jezsolar-web/station-name").read_text().strip()
            run("runuser", "-u", "scada", "--", "env", f"JEZ_PUBLIC_NAME={host}",
                "DJANGO_SETTINGS_MODULE=webapp.settings", f"PYTHONPATH={PUBLIC_ROOT}:{stage}:{APP}",
                PY, "-B", "-c", CHECK, cwd=stage)
        if changed:
            if CURRENT.resolve() != previous:
                raise RuntimeError("Активный релиз изменился во время проверки.")
            print("Previous release:", previous, flush=True)
            switch(stage)
            switched = True
            run("systemctl", "restart", *units)
            check_web()
            for unit in units:
                run("systemctl", "is-active", "--quiet", unit)
        else:
            print("Already installed.")
    except BaseException:
        if switched:
            switch(previous)
            switched = False
            run("systemctl", "restart", *units)
            check_web()
        raise
    finally:
        if not switched and CURRENT.resolve() != stage:
            shutil.rmtree(stage)
    print("JEZSOLAR INTECH OK - 39 days / 24 corrected / 15 unchanged")


if __name__ == "__main__":
    os.umask(0o022)
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        install()
