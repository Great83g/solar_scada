from datetime import date, datetime
from decimal import Decimal
from django.db import transaction
from django.utils import timezone
from .formats import TZ, quantity
from .models import PlanChange, PlanHour, PlanSync


def parse_snapshot(payload, source):
    if (payload.get("schema"), payload.get("station"), payload.get("scope"), payload.get("source"),
        payload.get("timezone")) != (1, 2, "main", source, TZ.key):
        raise ValueError("Неверный источник или станция")
    start, end, issued = [datetime.fromisoformat(payload[key]) for key in ("start", "end", "exported_at")]
    if any(t.tzinfo is None for t in (start, end, issued)) or start >= end:
        raise ValueError("Неверный период выгрузки")
    excluded = {date.fromisoformat(s) for s in payload.get("excluded_days", [])}
    if excluded and (source != "plan" or min(excluded) < start.astimezone(TZ).date() or max(excluded) >= end.astimezone(TZ).date()):
        raise ValueError("Некорректные даты исключений в архиве")
    rows = {}
    for label, p, e in payload["rows"]:
        h = datetime.fromisoformat(label)
        if h.tzinfo is None or h.minute or h.second or h.microsecond or not start <= h < end or h in rows:
            raise ValueError("Некорректная метка часа в выгрузке")
        if h.astimezone(TZ).date() in excluded:
            raise ValueError("Источник вернул данные исключённого дня")
        pair = quantity(p), quantity(e)
        if abs(pair[0] - pair[1]) > Decimal("0.02"):
            raise ValueError("Неверные единицы за час")
        rows[h] = pair
    if len(rows) != payload["count"]:
        raise ValueError("Число строк отличается от указанного источником")
    return start, end, rows, excluded


@transaction.atomic
def save_rows(source, rows, *, via_vpn=False, full=False, span=None, excluded=()):
    if not rows and not via_vpn:
        raise ValueError("Пустая выгрузка")
    state, _ = PlanSync.objects.select_for_update().get_or_create(source=source)
    dataset = PlanHour.objects.filter(source=source)
    if span:
        dataset = dataset.filter(hour__gte=span[0], hour__lt=span[1])
    old = {p.hour: p for p in dataset}
    if not rows and old:
        raise ValueError("Источник вернул пустую выгрузку для периода с сохранёнными планами")
    now = timezone.now()
    inserts, updates, changes = [], [], []
    for hour, (p, e) in rows.items():
        prev = old.get(hour)
        if prev:
            if not via_vpn or (prev.power_kw == p and prev.energy_kwh == e):
                continue
            prev.power_kw, prev.energy_kwh = p, e
            updates.append(prev)
        else:
            inserts.append(PlanHour(source=source, hour=hour, power_kw=p, energy_kwh=e))
        changes.append(PlanChange(source=source, hour=hour, power_kw=p, energy_kwh=e, observed_at=now))
    # A local historical seed is additive. A successful authoritative remote export can withdraw a slot.
    if via_vpn and span:
        gone = [h for h in old.keys() - rows.keys() if h.astimezone(TZ).date() not in excluded]
        for hour in gone:
            changes.append(PlanChange(source=source, hour=hour, observed_at=now))
        ids = [old[hour].pk for hour in gone]
        for offset in range(0, len(ids), 500):
            PlanHour.objects.filter(pk__in=ids[offset:offset+500]).delete()
    PlanHour.objects.bulk_create(inserts, batch_size=500)
    PlanHour.objects.bulk_update(updates, ["power_kw", "energy_kwh"], batch_size=250)
    PlanChange.objects.bulk_create(changes, batch_size=500)
    if via_vpn or not state.checked_at:
        state.checked_at = now
        state.via_vpn = via_vpn
        if via_vpn:
            previous = {date.fromisoformat(d) for d in state.excluded_days.split(",") if d}
            retained = {d for d in previous if not span[0].astimezone(TZ).date() <= d < span[1].astimezone(TZ).date()}
            state.excluded_days = ",".join(d.isoformat() for d in sorted(retained | set(excluded)))
        if via_vpn and full:
            state.last_full = now
        state.save()
    return len(changes)
