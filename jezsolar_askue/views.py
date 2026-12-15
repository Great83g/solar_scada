import csv
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from importlib.util import find_spec

from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from dashboard import live
from operator_plan.models import MorningDay, PlanHour, PlanSync
from .models import FolderCheck, MeterHour, Receipt
from .reader import LOCAL

DAY, HOUR = timedelta(days=1), timedelta(hours=1)


def plan_for(day, today):
    start = datetime.combine(day, time.min, LOCAL)
    if find_spec('dashboard.intech_history'):
        from dashboard.intech_history import profile
        verified = profile(day, 'auto', False)
        if verified:
            return verified[0], verified[2]
    release = MorningDay.objects.filter(day=day).order_by('-issue__issued_at', '-issue__report_id').first()
    if find_spec('dashboard.forecast_plan'):
        from dashboard.forecast_plan import day_plan
        slots, label, _, _ = day_plan(start, start+DAY, today, 'auto', release)
        return slots, label
    # Older station releases selected their plan directly in the view.
    if release:
        return [Decimal(v) if v is not None else None for v in release.hours_kw], 'Утренний выпуск'
    values = [None]*24
    if day > today:
        return values, ''
    sync = PlanSync.objects.filter(pk='plan').first()
    for source in ('plan','final'):
        if source == 'plan' and sync and day.isoformat() in sync.excluded_days.split(','):
            continue
        for row in PlanHour.objects.filter(source=source,hour__gte=start,hour__lt=start+DAY):
            values[row.hour.astimezone(LOCAL).hour] = row.energy_kwh
        if any(v is not None for v in values):
            return values, 'Архив InTech'
    return values, ''


def readings(start, today):
    end = start+DAY
    meters = {m.start:m for m in MeterHour.objects.filter(report__status='active', start__gte=start, start__lt=end)
              .select_related('report')}
    with connection.cursor() as cur:
        has_live, has_archive = live.available_tables(cur)
        actual = {t:Decimal(str(value)) for t,count,value,*_ in live.hourly_history(cur,start,end,has_archive,has_live)
                  if count == len(live.UNITS) and value is not None and t+HOUR <= timezone.now()}
    plans, rows = {}, []
    for n in range(24):
        t = start+HOUR*n
        if t.date() not in plans:
            plans[t.date()] = plan_for(t.date(),today)
        profile, label = plans[t.date()]
        m, logger = meters.get(t), actual.get(t)
        rows.append(dict(t=t, end=t+HOUR, report=m.report.day if m else None, out=m.exported if m else None,
                         received=m.imported if m else None, auxiliary=m.auxiliary if m else None,
                         net=m.exported-m.imported if m else None, logger=logger, plan=profile[t.hour],
                         origin=label, diff=logger-m.exported if m and logger is not None else None))
    return rows


def export(day, mode, rows):
    r = HttpResponse(content_type="text/csv; charset=utf-8")
    r["Content-Disposition"] = f'attachment; filename="JezSolar_ASKUE_{day}_{mode}.csv"'
    r.write('\ufeff')
    writer = csv.writer(r, delimiter=';')
    writer.writerow(['Начало UTC+5','Конец UTC+5','Дата отчёта','Отдача 10 кВ, кВт·ч','Приём 10 кВ, кВт·ч',
                     'Сальдо, кВт·ч','Приём ТСН, кВт·ч','SmartLogger, кВт·ч','SmartLogger минус отдача, кВт·ч',
                     'Прогноз InTech, кВт·ч','Источник прогноза'])
    for row in rows:
        writer.writerow([row['t'].strftime('%Y-%m-%d %H:%M'),row['end'].strftime('%Y-%m-%d %H:%M'),row['report'],
                         *[format(row[key],'f').replace('.',',') if row[key] is not None else ''
                           for key in ('out','received','net','auxiliary','logger','diff','plan')],row['origin']])
    return r


@login_required(login_url="admin:login")
@never_cache
@require_GET
def overview(request):
    now = timezone.now()
    local_now = now.astimezone(LOCAL)
    latest = Receipt.objects.filter(status='active').order_by('-day').first()
    mode = request.GET.get('mode','report')
    default = latest.day if latest else local_now.date()-DAY
    try:
        day = date.fromisoformat(request.GET.get('date',default.isoformat()))
        if not 2024 <= day.year < 2100 or mode not in ('report','local'):
            raise ValueError
    except ValueError:
        return HttpResponseBadRequest("Проверьте дату и режим просмотра.")
    start = datetime.combine(day,time(4 if mode=='report' else 0),LOCAL)
    rows = readings(start,local_now.date())
    if request.GET.get('download') == 'csv':
        return export(day,mode,rows)
    check = FolderCheck.objects.filter(pk=1).first()
    message = 'Ожидается первая проверка папки'
    if check:
        message = check.message or ('Папка давно не проверялась' if now-check.checked>timedelta(hours=25) else '')
    if not message and (not latest or latest.day < local_now.date()-DAY) and local_now.time() >= time(7, 45):
        message = 'Нет свежего отчёта за вчера'
    totals, counts = {}, {}
    for k in ('out','received','net','auxiliary','diff','logger','plan'):
        vals = [r[k] for r in rows if r[k] is not None]
        counts[k] = len(vals)
        totals[k] = sum(vals) if vals else None
    chart = [{k:float(row[k]) if row[k] is not None else None for k in ('out','logger','plan')}
             | {'label':row['t'].strftime('%d.%m %H:%M')+'–'+row['end'].strftime('%H:%M')} for row in rows]
    return render(request,'jezsolar_askue/overview.html',dict(
        date=day.isoformat(), mode=mode, prev=(day-DAY).isoformat(), next=(day+DAY).isoformat(),
        start=start,end=start+DAY, latest=latest, rows=rows, chart=chart, totals=totals, counts=counts,
        check=check, warning=message, conflicts=Receipt.objects.filter(status='conflict').count(),
        issues=Receipt.objects.filter(status__in=['rejected','conflict']).order_by('-received')[:5]))
