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


ARCHIVE_HISTORY = """
    SELECT observed_at, CASE WHEN station_kw IS NOT NULL THEN 6 END, station_kw
    FROM telemetry_jezsolar_archive_rows
    WHERE dataset = 'station_10min.csv' AND observed_at >= %s AND observed_at < %s
    ORDER BY observed_at
"""


def combine_history(live, archive):
    slots = {r[0]: (*r, "archive") for r in archive}
    for r in live:
        if r[0] not in slots or r[1] == len(UNITS) or slots[r[0]][2] is None:
            slots[r[0]] = (*r, "live")
    return sorted(slots.values())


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
             "kw": power if count == len(UNITS) else None, "source": source[0] if source else "live"}
            for slot, count, power, *source in history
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
            live_history = cursor.fetchall()
            cursor.execute("SELECT to_regclass(%s)", ["telemetry_jezsolar_archive_rows"])
            archived = []
            if cursor.fetchone()[0] is not None:
                cursor.execute(ARCHIVE_HISTORY, [start, end])
                archived = cursor.fetchall()
            history = combine_history(live_history, archived)
    except DatabaseError:
        return JsonResponse({"error": "Не удалось прочитать телеметрию из базы."}, status=503)
    return JsonResponse(snapshot(rows, history, day, now))
