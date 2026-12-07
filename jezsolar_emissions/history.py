"""Persist verified station-hour energy and its effective grid factor."""
from datetime import datetime, time, timedelta
from decimal import Decimal
import logging

from django.db import DatabaseError, connection, transaction
from django.db.models import Count, F, Q, Sum
from django.utils import timezone

from dashboard import live
from .models import EmissionHour, GridFactor, SyncState


SYNC_LOCK = 0x4A53434F32


def earliest_hour(cursor, has_live, has_archive):
    starts = []
    if has_live:
        cursor.execute("SELECT min(slot_start) FROM telemetry_jezsolar_pilot WHERE unit_id BETWEEN 1 AND 6")
        starts.append(cursor.fetchone()[0])
        cursor.execute("SELECT to_regclass('jezsolar_recovered_slots')")
        if cursor.fetchone()[0]:
            cursor.execute("SELECT min(slot_start) FROM jezsolar_recovered_slots WHERE unit_id BETWEEN 1 AND 6")
            starts.append(cursor.fetchone()[0])
    if has_archive:
        cursor.execute("SELECT min(observed_at) FROM telemetry_jezsolar_archive_rows WHERE dataset='station_hourly.csv'")
        starts.append(cursor.fetchone()[0])
    first = min((s for s in starts if s), default=None)
    if first:
        return first.astimezone(live.LOCAL).replace(minute=0, second=0, microsecond=0)


def reconcile(cursor, start, end, has_live, has_archive):
    recorded = EmissionHour.objects.filter(hour__gte=start, hour__lt=end)
    existing = {r.hour: (r.energy_kwh, r.source) for r in recorded}
    changes = []
    for hour, units, energy, source in live.hourly_history(cursor, start, end, has_archive, has_live):
        if units != len(live.UNITS) or energy is None:
            continue
        value = Decimal(str(energy))
        if not value.is_finite() or value < 0:
            continue
        value = value.quantize(Decimal("0.000001"))
        if existing.pop(hour, None) != (value, source):
            changes.append(EmissionHour(hour=hour, energy_kwh=value, source=source))
    if changes:
        EmissionHour.objects.bulk_create(changes, update_conflicts=True, unique_fields=["hour"],
            update_fields=["energy_kwh", "source", "factor", "avoided_kg"], batch_size=500)
    if existing:
        recorded.filter(hour__in=existing).delete()


@transaction.atomic
def apply_factors():
    # Serialize admin saves and repairs with the meter-history worker.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [SYNC_LOCK])
    updated = 0
    # Keep every published version. The last entry for a date is the applicable one.
    factors = {f.valid_from: f for f in GridFactor.objects.order_by("valid_from", "pk")}
    until = None
    for day, factor in reversed(factors.items()):
        since = datetime.combine(day, time.min, live.LOCAL)
        hours = EmissionHour.objects.filter(hour__gte=since)
        if until is not None:
            hours = hours.filter(hour__lt=until)
        updated += hours.exclude(factor=factor).update(factor=factor, avoided_kg=F("energy_kwh") * factor.kg_per_kwh)
        until = since
    return updated


@transaction.atomic
def sync(now=None, full=False):
    end = (now or timezone.now()).astimezone(live.LOCAL).replace(minute=0, second=0, microsecond=0)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [SYNC_LOCK])
        if not cursor.fetchone()[0]:
            return "Сверка уже выполняется."
        has_live, has_archive = live.available_tables(cursor)
        if not (has_live or has_archive):
            raise RuntimeError("Источники истории SCADA недоступны.")
        if (not has_live and EmissionHour.objects.exclude(source="archive").exists() or
                not has_archive and EmissionHour.objects.filter(source="archive").exists()):
            raise RuntimeError("Один из ранее использованных источников истории недоступен.")
        state, _ = SyncState.objects.get_or_create(pk=1)
        full = full or state.last_full_day != end.date()
        start = earliest_hour(cursor, has_live, has_archive) if full else end - timedelta(days=2)
        while start and start < end:
            stop = min(start + timedelta(days=14), end)
            reconcile(cursor, start, stop, has_live, has_archive)
            start = stop
        apply_factors()
        if full:
            state.last_full_day = end.date()
            state.save(update_fields=["last_full_day"])
    return "Почасовая история CO₂ синхронизирована."


def summary(start, end, now):
    through = min(end, now.astimezone(live.LOCAL).replace(minute=0, second=0, microsecond=0))
    try:
        last_day = (end.astimezone(live.LOCAL) - timedelta(microseconds=1)).date()
        first_day = (GridFactor.objects.filter(valid_from__lte=last_day)
                     .order_by("valid_from").values_list("valid_from", flat=True).first())
        eligibility = Q(hour__gte=datetime.combine(first_day, time.min, live.LOCAL)) if first_day else Q(hour__isnull=True)
        totals = EmissionHour.objects.filter(hour__gte=start, hour__lt=through).aggregate(
            kg=Sum("avoided_kg"), calculated=Count("avoided_kg"), measured=Count("hour"),
            eligible=Count("hour", filter=eligibility))
        totals["expected"] = max(0, int((through - start).total_seconds()) // 3600)
        totals["configured"] = first_day is not None
        return totals
    except DatabaseError:
        logging.getLogger(__name__).exception("Не удалось прочитать историю CO₂")
        return None
