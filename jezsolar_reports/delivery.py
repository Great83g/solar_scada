from datetime import timedelta
from email.message import EmailMessage
from email.utils import format_datetime
import hashlib
import json
import os
from pathlib import Path
import smtplib

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from dashboard.live import LOCAL
from . import report, transport
from .models import Delivery, ReportArchive, ReportSettings, addresses

State = Delivery.State


def enqueue(day, recipients, now, *, evening=False):
    existing = set(Delivery.objects.filter(report_id=day).values_list("address_key", flat=True))
    missing = [address for address in recipients if address.casefold() not in existing]
    if not missing:
        return True
    with transaction.atomic():
        if not ReportArchive.objects.filter(pk=day).exists():
            prepared = report.build(day, evening_at=now, wait_for_meters=True) if evening else report.build(day)
            if prepared is None:
                return False
            ReportArchive.objects.get_or_create(day=day, defaults={
                "subject": prepared.subject, "body": prepared.body, "workbook": prepared.workbook})
        for address in missing:
            Delivery.objects.get_or_create(report_id=day, address_key=address.casefold(), defaults={"recipient": address, "next_attempt": now, "updated": now})
    return True


def make_message(item, config, now):
    archive = item.report
    msg = EmailMessage()
    msg["Subject"] = archive.subject
    msg["From"] = config["sender"]
    msg["To"] = item.recipient
    msg["Date"] = format_datetime(now)
    digest = hashlib.sha256(f"{archive.day}/{item.address_key}".encode()).hexdigest()[:32]
    msg["Message-ID"] = f"<jezsolar.daily.{digest}@{config['sender'].rsplit('@', 1)[1]}>"
    msg.set_content(archive.body)
    msg.add_attachment(bytes(archive.workbook), maintype="application",
                       subtype=report.XLSX.split("/", 1)[1], filename=report.filename(archive.day))
    return msg


def deliver(pk, config, now):
    claimed = Delivery.objects.filter(pk=pk, state=State.WAIT, next_attempt__lte=now).update(
        state=State.BUSY, attempts=F("attempts") + 1, updated=now, detail="")
    if not claimed:
        return
    item = Delivery.objects.select_related("report").get(pk=pk)
    state, detail = State.WAIT, "Соединение с SMTP не установлено."
    smtp = None
    started = False
    try:
        message = make_message(item, config, now)
        smtp = transport.connect(config)
        started = True
        smtp.send_message(message)
        state, detail = State.SENT, "Почтовый сервер принял письмо."
    except smtplib.SMTPRecipientsRefused as exc:
        code = next(iter(exc.recipients.values()))[0]
        state = State.FAILED if code >= 500 else State.WAIT
        detail = f"Адрес отклонён SMTP ({code})."
    except smtplib.SMTPResponseException as exc:
        if started and exc.smtp_code >= 500:
            state = State.FAILED
        detail = f"Отказ SMTP ({exc.smtp_code})."
    except (OSError, smtplib.SMTPException):
        if started:
            state, detail = State.UNKNOWN, "Соединение прервалось. Проверьте приём по журналу SMTP."
    finally:
        if smtp:
            smtp.close()
    Delivery.objects.filter(pk=pk, state=State.BUSY).update(
        state=state, detail=detail, updated=now, next_attempt=now + timedelta(minutes=min(60, 5 * item.attempts)))


def tick(now=None):
    now = now or timezone.now()
    local = now.astimezone(LOCAL)
    with transaction.atomic():
        settings = ReportSettings.objects.select_for_update().get(pk=1)
        if not settings.enabled:
            return
        recipients = addresses(settings.recipients)
        if settings.mode == ReportSettings.Mode.SOLAR:
            day = settings.next_solar_day
            if day <= local.date() and local >= report.evening_due(day) and enqueue(day, recipients, now, evening=True):
                settings.next_solar_day = day + timedelta(days=1)
                settings.save(update_fields=["next_solar_day"])
        elif local.time() >= settings.send_at:
            enqueue(local.date() - timedelta(days=1), recipients, now)
    Delivery.objects.filter(state=State.BUSY, updated__lt=now - timedelta(hours=1)).update(
        state=State.UNKNOWN, detail="Отправка прервалась. Проверьте приём по журналу SMTP.", updated=now)
    pending = list(Delivery.objects.filter(state=State.WAIT, next_attempt__lte=now,
                    address_key__in=[r.casefold() for r in recipients]).order_by("report_id", "pk")
                   .values_list("pk", flat=True)[:20])
    if pending:
        config = json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"]) / "smtp.json").read_text())
        for pk in pending:
            deliver(pk, config, now)
