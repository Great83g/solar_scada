"""Display only the station's private, local summary. No network clients or root tools."""
import calendar
from datetime import datetime, timedelta
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET


SUMMARY = Path("/var/lib/jezsolar-traffic/summary.json")
TZ = ZoneInfo("Asia/Qyzylorda")


def amount(n):
    for k, label in ((10**9, "ГБ"), (10**6, "МБ"), (1000, "КБ")):
        if n >= k:
            return f"{n / k:.2f} {label}".replace(".", ",")
    return f"{n} Б"


def row(pair=None, partial=False, label=""):
    if pair is None:
        return dict(label=label, known=False, partial=True, rx="—", tx="—", total="—")
    rx, tx = pair
    if any(type(n) is not int or n < 0 for n in pair):
        raise ValueError("Некорректный объём трафика")
    return dict(label=label, known=True, partial=partial,
                rx=amount(rx), tx=amount(tx), total=amount(rx + tx))


def context(data, now):
    today = datetime.fromtimestamp(now, TZ).date()
    first, last = [datetime.fromtimestamp(data[k], TZ) for k in ("first", "last")]
    stale = not 0 <= now - data["last"] <= 180
    gaps = set(data["gap_days"])
    budget = data["plan_bytes"]
    days, hours, values = [], [], []
    partial = False
    for i in range(31):
        date = today - timedelta(days=i)
        key = date.isoformat()
        incomplete = (key in gaps or date < first.date() or date > last.date()
                      or (date == first.date() and first.time().isoformat() != "00:00:00")
                      or (date == last.date() and (stale or date != today)))
        pair = data["days"].get(key)
        days.append(row(pair, incomplete, date.strftime("%d.%m.%Y")))
        if i < today.day:
            if pair is not None:
                values.append(pair)
            partial |= days[-1]["partial"]
    total = [sum(x) for x in zip(*values)] if values else None
    percent = 100 * sum(total or []) / budget
    slots = [data["hours"].get(f"{today}T{hour:02}") for hour in range(24)]
    peak = max([1] + [sum(v) for v in slots if v is not None])
    for h, pair in enumerate(slots):
        item = row(pair, label=f"{h:02}")
        rx, tx = pair or (0, 0)
        item.update(down=round(100 * rx / peak), up=round(100 * (rx + tx) / peak) - round(100 * rx / peak))
        hours.append(item)
    return dict(ready=True, first=first.strftime("%d.%m.%Y %H:%M"),
                last=last.strftime("%d.%m.%Y %H:%M:%S"), stale=stale, gaps=data["gaps"],
                month_partial=partial, budget=amount(budget // calendar.monthrange(today.year, today.month)[1]),
                percent=f"{percent:.2f}".replace(".", ","), bar=min(100, int(percent)), over=percent >= 100,
                today=days[0], yesterday=days[1], month=row(total, partial), days=days, hours=hours)


@never_cache
@login_required(login_url="admin:login")
@require_GET
def overview(request):
    try:
        data = json.loads(SUMMARY.read_text(encoding="utf-8"))
        ctx = context(data, int(time.time()))
    except (OSError, ValueError, KeyError, OverflowError, TypeError, AttributeError, ArithmeticError):
        ctx = {"ready": False}
    return render(request, "dashboard/traffic.html", ctx)
