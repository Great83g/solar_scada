from decimal import Decimal

from operator_plan.models import PlanHour, PlanSync
from . import live


def day_plan(start, end, today, choice, release):
    day = start.date()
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
    return slots, label, source, excluded
