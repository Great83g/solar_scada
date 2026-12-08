import json
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from django.apps import apps
from django.contrib.auth.decorators import login_required
from django.db import DatabaseError, connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

LOCAL = ZoneInfo("Asia/Almaty")
UNITS = {2: "COM1-12", 1: "COM1-13", 3: "COM1-14",
         5: "COM2-12", 4: "COM2-13", 6: "COM2-14"}
# FusionSolar lists 215KTL-H0 for all six installed Modbus unit IDs.
INVERTER_MODELS = dict.fromkeys((1, 2, 3, 4, 5, 6), "SUN2000-215KTL-H0")
TABLE = "telemetry_jezsolar_pilot"
FRESH_FOR = timedelta(minutes=15)
LATEST = """
    SELECT slot_start, unit_id, observed_at, active_power_kw, daily_energy_kwh, total_energy_kwh
    FROM telemetry_jezsolar_pilot
    WHERE unit_id BETWEEN 1 AND 6 AND slot_start = (
        SELECT MAX(slot_start) FROM telemetry_jezsolar_pilot WHERE unit_id BETWEEN 1 AND 6
    )
"""
HISTORY = """
    SELECT slot_start, COUNT(*), SUM(active_power_kw), {source}
    FROM {readings}
    WHERE slot_start >= %s AND slot_start < %s AND unit_id BETWEEN 1 AND 6
    GROUP BY slot_start ORDER BY slot_start
"""


ARCHIVE_HISTORY = """
    SELECT observed_at, CASE WHEN station_kw IS NOT NULL THEN 6 END, station_kw
    FROM telemetry_jezsolar_archive_rows
    WHERE dataset = 'station_10min.csv' AND observed_at >= %s AND observed_at < %s
    ORDER BY observed_at
"""


# The hourly archive stores the mean power calculated from the six energy counters.
ARCHIVE_HOURS = """
    SELECT r.observed_at, 6, (r.cells ->> (field.ord::int - 1))::numeric
    FROM telemetry_jezsolar_archive_files f
    CROSS JOIN LATERAL jsonb_array_elements_text(f.headers) WITH ORDINALITY AS field(label, ord)
    JOIN telemetry_jezsolar_archive_rows r ON r.dataset = 'station_hourly.csv'
    WHERE f.dataset = r.dataset AND field.label = 'power_kw'
        AND r.observed_at >= %s AND r.observed_at < %s
    ORDER BY r.observed_at
"""

LIVE_HOUR_INVERTERS = """
    WITH boundaries AS (
        SELECT slot_start, unit_id, total_energy_kwh, recovered
        FROM {readings}
        WHERE slot_start BETWEEN %s AND %s AND unit_id BETWEEN 1 AND 6
          AND EXTRACT(MINUTE FROM slot_start AT TIME ZONE 'Asia/Almaty') = 0
          AND observed_at >= slot_start AND observed_at < slot_start + interval '1 minute'
    )
    SELECT a.slot_start, a.unit_id, b.total_energy_kwh - a.total_energy_kwh AS kw,
           a.recovered AND b.recovered AS recovered,
           a.recovered OR b.recovered AS uses_archive
    FROM boundaries a JOIN boundaries b
      ON b.unit_id = a.unit_id AND b.slot_start = a.slot_start + interval '1 hour'
    WHERE b.total_energy_kwh >= a.total_energy_kwh
"""
LIVE_HOURS = f"""
    SELECT slot_start, count(*), sum(kw),
           CASE WHEN bool_and(recovered) THEN 'logger' WHEN bool_or(uses_archive) THEN 'mixed' ELSE 'live' END
    FROM ({LIVE_HOUR_INVERTERS}) AS hourly
    GROUP BY slot_start ORDER BY slot_start
"""


HISTORY_SOURCE = """CASE WHEN bool_and(recovered) THEN 'logger'
                          WHEN bool_or(recovered) THEN 'mixed' ELSE 'live' END"""


def history_input(cursor):
    cursor.execute("SELECT to_regclass('jezsolar_history_samples')")
    if cursor.fetchone()[0] is not None:
        return "jezsolar_history_samples"
    return f"(SELECT *, false AS recovered FROM {TABLE}) AS readings"


def hourly_history(cursor, start, end, has_archive, has_live=True, readings=None):
    archive = []
    if has_archive:
        cursor.execute(ARCHIVE_HOURS, [start, end])
        archive = cursor.fetchall()
    if not has_live:
        return combine_history([], archive)
    cursor.execute(LIVE_HOURS.format(readings=readings or history_input(cursor)), [start, end])
    return combine_history(cursor.fetchall(), archive)


def combine_history(live, archive):
    slots = {r[0]: (*r, "archive") for r in archive}
    for r in live:
        if r[0] not in slots or r[1] == len(UNITS) or slots[r[0]][2] is None:
            slots[r[0]] = r if len(r) == 4 else (*r, "live")
    return sorted(slots.values())


@login_required(login_url="admin:login")
@require_GET
def overview(request):
    equipment = [(unit, name, INVERTER_MODELS.get(unit)) for unit, name in UNITS.items()]
    return render(request, "dashboard/live.html", {"inverter_units": equipment})


def snapshot(rows, history, day, now, previous_responses=None):
    readings = {unit: (observed, power, daily, total)
                for _, unit, observed, power, daily, total in rows}
    latest = max((r[0] for r in readings.values()), default=None)
    full = len(readings) == len(UNITS)
    devices = []
    previous_responses = previous_responses or {}
    for unit, name in UNITS.items():
        values = readings.get(unit)
        last_response = values[0] if values else previous_responses.get(unit)
        devices.append({
            "id": unit,
            "name": name,
            "fresh": values is not None and values[1] is not None and now - values[0] <= FRESH_FOR,
            "last_response": last_response.astimezone(LOCAL).strftime("%d.%m.%Y %H:%M:%S") if last_response else None,
            "time": values[0].astimezone(LOCAL).strftime("%H:%M:%S") if values else None,
            "kw": values[1] if values else None,
            "daily": values[2] if values else None,
            "total": values[3] if values else None,
        })
    return {
        "day": day.isoformat(),
        "today": now.astimezone(LOCAL).date().isoformat(),
        "latest": latest.astimezone(LOCAL).strftime("%d.%m.%Y %H:%M:%S") if latest else None,
        "stale": latest is not None and now - latest > FRESH_FOR,
        "count": len(readings),
        "power": sum(v[1] for v in readings.values()) if full else None,
        "energy": sum(v[2] for v in readings.values()) if full else None,
        "devices": devices,
        "history": [
            {"date": slot.astimezone(LOCAL).date().isoformat(),
             "time": slot.astimezone(LOCAL).strftime("%H:%M"), "count": count,
             "kw": power if count == len(UNITS) else None, "source": source[0] if source else "live"}
            for slot, count, power, *source in history
        ],
    }


def selection(query, today):
    interval = query.get("interval", "10")
    if interval not in ("10", "60"):
        raise ValueError("Доступны интервалы 10 и 60 минут.")
    try:
        explicit_range = "from" in query or "to" in query
        if explicit_range:
            first = date.fromisoformat(query.get("from", ""))
            last = date.fromisoformat(query.get("to", ""))
        else:
            first = last = date.fromisoformat(query["date"]) if "date" in query else today
        start = datetime.combine(first, time.min, LOCAL)
        end = datetime.combine(last + timedelta(days=1), time.min, LOCAL)
    except (ValueError, OverflowError):
        raise ValueError("Проверьте даты.") from None
    if first > last or (last - first).days >= 93:
        raise ValueError("Укажите период от 1 до 93 дней.")
    return start, end, int(interval), explicit_range


def read_history(cursor, start, end, interval, has_archive, has_live):
    readings = history_input(cursor) if has_live else None
    hours = hourly_history(cursor, start, end, has_archive, has_live, readings)
    if interval == 60:
        return hours, hours
    live_history, archived = [], []
    if has_live:
        cursor.execute(HISTORY.format(readings=readings, source=HISTORY_SOURCE), [start, end])
        live_history = cursor.fetchall()
    if has_archive:
        cursor.execute(ARCHIVE_HISTORY, [start, end])
        archived = cursor.fetchall()
    return combine_history(live_history, archived), hours


def complete_slots(history, start, end, interval):
    recorded = {record[0]: record for record in history}
    slot = start
    step = timedelta(minutes=interval)
    while slot < end:
        yield recorded.get(slot, (slot, None, None, None))
        slot += step


def available_tables(cursor):
    cursor.execute("SELECT to_regclass(%s), to_regclass(%s)",
                   [TABLE, "telemetry_jezsolar_archive_rows"])
    return tuple(value is not None for value in cursor.fetchone())


@require_GET
@never_cache
def data(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Требуется вход."}, status=403)
    now = timezone.now()
    today = now.astimezone(LOCAL).date()
    try:
        start, end, interval, explicit_range = selection(request.GET, today)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    try:
        with connection.cursor() as cursor:
            has_live, has_archive = available_tables(cursor)
            if not (has_live or has_archive):
                return JsonResponse({"error": "Ожидается первый запуск сборщика."}, status=503)
            rows = []
            previous_responses = {}
            if has_live:
                cursor.execute(LATEST)
                rows = cursor.fetchall()
                missing_units = list(UNITS.keys() - {row[1] for row in rows})
                if missing_units:
                    cursor.execute(f"""
                        SELECT missing.unit_id, last.observed_at
                        FROM unnest(%s::integer[]) AS missing(unit_id)
                        CROSS JOIN LATERAL (
                            SELECT observed_at FROM {TABLE}
                            WHERE unit_id = missing.unit_id ORDER BY slot_start DESC LIMIT 1
                        ) AS last
                    """, [missing_units])
                    previous_responses = dict(cursor.fetchall())
            history, hours = read_history(cursor, start, end, interval, has_archive, has_live)
    except DatabaseError:
        return JsonResponse({"error": "Не удалось прочитать телеметрию из базы."}, status=503)
    if explicit_range or "date" not in request.GET:
        history = complete_slots(history, start, end, interval)
    result = snapshot(rows, history, start.date(), now, previous_responses)
    verified = [kw for _, count, kw, _ in hours if count == len(UNITS) and kw is not None]
    result.update(interval_minutes=interval, energy_hours=len(verified),
                  energy_expected_hours=(end - start).days * 24,
                  history_energy_kwh=sum(verified) if verified else None,
                  date_from=start.date().isoformat(),
                  date_to=(end.date() - timedelta(days=1)).isoformat())
    if apps.is_installed("jezsolar_emissions"):
        from jezsolar_emissions.history import summary
        result["co2"] = summary(start, end, now)
    return JsonResponse(result)


def archive_number(value):
    try:
        number = Decimal(value.strip().replace(",", "."))
        return number if number.is_finite() else None
    except (AttributeError, InvalidOperation):
        return None


RAW_INVERTERS = "all_inverters_5min.csv"


def inverter_archive_columns(cursor):
    dataset = RAW_INVERTERS
    cursor.execute("SELECT headers FROM telemetry_jezsolar_archive_files WHERE dataset = %s", [dataset])
    header_row = cursor.fetchone()
    if not header_row:
        return {}
    headers = header_row[0]
    if isinstance(headers, str):
        headers = json.loads(headers)
    return {''.join(c for c in label.casefold() if c.isalnum()): index
            for index, label in enumerate(headers)}


def archived_inverters(cursor, start, end, interval):
    names = inverter_archive_columns(cursor)
    candidates = ("packw", "pkw", "activepowerkw") if interval == 10 else (
        "eactotalkwh", "eactotal", "totalenergykwh",
    )
    index = next((names[key] for key in candidates if key in names), None)
    if index is None:
        return {}

    # A missing hourly boundary can be recovered between identical counter readings.
    padding = timedelta(days=1) if interval == 60 else timedelta()
    cursor.execute("""
        SELECT observed_at, device_key, cells ->> %s
        FROM telemetry_jezsolar_archive_rows
        WHERE dataset = %s AND observed_at BETWEEN %s AND %s
        ORDER BY observed_at
    """, [index, RAW_INVERTERS, start - padding, end + padding])
    readings = defaultdict(lambda: defaultdict(set))
    for slot, device, text in cursor.fetchall():
        readings[device][slot].add(archive_number(text))

    result = {}
    for device, samples in readings.items():
        times = list(samples)
        def reading(slot):
            values = samples.get(slot)
            if values is not None:
                return next(iter(values)) if len(values) == 1 else None
            if interval == 60:
                position = bisect_left(times, slot)
                if 0 < position < len(times):
                    before, after = samples[times[position - 1]], samples[times[position]]
                    if before == after and len(before) == 1:
                        return next(iter(before))
            return None

        for slot, *_ in complete_slots([], start, end, interval):
            left = reading(slot)
            right = reading(slot + timedelta(minutes=5 if interval == 10 else 60))
            if left is None or right is None:
                continue
            if interval == 10:
                result[slot, device] = (left + right) / 2
            elif right >= left:
                result[slot, device] = right - left
    return result


def live_inverters(cursor, start, end, interval):
    readings = history_input(cursor)
    if interval == 60:
        query = "SELECT slot_start, unit_id, kw FROM (" + LIVE_HOUR_INVERTERS.format(readings=readings) + ") h"
    else:
        query = f"""
            SELECT slot_start, unit_id, active_power_kw FROM {readings}
            WHERE slot_start >= %s AND slot_start < %s AND unit_id BETWEEN 1 AND 6
        """
    cursor.execute(query, [start, end])
    return {(slot, UNITS[unit]): kw for slot, unit, kw in cursor.fetchall()}


@require_GET
@never_cache
def export_history(request):
    from .station_excel import history_workbook, solar_intervals

    if not request.user.is_authenticated:
        return JsonResponse({"error": "Требуется вход."}, status=403)
    try:
        start, end, interval, _ = selection(request.GET, timezone.now().astimezone(LOCAL).date())
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    try:
        with connection.cursor() as cursor:
            has_live, has_archive = available_tables(cursor)
            history, hours = read_history(cursor, start, end, interval, has_archive, has_live)
            sun = solar_intervals(cursor, start, end, interval)
            live = live_inverters(cursor, start, end, interval) if has_live else {}
            archive = archived_inverters(cursor, start, end, interval) if has_archive else {}
    except DatabaseError:
        return JsonResponse({"error": "Не удалось прочитать телеметрию из базы."}, status=503)

    energy = {slot: kw for slot, count, kw, _ in hours if count == len(UNITS) and kw is not None}

    def rows():
        yield ("Дата", "Время станции", "Станция, кВт",
               *(f"{name}, кВт" for name in UNITS.values()), "Полнота данных",
               "Иррадиация, Вт/м²", "Выработка за час, кВт·ч")
        for slot, count, power, source in complete_slots(history, start, end, interval):
            local = slot.astimezone(LOCAL)
            station = power if count == len(UNITS) else None
            primary, secondary = (archive, live) if source == "archive" else (live, archive)
            devices = [
                primary.get((slot, name)) if station is not None
                else primary.get((slot, name), secondary.get((slot, name)))
                for name in UNITS.values()
            ]
            if station is not None and all(value is not None for value in devices):
                quality = "Полные"
            elif station is not None or any(value is not None for value in devices):
                quality = "Неполные"
            else:
                quality = "Нет данных"
            yield (local.date().isoformat(), local.strftime("%H:%M"), station, *devices, quality,
                   sun.get(slot), energy.get(slot))

    response = HttpResponse(history_workbook(rows(), start.date(), end.date() - timedelta(days=1), interval),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    last = end.date() - timedelta(days=1)
    response["Content-Disposition"] = f'attachment; filename="JezSolar_{start.date()}_{last}_{interval}min.xlsx"'
    return response
