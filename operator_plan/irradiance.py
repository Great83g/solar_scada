from datetime import date, datetime
from functools import lru_cache
from io import BytesIO
from math import isfinite

from django.db import transaction
from .formats import TZ
from .models import IrradianceDay, MorningIssue


def valid_number(value):
    return type(value) in (int, float) and isfinite(value)


@lru_cache(maxsize=32)
def issued_sun(issue_id, digest):
    """Use the weather that was actually delivered in this immutable issue."""
    from openpyxl import load_workbook
    body = MorningIssue.objects.values_list("attachment", flat=True).get(pk=issue_id, sha256=digest)
    book = load_workbook(BytesIO(bytes(body)), read_only=True, data_only=True)
    days = {}
    try:
        if "forecast" not in book.sheetnames:
            return days
        rows = iter(book["forecast"].values)
        header = next(rows, ())
        if "timestamp" not in header or "irradiation_fc" not in header:
            return days
        ix, vx = header.index("timestamp"), header.index("irradiation_fc")
        for row in rows:
            stamp, value = row[ix], row[vx]
            if not isinstance(stamp, datetime) or not valid_number(value):
                continue
            local = stamp.astimezone(TZ) if stamp.tzinfo else stamp
            if not (local.minute or local.second or local.microsecond):
                days.setdefault(local.date(), [None] * 24)[local.hour] = value
        return days
    finally:
        book.close()


@transaction.atomic
def save_archive(payload):
    if (payload["station"], payload["scope"], payload["schema"], payload["unit"], payload["timezone"]) != (
        2, "main", 1, "W/m²", TZ.key
    ):
        raise ValueError("Неверные метаданные иррадиации InTech")
    rows = {}
    for key, hours in payload["days"].items():
        day = date.fromisoformat(key)
        if not isinstance(hours, list) or len(hours) != 24 or any(
            v is not None and not valid_number(v) for v in hours
        ):
            raise ValueError(f"Неверные почасовые значения иррадиации за {day}")
        rows[day] = hours
    count = sum(v is not None for hours in rows.values() for v in hours)
    if count != payload["count"] or not count:
        raise ValueError("Пустая или неполная выгрузка иррадиации")
    previous = dict(IrradianceDay.objects.values_list("day", "hours_wm2"))
    for day, hours in rows.items():
        if previous.get(day) != hours:
            IrradianceDay.objects.update_or_create(day=day, defaults={"hours_wm2": hours})
    removed = previous.keys() - rows.keys()
    if removed:
        IrradianceDay.objects.filter(day__in=removed).delete()
    return count


def measured_sun(cursor, start, end):
    """Read only the global solar sensor. Prefer its interval mean where available."""
    from dashboard.meteo import MAIN
    cursor.execute("SELECT to_regclass('telemetry_jezsolar_meteo'), to_regclass('jezsolar_meteo_archive')")
    live, archive = cursor.fetchone()
    samples = [None] * 144

    def collect():
        for stamp, value, unit in cursor.fetchall():
            if unit not in {"W/m²", "W/m2", "W/m^2", "Вт/м²"} or value is None:
                continue
            local = stamp.astimezone(TZ)
            number = float(value)
            if local.minute % 10 == 0 and not (local.second or local.microsecond) and isfinite(number):
                samples[local.hour * 6 + local.minute // 10] = number

    if live:
        cursor.execute("""SELECT slot_start, reported_value, unit FROM telemetry_jezsolar_meteo
            WHERE input_register=100 AND quality='reported' AND slot_start >= %s AND slot_start < %s""", [start, end])
        collect()
    if archive:
        cursor.execute("""SELECT slot, value, unit FROM jezsolar_meteo_archive
            WHERE device='D222152' AND channel=%s AND kind='statistics' AND aggregation='Avg'
              AND interval_seconds=600 AND quality='reported' AND slot >= %s AND slot < %s""", [MAIN[100], start, end])
        collect()
    return samples
