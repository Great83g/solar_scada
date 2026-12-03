sudo -u scada bash <<'JEZSOLAR_SCADA_SESSION'
set -eu -o pipefail
umask 077
export JEZSOLAR_LOGGER_HOST='__SMARTLOGGER_HOST__'
if [[ "$JEZSOLAR_LOGGER_HOST" == __*__ ]]; then
    read -r -p 'SmartLogger IP: ' JEZSOLAR_LOGGER_HOST </dev/tty
fi
app=/opt/solar_scada/app
py=/opt/solar_scada/venv/bin/python
preview=$(mktemp -d)
trap 'rm -rf -- "$preview"' EXIT
cd "$preview"
cp -R "$app/dashboard" dashboard
mkdir -p dashboard/templates/dashboard
cat > 'dashboard/live.py' <<'END_SCADA_FILE_0'
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth.decorators import login_required
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

LOCAL = ZoneInfo("Asia/Almaty")
UNITS = {2: "COM1-12", 1: "COM1-13", 3: "COM1-14",
         5: "COM2-12", 4: "COM2-13", 6: "COM2-14"}
TABLE = "telemetry_jezsolar_pilot"
LATEST = """
    SELECT slot_start, unit_id, observed_at, active_power_kw, daily_energy_kwh, total_energy_kwh
    FROM telemetry_jezsolar_pilot
    WHERE unit_id BETWEEN 1 AND 6 AND slot_start = (
        SELECT MAX(slot_start) FROM telemetry_jezsolar_pilot WHERE unit_id BETWEEN 1 AND 6
    )
"""
HISTORY = """
    SELECT slot_start, COUNT(*), SUM(active_power_kw)
    FROM telemetry_jezsolar_pilot
    WHERE slot_start >= %s AND slot_start < %s AND unit_id BETWEEN 1 AND 6
    GROUP BY slot_start ORDER BY slot_start
"""


@login_required(login_url="admin:login")
@require_GET
def overview(request):
    return render(request, "dashboard/live.html")


def snapshot(rows, history, day, now):
    readings = {unit: (observed, power, daily, total)
                for _, unit, observed, power, daily, total in rows}
    latest = max((r[0] for r in readings.values()), default=None)
    full = len(readings) == len(UNITS)
    devices = []
    for unit, name in UNITS.items():
        values = readings.get(unit)
        devices.append({
            "name": name,
            "time": values[0].astimezone(LOCAL).strftime("%H:%M:%S") if values else None,
            "kw": values[1] if values else None,
            "daily": values[2] if values else None,
            "total": values[3] if values else None,
        })
    return {
        "day": day.isoformat(),
        "today": now.astimezone(LOCAL).date().isoformat(),
        "latest": latest.astimezone(LOCAL).strftime("%d.%m.%Y %H:%M:%S") if latest else None,
        "stale": latest is not None and now - latest > timedelta(minutes=15),
        "count": len(readings),
        "power": sum(v[1] for v in readings.values()) if full else None,
        "energy": sum(v[2] for v in readings.values()) if full else None,
        "devices": devices,
        "history": [
            {"time": slot.astimezone(LOCAL).strftime("%H:%M"), "count": count,
             "kw": power if count == len(UNITS) else None}
            for slot, count, power in history
        ],
    }


@require_GET
@never_cache
def data(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Требуется вход."}, status=403)
    now = timezone.now()
    today = now.astimezone(LOCAL).date()
    try:
        day = date.fromisoformat(request.GET["date"]) if "date" in request.GET else today
        start = datetime.combine(day, time.min, LOCAL)
        end = start + timedelta(days=1)
    except (ValueError, OverflowError):
        return JsonResponse({"error": "Проверьте дату."}, status=400)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass(%s)", [TABLE])
            if cursor.fetchone()[0] is None:
                return JsonResponse({"error": "Ожидается первый запуск сборщика."}, status=503)
            cursor.execute(LATEST)
            rows = cursor.fetchall()
            cursor.execute(HISTORY, [start, end])
            history = cursor.fetchall()
    except DatabaseError:
        return JsonResponse({"error": "Не удалось прочитать телеметрию из базы."}, status=503)
    return JsonResponse(snapshot(rows, history, day, now))
END_SCADA_FILE_0
cat > 'dashboard/templates/dashboard/live.html' <<'END_SCADA_FILE_1'
<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>JezSolar · Мониторинг СЭС</title>
<style>
:root {color-scheme:dark;--bg:#09131e;--panel:#101f2d;--line:#2a4052;--muted:#a4b6c5;--white:#eff6fb;--green:#69e9b0;--amber:#ffd58a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--white);font:15px/1.45 Arial,sans-serif;font-variant-numeric:tabular-nums}
header{border-bottom:1px solid var(--line)}header>div,main{max-width:1300px;margin:auto;padding:16px 32px}
header>div,.toolbar,.row,.chart-head,.footer{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap}
.brand{font-size:19px;letter-spacing:.04em;font-weight:bold}.brand span{color:var(--green)}
main{padding-top:28px;padding-bottom:35px}h1,h2,p{margin:0}h1{font-size:clamp(27px,4vw,45px);letter-spacing:-.04em}h2{font-size:19px}
.muted,label,th,.unit,.footer{color:var(--muted)}.pill{display:inline-flex;align-items:center;gap:8px;border:1px solid var(--line);border-radius:20px;padding:7px 12px}
.pill:before{content:"";width:8px;height:8px;border-radius:100%;background:currentColor}.good{color:var(--green)}.warning{color:var(--amber)}
.metrics{display:grid;grid-template-columns:1.2fr 1.1fr .9fr;gap:14px;margin:22px 0 16px}
.card,section{border:1px solid var(--line);border-radius:12px;background:var(--panel)}
.card{padding:18px 22px}.value{font-size:clamp(27px,3vw,44px);line-height:1.3;letter-spacing:-.035em;font-weight:650}.unit{font-size:16px;margin-left:5px}
section{padding:18px 22px;margin:14px 0}input,button{font:inherit;background:#162b3d;color:var(--white);border:1px solid #456176;border-radius:6px;padding:6px 10px}
button{cursor:pointer}button:hover,button:focus,input:focus{border-color:var(--green)}button:focus-visible,input:focus-visible,summary:focus-visible{outline:2px solid var(--green)}
.chart{width:100%;height:208px;display:block;margin:12px 0 0}.chart text{fill:var(--muted);font:12px Arial,sans-serif}
.empty{color:var(--muted);padding:30px 0;text-align:center}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;white-space:nowrap}th,td{padding:11px 9px;text-align:right;border-bottom:1px solid var(--line)}
th:first-child,td:first-child{text-align:left}th{font-size:13px;font-weight:500}tbody tr:last-child td{border-bottom:0}.device{font-weight:600}
details{border-top:1px solid var(--line);margin-top:10px;padding-top:10px}summary{cursor:pointer;color:var(--muted);width:fit-content}.archive{max-height:250px}
.footer{font-size:13px;margin-top:15px}#error{padding:10px 0;color:var(--amber)}[hidden]{display:none!important}
@media(max-width:700px){header>div,main{padding-left:14px;padding-right:14px}.metrics{gap:8px;grid-template-columns:1fr 1fr}.card:last-child{grid-column:1/-1}.card,section{padding:13px}.chart{height:176px}.row{gap:8px}th,td{padding:9px 6px}}
</style>
</head>
<body data-api="{% url 'dashboard:data' %}">
<header><div><strong class="brand">SOLAR <span>SCADA</span></strong><span class="muted">Мониторинг станции</span></div></header>
<main>
<div class="toolbar"><div><h1>JezSolar</h1><p class="muted">Солнечная электростанция · 1,2 МВт</p></div>
<span id="status" class="pill" role="status">Загрузка</span></div>
<div id="error" role="alert" hidden></div>
<div class="metrics">
<div class="card"><div class="muted">Активная мощность</div><span id="power" class="value good">—</span><span class="unit">кВт</span></div>
<div class="card"><div class="muted">Выработка за день замера</div><span id="energy" class="value">—</span><span class="unit">кВт·ч</span></div>
<div class="card"><div class="muted">Инверторы в последнем опросе</div><span id="count" class="value">—</span><span class="unit">из 6</span></div>
</div>
<section>
<div class="toolbar"><h2>Последний опрос</h2><span class="muted" id="latest">—</span></div>
<div class="scroll"><table><thead><tr><th>Инвертор</th><th>Время замера</th><th>Мощность, кВт</th><th>За сутки, кВт·ч</th><th>Всего, кВт·ч</th></tr></thead><tbody id="devices"></tbody></table></div>
</section>
<section>
<div class="chart-head"><h2>История мощности</h2><div class="row"><label for="day">Дата</label><input id="day" type="date"><button type="button" id="today">Сегодня</button></div></div>
<p class="muted">Сумма шести инверторов, кВт · шаг опроса 10 минут</p>
<svg id="chart" class="chart" aria-label="История активной мощности станции" role="img" hidden></svg>
<p class="empty" id="empty">Загрузка истории…</p>
<details><summary>Показания по интервалам</summary><div class="scroll archive"><table><thead><tr><th>Начало интервала</th><th>Инверторы</th><th>Мощность, кВт</th></tr></thead><tbody id="history"></tbody></table></div></details>
</section>
<div class="footer"><span>Местное время станции</span><span>Обновление экрана каждые 30 секунд</span></div>
<noscript>Для отображения показаний включите JavaScript.</noscript>
</main>
<script>
"use strict";
const el = id => document.getElementById(id);
const fmt = (v, n) => v == null ? "—" : Number(v).toLocaleString("ru-RU", {minimumFractionDigits:n, maximumFractionDigits:n});
let chosen = "", revision = 0, series = [];
function row(parent, values) {
  const tr = parent.insertRow();
  values.forEach(value => { tr.insertCell().textContent = value; });
}
function status(label, style) {
  el("status").textContent=label;
  el("status").className="pill "+style;
}
function svg(tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key,value] of Object.entries(attributes)) node.setAttribute(key,value);
  if (text!=null) node.textContent=text;
  return node;
}
function draw(records) {
  const chart=el("chart"), empty=el("empty");
  chart.replaceChildren();
  const points=records.filter(r=>r.kw!=null);
  chart.toggleAttribute("hidden",!points.length); empty.hidden=!!points.length;
  if (!points.length) {
    empty.textContent=records.length ? "В этот день пока нет полного опроса шести инверторов." : "За выбранную дату записей нет.";
    return;
  }
  const width=Math.max(300,chart.clientWidth), height=chart.clientHeight || 208;
  chart.setAttribute("viewBox","0 0 "+width+" "+height);
  const mins=t=>Number(t.slice(0,2))*60+Number(t.slice(3));
  const start=Math.max(0,mins(records[0].time)-10), end=Math.min(1440,mins(records[records.length-1].time)+10);
  const pmax=Math.max(1,...points.map(p=>Number(p.kw))), pmin=Math.min(0,...points.map(p=>Number(p.kw)));
  const quantum=pmax>500?200:pmax>100?50:pmax>10?10:1;
  const top=Math.ceil(pmax/quantum)*quantum, bottom=Math.floor(pmin/quantum)*quantum;
  const x=m=>55+(m-start)/(end-start)*(width-74), y=v=>12+(top-v)/(top-bottom)*(height-42);
  [bottom,(top+bottom)/2,top].forEach(v=>{
    chart.append(svg("line",{x1:55,x2:width-19,y1:y(v),y2:y(v),stroke:"#304658"}));
    chart.append(svg("text",{x:48,y:y(v)+4,"text-anchor":"end"},fmt(v,Number.isInteger(v)?0:1)));
  });
  for(const [m,anchor] of [[start,"start"],[Math.round((end+start)/2),"middle"],[end,"end"]]){
    const time=String(Math.floor(m/60)).padStart(2,"0")+":"+String(m%60).padStart(2,"0");
    chart.append(svg("text",{x:x(m),y:height-4,"text-anchor":anchor},time));
  }
  let last=null;
  for (const p of points) {
    const m=mins(p.time), v=Number(p.kw);
    if(last && m-last.m===10) chart.append(svg("line",{x1:x(last.m),x2:x(m),y1:y(last.v),y2:y(v),stroke:"#69e9b0","stroke-width":2}));
    const dot=svg("circle",{cx:x(m),cy:y(v),r:points.length>50?2.2:4,fill:"#69e9b0"});
    dot.append(svg("title",{},p.time+" · "+fmt(v,3)+" кВт")); chart.append(dot);
    last={m,v};
  }
}
function render(data) {
  el("error").hidden=true;
  if(!chosen) el("day").value=data.day;
  el("latest").textContent=data.latest || "Нет замеров";
  el("power").textContent=fmt(data.power,3); el("energy").textContent=fmt(data.energy,2);
  el("count").textContent=data.count;
  if(!data.latest) status("Ожидаем первый опрос","warning");
  else if(data.stale) status("Данные устарели","warning");
  else if(data.count<6) status("Неполный опрос","warning");
  else status("Свежие данные","good");
  el("devices").replaceChildren();
  data.devices.forEach(d=>row(el("devices"),[d.name,d.time||"—",fmt(d.kw,3),fmt(d.daily,2),fmt(d.total,2)]));
  el("history").replaceChildren();
  for (const r of [...data.history].reverse()) row(el("history"),[r.time,r.count+"/6",fmt(r.kw,3)]);
  series=data.history; draw(series);
}
async function refresh() {
  const mine=++revision;
  try {
    const url=new URL(document.body.dataset.api,location.href);
    if(chosen) url.searchParams.set("date",chosen);
    const result=await fetch(url,{cache:"no-store"});
    if(mine!==revision) return;
    if(result.status===403){location.reload();return;}
    if(!result.ok) {
      const reason=await result.json().catch(()=>({}));
      throw new Error(reason.error||"Сервер не вернул показания.");
    }
    const data=await result.json(); if(mine===revision) render(data);
  } catch(err) {
    if(mine!==revision) return;
    status("Нет обновления","warning");
    el("error").hidden=false; el("error").textContent=err.message;
    el("devices").replaceChildren(); el("history").replaceChildren();
    for(const k of ["power","energy","count","latest"]) el(k).textContent="—";
    series=[]; draw(series); el("empty").textContent="История временно недоступна.";
  }
}
el("day").addEventListener("change",()=>{chosen=el("day").value;refresh();});
el("today").addEventListener("click",()=>{chosen="";refresh();});
window.addEventListener("resize",()=>{if(series.length)draw(series);});
refresh(); setInterval(refresh,30000);
</script>
</body>
</html>
END_SCADA_FILE_1
cat > 'dashboard/tests.py' <<'END_SCADA_FILE_2'
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase

from .live import LOCAL, UNITS, data, overview, snapshot


class TelemetryTests(SimpleTestCase):
    def test_partial_and_zero_samples(self):
        slot = datetime(2026, 12, 2, 13, tzinfo=LOCAL)
        rows = [(slot, unit, slot, Decimal("0"), Decimal("1.2"), Decimal("5")) for unit in UNITS]
        complete = snapshot(rows, [(slot, 6, 0)], slot.date(), slot)
        self.assertEqual(complete["power"], 0)
        self.assertEqual(complete["energy"], Decimal("7.2"))
        self.assertFalse(complete["stale"])
        partial = snapshot(rows[:-1], [(slot, 5, 0)], slot.date(), slot + timedelta(minutes=16))
        self.assertIsNone(partial["power"])
        self.assertIsNone(partial["history"][0]["kw"])
        self.assertTrue(partial["stale"])
        self.assertIsNone(partial["devices"][-1]["kw"])

    def test_access_and_date_validation(self):
        req = RequestFactory().get("/data/", {"date": "invalid"})
        req.user = AnonymousUser()
        self.assertEqual(data(req).status_code, 403)
        self.assertEqual(overview(req).status_code, 302)
        req.user = SimpleNamespace(is_authenticated=True)
        self.assertEqual(data(req).status_code, 400)
        self.assertContains(overview(req), "JezSolar")
END_SCADA_FILE_2
cat > 'dashboard/urls.py' <<'END_SCADA_FILE_3'
from django.urls import path

from . import live
from .views import dashboard

app_name = "dashboard"

urlpatterns = [
    path("", live.overview, name="home"),
    path("data/", live.data, name="data"),
    path("demo/", dashboard, name="demo"),
]
END_SCADA_FILE_3
cat > 'preview.py' <<'END_SCADA_FILE_4'
"""Run a session-only dashboard with the site's existing Django installation."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler

import django

PRIVATE = Path(__file__).resolve().parent
PROJECT = Path("/opt/solar_scada/app")
ADDRESS = os.environ["JEZSOLAR_LOGGER_HOST"]
TIMER = "jezsolar-telemetry.timer"
URL = "http://127.0.0.1:8002/"


def running_timer():
    check = subprocess.run(["systemctl", "is-active", "--quiet", TIMER], check=False)
    return check.returncode == 0


def stop(signum, frame):
    raise KeyboardInterrupt


def check_data():
    from django.db import connection
    from django.test import RequestFactory
    from dashboard.live import overview, data
    from dashboard import live

    if not Path(live.__file__).resolve().is_relative_to(PRIVATE):
        raise RuntimeError("Django загрузил другой экземпляр dashboard.")
    request = RequestFactory().get("/", HTTP_HOST="127.0.0.1")
    request.user = SimpleNamespace(is_authenticated=True)
    try:
        if overview(request).status_code != 200:
            raise RuntimeError("Ошибка шаблона SCADA.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            if cursor.fetchone()[0] != "solar_scada":
                raise RuntimeError("Для теста нужна база solar_scada.")
        reply = data(request)
        result = json.loads(reply.content)
        if reply.status_code != 200:
            raise RuntimeError(result["error"])
        print(f"Из PostgreSQL: {result['latest']}, {result['count']}/6, мощность {result['power']} кВт", flush=True)
    finally:
        connection.close()


def stop_child(child):
    if child is not None and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def main():
    django.setup()
    check_data()
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, stop)
    web = poll = None
    try:
        web = subprocess.Popen([
            sys.executable, "-m", "gunicorn", "--chdir", str(PRIVATE), "--bind", "127.0.0.1:8002",
            "--workers", "1", "--threads", "2", "config.wsgi:application",
        ])
        opener = build_opener(ProxyHandler({}))
        for _ in range(70):
            if web.poll() is not None:
                raise RuntimeError("Веб-сервер завершился. Проверь сообщение Gunicorn выше.")
            try:
                opener.open(URL + "data/", timeout=1).close()
            except HTTPError as exc:
                if exc.code == 403:
                    break
            except OSError:
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError("Страница SCADA не ответила на порту 8002.")
        print("SCADA готова. Открой http://127.0.0.1:8002/ через туннель PuTTY. Остановка: Ctrl+C.", flush=True)
        next_poll = 0
        while web.poll() is None:
            if poll is not None and poll.poll() is not None:
                if poll.returncode:
                    print("Опрос завершился с пропусками. Следующая попытка в следующую десятиминутку.", flush=True)
                poll = None
            now = time.time()
            if poll is None and now >= next_poll:
                next_poll = (int(now) // 600 + 1) * 600
                if running_timer():
                    print("Сбор выполняет действующий таймер.", flush=True)
                else:
                    poll = subprocess.Popen([
                        sys.executable, "-u", str(PRIVATE / "collector.py"), ADDRESS, "--cycles", "1",
                    ], cwd=PROJECT, env={**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings"})
            time.sleep(0.5)
        raise RuntimeError("Веб-сервер завершился.")
    finally:
        stop_child(poll)
        stop_child(web)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Тестовая SCADA остановлена.", flush=True)
END_SCADA_FILE_4
cat > 'preview_urls.py' <<'END_SCADA_FILE_5'
from pathlib import Path

from django.contrib import admin
from django.urls import path
from django.views.static import serve

from config.urls import urlpatterns as project_urls

urlpatterns = [
    path("static/admin/<path:path>", serve, {
        "document_root": Path(admin.__file__).parent / "static" / "admin",
    }),
    *project_urls,
]
END_SCADA_FILE_5
cat > 'preview_settings.py' <<'END_SCADA_FILE_6'
from config.settings import *

DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
SESSION_COOKIE_NAME = "jezsolar_preview_session"
CSRF_COOKIE_NAME = "jezsolar_preview_csrf"
ROOT_URLCONF = "preview_urls"
END_SCADA_FILE_6
cat > 'collector.py' <<'END_SCADA_FILE_7'
"""Two live SCADA polls, ten minutes apart. Run from the Django project directory."""
import argparse
import os
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

UNITS = {2: "COM1-12", 1: "COM1-13", 3: "COM1-14",
         5: "COM2-12", 4: "COM2-13", 6: "COM2-14"}
LOCAL_ZONE = ZoneInfo("Asia/Almaty")
PERIOD_SECONDS = 600

CREATE_TABLE = """
    CREATE TABLE IF NOT EXISTS telemetry_jezsolar_pilot (
        slot_start TIMESTAMPTZ NOT NULL,
        unit_id SMALLINT NOT NULL,
        observed_at TIMESTAMPTZ NOT NULL,
        active_power_kw NUMERIC(12, 3) NOT NULL,
        daily_energy_kwh NUMERIC(14, 2) NOT NULL,
        total_energy_kwh NUMERIC(14, 2) NOT NULL,
        PRIMARY KEY (slot_start, unit_id)
    )
"""
INSERT_READING = """
    INSERT INTO telemetry_jezsolar_pilot
        (slot_start, unit_id, observed_at, active_power_kw, daily_energy_kwh, total_energy_kwh)
    VALUES (%s, %s, %s, %s, %s, %s)
    ON CONFLICT (slot_start, unit_id) DO NOTHING
"""
SELECT_SLOT = """
    SELECT unit_id, observed_at, active_power_kw, daily_energy_kwh, total_energy_kwh
    FROM telemetry_jezsolar_pilot WHERE slot_start = %s ORDER BY unit_id
"""


def read_value(client, unit_id, address, scale, signed=False):
    reply = client.read_holding_registers(address, count=2, device_id=unit_id)
    if reply.isError():
        raise ValueError(f"регистр {address}: {reply}")
    if len(reply.registers) != 2:
        raise ValueError(f"регистр {address}: ожидалось два слова")
    high, low = reply.registers
    value = (high << 16) | low
    invalid = (0x80000000, 0x7fffffff) if signed else (0xffffffff,)
    if value in invalid:
        raise ValueError(f"регистр {address}: показание недоступно")
    if signed and value >= 0x80000000:
        value -= 1 << 32
    return Decimal(value) / scale


def poll(client, connection, atomic, communication_errors):
    started = datetime.now(timezone.utc)
    slot = started.replace(minute=(started.minute // 10) * 10, second=0, microsecond=0)
    print(f"Опрос начат {started.astimezone(LOCAL_ZONE):%F %T}, интервал {slot.astimezone(LOCAL_ZONE):%H:%M}", flush=True)
    samples = []
    try:
        if not client.connect():
            raise OSError("нет соединения с логгером")
        for unit_id, name in UNITS.items():
            try:
                power = read_value(client, unit_id, 32080, 1000, signed=True)
                daily = read_value(client, unit_id, 32114, 100)
                total = read_value(client, unit_id, 32106, 100)
            except communication_errors as exc:
                print(f"{name}: пропуск ({exc})", flush=True)
                continue
            samples.append((slot, unit_id, datetime.now(timezone.utc), power, daily, total))
    except communication_errors as exc:
        print(f"SmartLogger: {exc}", flush=True)
    finally:
        client.close()

    inserted = 0
    with atomic(), connection.cursor() as cur:
        for sample in samples:
            cur.execute(INSERT_READING, sample)
            inserted += cur.rowcount
    # A new query after commit is the acceptance check, including idempotent reruns.
    with connection.cursor() as cur:
        cur.execute(SELECT_SLOT, [slot])
        stored = cur.fetchall()
    for uid, observed, power, daily, total in stored:
        print(f"{observed.astimezone(LOCAL_ZONE):%T} {UNITS[uid]} | {power:.3f} кВт | "
              f"за день {daily:.2f} кВт·ч | всего {total:.2f} кВт·ч")
    print(f"Получено {len(samples)}/6 | новых строк {inserted} | из базы {len(stored)}/6", flush=True)
    return len(samples) == len(stored) == len(UNITS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", help="LAN-адрес SmartLogger")
    parser.add_argument("--cycles", type=int, choices=(1, 2), default=2)
    args = parser.parse_args()

    sys.path.insert(0, os.getcwd())
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.db import connection, transaction
    from pymodbus.client import ModbusTcpClient
    from pymodbus.exceptions import ModbusException

    if connection.vendor != "postgresql":
        parser.exit(1, "Проверь настройки подключения Django к PostgreSQL.\n")
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
            if db != "solar_scada":
                parser.exit(1, f"Пилот рассчитан на БД solar_scada. Django подключён к {db}.\n")
            cur.execute(CREATE_TABLE)
        print(f"База {db}, таблица telemetry_jezsolar_pilot", flush=True)
        successful = True
        for cycle in range(args.cycles):
            cycle_start = time.monotonic()
            client = ModbusTcpClient(args.host, port=502, timeout=3, retries=0)
            complete = poll(client, connection, transaction.atomic, (ModbusException, OSError, ValueError))
            successful = successful and complete
            if cycle + 1 < args.cycles:
                print("Следующий опрос через 10 минут от начала первого. Ctrl+C завершает тест.", flush=True)
                time.sleep(max(0, cycle_start + PERIOD_SECONDS - time.monotonic()))
        return 0 if successful else 1
    finally:
        connection.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nТест остановлен.")
END_SCADA_FILE_7
sha256sum --status -c - <<'END_SCADA_HASH'
2aa2c2556c0924572a8e0cfad7aa32c2af95634e458f7b48c19a4406ba3e57ea  dashboard/live.py
6a77dbce77b757ea0fdebd69b0c323cbf16735507ab23e28239705e804525bb2  dashboard/templates/dashboard/live.html
f8a94d31373aee7c58d86977765e690c15c78af93449c795192aafcb213f8421  dashboard/tests.py
59b519ee7b9c42423ccd076cd622d94974eb0e97bda4e22a3cf0d9ac1c855f3a  dashboard/urls.py
4ab84e306c3f3ee30864b774929ea7c5e338854aa04aeff335354aa923a40330  preview.py
49468765adca1ecb45e6fb44d8a23ebcbffc7d8d01a3284c55fa3062e1d8c95d  preview_urls.py
b8d21081191a707d54ec35b36b3fa6cf2e6f9bf608b41b772ef7dd41dcb594da  preview_settings.py
8e6a367792eb2edc5bfbb035163ce3aeb67fbf03ac9d8d653e7d6fb54197bda6  collector.py
END_SCADA_HASH
export PYTHONPATH="$preview:$app" DJANGO_SETTINGS_MODULE=preview_settings PYTHONDONTWRITEBYTECODE=1
"$py" - <<'PORT_CHECK'
import socket
with socket.socket() as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", 8002))
    except OSError:
        raise SystemExit("Порт 8002 уже занят. Оставь запущенный экземпляр открытым.")
PORT_CHECK
"$py" -m django check
"$py" -u preview.py
JEZSOLAR_SCADA_SESSION
