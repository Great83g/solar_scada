"""Station-wide operator forecast and measured SmartLogger power."""
from datetime import date, datetime, time, timedelta, timezone as datetime_timezone
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import HttpResponse, HttpResponseBadRequest, Http404, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from . import live
from .jezsolar_daylight import window
from .xlsx import workbook
from operator_plan.models import IrradianceDay, MorningDay, PlanHour, PlanSync
from operator_plan.irradiance import issued_sun, measured_sun


def excel(content, filename):
    response = HttpResponse(content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def hourly_sheet(day, slots, label):
    rows = [("Дата станции", "Интервал (UTC+5)", "План, МВт (сред.)", "Энергия, кВт·ч", "Энергия, МВт·ч", "Дата UTC", "Интервал UTC", "Источник")]
    def interval(h):
        return f"{h:02}:00–{h+1:02}:00"

    for hour, energy in enumerate(slots):
        start = datetime.combine(day, time(hour), live.LOCAL)
        universal = start.astimezone(datetime_timezone.utc)
        mwh = energy / 1000 if energy is not None else None
        rows.append((day.isoformat(), interval(hour), mwh, energy, mwh, universal.date().isoformat(),
                     interval(universal.hour), label))
    known = [v for v in slots if v is not None]
    rows.append((f"Итого за {len(known)} ч", None, None, ("SUM(D2:D25)", sum(known)),
                 ("SUM(E2:E25)", sum(known) / 1000), None, None, None))
    return workbook(rows, sheet_name="Почасовой прогноз", forecast=True)


@login_required(login_url="admin:login")
@never_cache
@require_GET
def overview(request):
    today = timezone.now().astimezone(live.LOCAL).date()
    tomorrow = today + timedelta(days=1)
    releases = MorningDay.objects.select_related("issue").defer("issue__attachment")
    upcoming = releases.filter(day__gte=tomorrow).order_by("day", "-issue__issued_at").first()
    try:
        day = date.fromisoformat(request.GET["date"]) if "date" in request.GET else (upcoming.day if upcoming else today)
        start = datetime.combine(day, time.min, live.LOCAL)
        end = start + timedelta(days=1)
    except (ValueError, OverflowError):
        return HttpResponseBadRequest("Проверьте выбранную дату.")
    choice = request.GET.get("series", "auto")
    if choice not in {"auto", "final", "plan", "issued"}:
        return HttpResponseBadRequest("Неизвестный ряд плана.")
    issues = releases.filter(day=day).order_by("-issue__issued_at", "-issue__report_id")
    if "issue" in request.GET:
        try:
            release = issues.get(issue_id=int(request.GET["issue"]))
        except (ValueError, OverflowError, MorningDay.DoesNotExist):
            raise Http404
    else:
        release = issues.first()
    available = PlanHour.objects.filter(hour__gte=start, hour__lt=end)
    plan_sync = PlanSync.objects.filter(pk="plan").first()
    excluded = bool(plan_sync and day.isoformat() in plan_sync.excluded_days.split(","))
    source = choice
    if choice == "auto":
        if release or day > today:
            source = "issued"
        elif not excluded and available.filter(source="plan").exists():
            source = "plan"
        else:
            source = "final"
    slots = [None] * 24
    if source == "issued":
        if release:
            slots = [Decimal(v) if v is not None else None for v in release.hours_kw]
    elif source != "plan" or not excluded:
        for row in available.filter(source=source):
            slots[row.hour.astimezone(live.LOCAL).hour] = row.energy_kwh
    label = {"issued": "Общий прогноз InTech", "plan": "План из «План / Факт»", "final": "Финальный прогноз"}[source]
    known = [v for v in slots if v is not None]
    plan_total = sum(known) if known else None
    if request.GET.get("summary") == "1":
        return JsonResponse({"day": day.isoformat(), "total_kwh": plan_total, "hours": len(known)})
    if "download" in request.GET:
        kind = request.GET["download"]
        if kind == "original" and release and source == "issued":
            return excel(bytes(release.issue.attachment), f"InTech_JezSolar_{release.issue.report_id}.xlsx")
        if kind == "hours" and any(v is not None for v in slots):
            return excel(hourly_sheet(day, slots, label), f"JezSolar_{source}_{day}.xlsx")
        raise Http404
    with connection.cursor() as cur:
        sun_actual = measured_sun(cur, start, end)
        has_live, has_archive = live.available_tables(cur)
        history, facts = live.read_history(cur, start, end, 10, has_archive, has_live)
    measured = {stamp: value for stamp, count, value, *_ in facts if count == len(live.UNITS) and value is not None}
    power = [None] * 144
    for stamp, count, value, *_ in history:
        local = stamp.astimezone(live.LOCAL)
        if local.minute % 10 == 0 and count == len(live.UNITS) and value is not None:
            power[local.hour * 6 + local.minute // 10] = float(value)
    rows, pairs = [], []
    hourly_power, hourly_sun = [], []
    now = timezone.now()
    for h, energy in enumerate(slots):
        actual = measured.get(start + timedelta(hours=h))
        # A full hour of counter energy in kWh divided by one hour gives mean kW.
        hourly_power.append(float(actual) if actual is not None else None)
        samples = sun_actual[h * 6:(h + 1) * 6]
        complete = start + timedelta(hours=h + 1) <= now and all(v is not None for v in samples)
        hourly_sun.append(sum(samples) / 6 if complete else None)
        delta = None
        if actual is not None and energy is not None:
            delta = actual - energy
            pairs.append(delta)
        rows.append((f"{h:02}:00–{h+1:02}:00", energy, actual, delta))
    if source == "issued":
        sun_plan = issued_sun(release.issue_id, release.issue.sha256).get(day) if release else None
    else:
        sun_plan = IrradianceDay.objects.filter(pk=day).values_list("hours_wm2", flat=True).first()
    sync = PlanSync.objects.filter(pk=source).first()
    return render(request, "dashboard/forecast.html", {
        "excluded": excluded, "date": day.isoformat(), "rows_date": day.strftime("%d.%m.%Y"), "today": today.isoformat(), "tomorrow": tomorrow.isoformat(),
        "upcoming": upcoming, "choice": choice, "source": source, "source_label": label, "sync": sync,
        "release": release if source == "issued" else None, "choices_issue": source == "issued",
        "stale": sync is None or not sync.checked_at or timezone.now() - sync.checked_at > timedelta(hours=2),
        "rows": rows, "chart": {"daylightHours": window(day, 47.8, 67.64, 'Asia/Almaty'), "plan": [float(v) if v is not None else None for v in slots], "actual": power,
                                "sunPlan": sun_plan or [None] * 24, "sunActual": sun_actual,
                                "hourlyActual": hourly_power, "hourlySunActual": hourly_sun},
        "planned": len(known), "observed": len(measured), "paired": len(pairs),
        "plan_total": plan_total, "actual_total": sum(measured.values()) if measured else None,
        "difference": sum(pairs) if pairs else None, "has_data": bool(known or measured) or any(v is not None for series in (power, sun_plan or (), sun_actual) for v in series),
        "watch": day >= today,
    })
