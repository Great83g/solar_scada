from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db import DatabaseError, connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from . import live
from .report import workbook

MAIN_CHANNELS = (
    (100, "Солнечная иррадиация", "Solar Sensor;solar_irradiance"),
    (122, "Температура панелей", "PV_TEMP;temperature"),
    (124, "Температура воздуха", "Air Temperature RW;temperature"),
    (126, "Влажность воздуха", "Air Humidity RAW;humidity"),
    (130, "Скорость ветра", "Wind Speed RAW;wind_speed"),
)
MAIN = {register: archive for register, _, archive in MAIN_CHANNELS}
UNVERIFIED = {98, 102, 104, 106, 108, 110, 112, 114, 116, 118, 120, 128}


def local_stamp(value):
    return value.astimezone(live.LOCAL).isoformat(timespec="seconds")


def live_channels(cursor):
    cursor.execute("""
        SELECT input_register, measurement, unit, reported_value, quality, observed_at
        FROM telemetry_jezsolar_meteo
        WHERE slot_start = (SELECT max(slot_start) FROM telemetry_jezsolar_meteo)
        ORDER BY input_register
    """)
    return [
        {"register": address, "label": label, "unit": unit, "value": value,
         "quality": "scale_unverified" if address in UNVERIFIED and quality == "reported" else quality,
         "observed": local_stamp(observed), "archive": MAIN.get(address, "")}
        for address, label, unit, value, quality, observed in cursor.fetchall()
    ]


@login_required(login_url="admin:login")
@require_GET
def overview(request):
    return render(request, "dashboard/meteo.html", {"main_channels": MAIN_CHANNELS})


@login_required(login_url="admin:login")
@require_GET
@never_cache
def latest(request):
    try:
        with connection.cursor() as cursor:
            readings = live_channels(cursor)
    except DatabaseError:
        readings = []
    return JsonResponse({"channels": readings,
                         "today": timezone.now().astimezone(live.LOCAL).date().isoformat()})


def selection(request):
    today = timezone.now().astimezone(live.LOCAL).date()
    start, end, _, _ = live.selection(request.GET, today)
    return start, end


def series(request):
    start, end = selection(request)
    with connection.cursor() as cursor:
        readings = live_channels(cursor)
        choices = {row["register"]: row for row in readings}
        cursor.execute("""
            SELECT DISTINCT channel, kind, aggregation, interval_seconds, unit
            FROM jezsolar_meteo_archive WHERE device = 'D222152'
            ORDER BY channel, kind, aggregation, interval_seconds, unit
        """)
        archive = [list(row) for row in cursor.fetchall()]
        raw_register = request.GET.get("register", "100")
        register = int(raw_register) if raw_register else None
        if register is not None and not 98 <= register <= 140:
            raise ValueError("Неизвестный канал Live.")
        default_channel = MAIN.get(register)
        channel = request.GET.get("channel", default_channel or "")
        kind = request.GET.get("kind", "statistics")
        aggregation = request.GET.get("aggregation", "Avg")
        step = int(request.GET.get("seconds", "600"))
        if not 0 <= step <= 86400:
            raise ValueError("Некорректный интервал.")
        cursor.execute("""
            SELECT slot, value, quality, unit, source
            FROM jezsolar_meteo_archive
            WHERE device = 'D222152' AND channel = %s AND kind = %s
              AND aggregation = %s AND interval_seconds = %s
              AND slot >= %s AND slot < %s ORDER BY slot LIMIT 100001
        """, [channel, kind, aggregation, step, start, end])
        archived = cursor.fetchall()
        if len(archived) > 100000:
            raise ValueError("Для первичных измерений выберите более короткий период.")
        cursor.execute("""
            SELECT slot_start, reported_value, quality, unit, observed_at
            FROM telemetry_jezsolar_meteo
            WHERE input_register = %s AND slot_start >= %s AND slot_start < %s ORDER BY slot_start
        """, [register, start, end])
        current = cursor.fetchall()
        has_power, has_power_archive = live.available_tables(cursor)
        power = live.read_history(cursor, start, end, 10, has_power_archive, has_power)[0]
    rows = []
    for stamp, value, quality, unit, source in archived:
        rows.append({"slot": local_stamp(stamp), "observed": None, "value": value, "unit": unit,
                     "quality": quality, "source": kind, "aggregation": aggregation, "file": source})
    for stamp, value, quality, unit, observed in current:
        rows.append({"slot": local_stamp(stamp), "observed": local_stamp(observed), "value": value,
                     "unit": unit, "quality": "scale_unverified" if register in UNVERIFIED and quality == "reported" else quality,
                     "source": "live", "aggregation": "", "file": ""})
    rows.sort(key=lambda row: (row["slot"], row["source"]))
    start_day = start.date().isoformat()
    end_day = (end.date() - timedelta(days=1)).isoformat()
    statistics_slots = {row["slot"] for row in rows if row["source"] == "statistics"}
    live_slots = {row["slot"] for row in rows if row["source"] == "live"}
    return {"coverage": {"statistics_only": len(statistics_slots - live_slots),
                         "live_only": len(live_slots - statistics_slots),
                         "both": len(statistics_slots & live_slots),
                         "without_samples": max(0, int((end - start).total_seconds() // 600)
                                                - len(statistics_slots | live_slots)) if step == 600 else None},
            "from": start_day, "to": end_day, "channels": readings, "archive": archive,
            "label": choices.get(register, {}).get("label") if register is not None else channel,
            "unit": choices.get(register, {}).get("unit", rows[0]["unit"] if rows else ""),
            "rows": rows, "seconds": step,
            "power": [{"slot": local_stamp(slot), "value": kw if count == 6 else None, "source": source}
                      for slot, count, kw, source in power] if register == 100 else []}


@login_required(login_url="admin:login")
@require_GET
@never_cache
def history(request):
    try:
        return JsonResponse(series(request))
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except DatabaseError:
        return JsonResponse({"error": "Метеоданные временно недоступны."}, status=503)


@login_required(login_url="admin:login")
@require_GET
@never_cache
def export(request):
    try:
        result = series(request)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except DatabaseError:
        return JsonResponse({"error": "Метеоданные временно недоступны."}, status=503)

    def rows():
        yield ("Интервал UTC+5", "Замер UTC+5", "Канал", "Значение", "Единица",
               "Тип данных", "Агрегация", "Качество", "SHA-256 источника")
        for row in result["rows"]:
            yield (row["slot"], row["observed"], result["label"] or "Метеоканал", row["value"], row["unit"],
                   row["source"], row["aggregation"], row["quality"], row["file"])
        for row in result["power"]:
            yield (row["slot"], None, "Мощность станции", row["value"], "кВт",
                   row["source"], "", "reported" if row["value"] is not None else "missing", "")

    response = HttpResponse(workbook(rows()),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="JezSolar_D222152_{result["from"]}_{result["to"]}.xlsx"'
    return response
