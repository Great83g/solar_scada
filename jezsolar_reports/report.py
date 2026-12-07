from datetime import datetime, time, timedelta

from django.db import connection
from django.utils import timezone

from dashboard import live
from dashboard.forecast_plan import day_plan
from dashboard.xlsx import workbook
from operator_plan.models import MorningDay
from .models import ReportArchive

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def filename(day):
    return f"JezSolar_{day:%Y-%m-%d}_plan_fact.xlsx"


def total(values):
    numbers = [v for v in values if v is not None]
    return sum(numbers) if numbers else None


def percent(delta, plan):
    if delta is not None and plan:
        return delta * 100 / plan
    return None


def number(value):
    return "нет данных" if value is None else f"{value:,.2f}".replace(",", " ").replace(".", ",")


def make_report(day, label, plan, actual):
    if len(plan) != 24 or len(actual) != 24:
        raise ValueError("Ожидалось 24 почасовых значения.")
    rows = [("Дата станции", "Интервал (UTC+5)", "План, кВт·ч", "Факт, кВт·ч", "Факт − план, кВт·ч",
             "Отклонение, %", "Источник плана")]
    pairs = []
    for h, (p, f) in enumerate(zip(plan, actual)):
        delta = None
        if p is not None and f is not None:
            delta = f - p
            pairs.append((p, f))
        rows.append((day.isoformat(), f"{h:02}:00–{h+1:02}:00", p, f, delta, percent(delta, p), label))

    plan_count = sum(p is not None for p in plan)
    fact_count = sum(f is not None for f in actual)
    pair_plan = total(p for p, _ in pairs)
    pair_actual = total(f for _, f in pairs)
    diff = pair_actual - pair_plan if pairs else None
    pct = percent(diff, pair_plan)
    rows += [("Суммы по доступным часам", None, total(plan), total(actual)),
             ("По сопоставимым часам", f"{len(pairs)} из 24", pair_plan, pair_actual, diff, pct)]
    body = "\n".join([
        f"JezSolar · выработка за {day:%d.%m.%Y}, время станции UTC+5.",
        f"План · {number(total(plan))} кВт·ч ({plan_count}/24 ч). Источник · {label}.",
        f"Факт · {number(total(actual))} кВт·ч ({fact_count}/24 ч). Источник · счётчики SmartLogger.",
        f"Сопоставимые часы · {len(pairs)}/24.",
        f"Факт минус план за сопоставимые часы · {number(diff)} кВт·ч.",
        f"Отклонение от плана · {number(pct) + ' %' if pct is not None else 'не рассчитывается'}.",
        "В приложении почасовой Excel. Пустая ячейка означает отсутствие данных.",
    ])
    return ReportArchive(day=day, subject=f"JezSolar · план и факт за {day:%d.%m.%Y}",
                         body=body, workbook=workbook(rows, sheet_name="План и факт", forecast=True))


def build(day):
    start = datetime.combine(day, time.min, live.LOCAL)
    end = start + timedelta(days=1)
    release = (MorningDay.objects.select_related("issue").defer("issue__attachment").filter(day=day)
               .order_by("-issue__issued_at", "-issue__report_id").first())
    plan, label, _, _ = day_plan(start, end, timezone.now().astimezone(live.LOCAL).date(), "auto", release)
    with connection.cursor() as cursor:
        has_live, has_archive = live.available_tables(cursor)
        hours = live.hourly_history(cursor, start, end, has_archive, has_live)
    measured = {stamp: value for stamp, count, value, *_ in hours if count == len(live.UNITS)}
    return make_report(day, label, plan, [measured.get(start + timedelta(hours=h)) for h in range(24)])


def preview(day):
    return ReportArchive.objects.filter(pk=day).first() or build(day)
