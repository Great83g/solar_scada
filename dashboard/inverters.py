from datetime import date, datetime, time, timedelta
from pathlib import Path

from django.db import DatabaseError, connection
from django.http import FileResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from . import live



@require_GET
def sun2000_photo(request):
    # Product photograph from Huawei FusionSolar's SUN2000-215KTL-H0 datasheet.
    path = Path(__file__).with_name("assets") / "sun2000-215ktl-h0.webp"
    response = FileResponse(path.open("rb"), content_type="image/webp")
    response["Cache-Control"] = "public, max-age=86400"
    return response

def archive_counters(cursor, name, start, end):
    columns = live.inverter_archive_columns(cursor)
    daily = next((columns[key] for key in ("eackwh", "dailyenergykwh") if key in columns), None)
    total = next((columns[key] for key in ("eactotalkwh", "eactotal", "totalenergykwh") if key in columns), None)
    if daily is None and total is None:
        return None
    cursor.execute("""
        SELECT observed_at, cells ->> %s::integer, cells ->> %s::integer
        FROM telemetry_jezsolar_archive_rows
        WHERE dataset = %s AND device_key = %s AND observed_at >= %s AND observed_at < %s
        ORDER BY observed_at DESC
    """, [daily, total, live.RAW_INVERTERS, name, start, end])
    readings = {}
    for stamp, daily_value, total_value in cursor.fetchall():
        pair = live.archive_number(daily_value), live.archive_number(total_value)
        readings.setdefault(stamp, set()).add(pair)
    for stamp, pairs in readings.items():
        if len(pairs) == 1:
            daily_value, total_value = next(iter(pairs))
            if daily_value is not None or total_value is not None:
                return stamp, daily_value, total_value
    return None


@require_GET
@never_cache
def day(request, unit):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Требуется вход."}, status=403)
    name = live.UNITS.get(unit)
    if name is None:
        return JsonResponse({"error": "Инвертор не найден."}, status=404)
    try:
        chosen = request.GET.get("date")
        selected = date.fromisoformat(chosen) if chosen else timezone.now().astimezone(live.LOCAL).date()
        start = datetime.combine(selected, time.min, live.LOCAL)
        end = start + timedelta(days=1)
    except (ValueError, OverflowError):
        return JsonResponse({"error": "Проверьте дату."}, status=400)
    try:
        with connection.cursor() as cursor:
            has_live, has_archive = live.available_tables(cursor)
            counters = None
            online, archived = {}, {}
            if has_live:
                cursor.execute(f"""
                    SELECT slot_start, observed_at, active_power_kw, daily_energy_kwh, total_energy_kwh
                    FROM {live.TABLE} WHERE unit_id = %s AND slot_start >= %s AND slot_start < %s
                    ORDER BY slot_start DESC
                """, [unit, start, end])
                rows = cursor.fetchall()
                online = {slot: kw for slot, _, kw, _, _ in rows}
                if rows:
                    _, observed, _, daily, total = rows[0]
                    counters = observed, daily, total
            if has_archive:
                archived = live.archived_inverters(cursor, start, end, 10)
                archive_latest = archive_counters(cursor, name, start, end)
                if archive_latest and (counters is None or archive_latest[0] > counters[0]):
                    counters = archive_latest
    except DatabaseError:
        return JsonResponse({"error": "Не удалось прочитать телеметрию инвертора."}, status=503)

    points = []
    for slot, *_ in live.complete_slots([], start, end, 10):
        kw = online.get(slot, archived.get((slot, name)))
        points.append({"time": slot.astimezone(live.LOCAL).strftime("%H:%M"), "kw": kw})
    observed, daily, total = counters or (None, None, None)
    return JsonResponse({
        "id": unit, "name": name, "date": selected.isoformat(), "points": points,
        "daily": daily, "total": total,
        "observed": observed.astimezone(live.LOCAL).strftime("%d.%m.%Y %H:%M:%S") if observed else None,
    })
