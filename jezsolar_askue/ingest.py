import hashlib
import json
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from .incremental import IndexErrorAskue, collect
from .models import FolderCheck, MeterHour, Receipt
from .reader import LIMIT, InvalidReport, parse


def fingerprint(hours):
    canonical = [[stamp.isoformat(), [[key, [str(Decimal(v).normalize()) for v in vals]]
                                    for key, vals in sorted(channels.items())]] for stamp, channels in hours]
    return hashlib.sha256(json.dumps(canonical).encode()).hexdigest()


@transaction.atomic
def receive(name, body):
    digest = hashlib.sha256(body).hexdigest()
    if Receipt.objects.filter(pk=digest).exists():
        return 'seen'
    rec = Receipt(digest=digest, filename=name[:255])
    try:
        day, hours = parse(body)
    except InvalidReport as exc:
        rec.status, rec.detail = 'rejected', str(exc)[:200]
        rec.save(force_insert=True)
        return rec.status

    rec.day, rec.profile = day, fingerprint(hours)
    earlier = Receipt.objects.select_for_update().filter(day=day)
    if earlier.filter(profile=rec.profile).exists():
        rec.status = 'duplicate'
    elif earlier.filter(status='active').exists():
        rec.status, rec.detail = 'conflict', 'Другие показания за те же сутки. Сохранена первая версия.'
    else:
        rec.status = 'active'
    rec.save(force_insert=True)
    if rec.status != 'duplicate':
        MeterHour.objects.bulk_create([
            MeterHour(report=rec, start=start, exported=Decimal(ch['8'][2]), imported=Decimal(ch['14'][2]),
                      auxiliary=Decimal(ch['20'][2]), registers=ch) for start, ch in hours])
    return rec.status


@transaction.atomic
def approve(digest):
    rec = Receipt.objects.select_for_update().get(pk=digest, status='conflict')
    if rec.hours.count() != 24:
        raise ValueError("Неполная версия")
    current = Receipt.objects.select_for_update().get(day=rec.day, status='active')
    current.status, current.detail = 'replaced', 'Заменён вручную на ' + rec.pk
    current.save(update_fields=['status','detail'])
    rec.status, rec.detail = 'active', 'Подтверждено вручную вместо ' + current.pk
    rec.save(update_fields=['status','detail'])


def scan(folder, state=None, *, preview=False, seed_existing=False, initial_load=False):
    inspect_only = preview or seed_existing
    try:
        receipts = Receipt.objects.values_list('filename', 'digest', 'received')
        stats = collect(folder, state, receipts, receive, LIMIT, preview=preview,
                        seed_existing=seed_existing, initial_load=initial_load)
    except (IndexErrorAskue, OSError) as exc:
        if not inspect_only:
            message = str(exc) if isinstance(exc, IndexErrorAskue) else "Ошибка доступа к папке или индексу АСКУЭ"
            FolderCheck.objects.update_or_create(pk=1, defaults=dict(checked=timezone.now(), files=0,
                                                   message=message[:200]))
        raise
    if not inspect_only:
        warnings = []
        if stats['unreadable']:
            warnings.append(f"Не прочитано файлов: {stats['unreadable']}")
        if stats['pending']:
            warnings.append(f"Файлы ещё записываются: {stats['pending']}")
        if not stats['files']:
            warnings.append("В папке нет отчётов XLSX")
        FolderCheck.objects.update_or_create(pk=1, defaults=dict(checked=timezone.now(), files=stats['files'],
                                               message=". ".join(warnings)))
    return stats
