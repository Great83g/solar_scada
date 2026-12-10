import hashlib
import json
import os
import stat
import time
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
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


def scan(folder):
    stats = dict(active=0, seen=0, duplicate=0, conflict=0, rejected=0, pending=0, unreadable=0)
    files = 0
    try:
        for path in sorted(folder.iterdir()):
            if path.name.startswith(('~$', '.')) or path.suffix.lower() != '.xlsx':
                continue
            files += 1
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
                    stats['unreadable'] += 1
                    continue
                if time.time() - info.st_mtime < 30:
                    stats['pending'] += 1
                    continue
                with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
                    end = os.fstat(src.fileno())
                    if not stat.S_ISREG(end.st_mode):
                        stats['unreadable'] += 1
                        continue
                    body = src.read(LIMIT+1)
                    end = os.fstat(src.fileno())
                if (info.st_mtime_ns,info.st_size,info.st_ino) != (end.st_mtime_ns,end.st_size,end.st_ino) or len(body)!=info.st_size:
                    stats['pending'] += 1
                    continue
            except OSError:
                stats['unreadable'] += 1
                continue
            stats[receive(path.name,body)] += 1
    except OSError:
        FolderCheck.objects.update_or_create(pk=1, defaults=dict(checked=timezone.now(), files=files,
                                              message="Общая папка недоступна. Ранее принятые данные сохранены."))
        raise
    warning = f"Не прочитано файлов: {stats['unreadable']}" if stats['unreadable'] else ''
    FolderCheck.objects.update_or_create(pk=1, defaults=dict(checked=timezone.now(), files=files, message=warning))
    return stats
