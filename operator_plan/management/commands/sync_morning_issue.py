import base64
import fcntl
import hashlib
import json
import subprocess
from datetime import date, datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from operator_plan.forecast_conditional import fetch_snapshot
from operator_plan.formats import quantity, TZ
from operator_plan.models import MorningDay, MorningIssue, PlanSync


@transaction.atomic
def store_issue(payload):
    if (payload["station"], payload["scope"], payload["schema"]) != (2, "main", 1):
        raise ValueError("Неверная станция или база выпусков")
    item = payload["issue"]
    if item is not None:
        sent = datetime.fromisoformat(item["issued_at"])
        if sent.tzinfo is None:
            raise ValueError("Время выпуска без часового пояса")
        body = base64.b64decode(item["attachment"], validate=True)
        if not body.startswith(b"PK") or hashlib.sha256(body).hexdigest() != item["sha256"]:
            raise ValueError("Ошибка проверки файла утреннего выпуска")
        days = {}
        for stamp, value in item["hours"]:
            stamp = datetime.fromisoformat(stamp)
            if stamp.tzinfo is None or stamp.minute or stamp.second or stamp.microsecond:
                raise ValueError("Некорректная метка часа")
            local = stamp.astimezone(TZ)
            series = days.setdefault(local.date(), [None] * 24)
            if series[local.hour] is not None:
                raise ValueError("Повтор часа в выпуске")
            series[local.hour] = str(quantity(value))
        if date.fromisoformat(item["target"]) not in days:
            raise ValueError("В выпуске отсутствует заявленная дата")
        issue, new = MorningIssue.objects.get_or_create(
            issued_at=sent, report_id=item["report_id"],
            defaults={"sha256": item["sha256"], "attachment": body},
        )
        if issue.sha256 != item["sha256"]:
            raise ValueError("В InTech изменился уже полученный файл выпуска")
        if new:
            MorningDay.objects.bulk_create([
                MorningDay(issue=issue, day=day, hours_kw=hours) for day, hours in days.items()
            ])
    PlanSync.objects.update_or_create(source="issued", defaults={"via_vpn": True, "checked_at": timezone.now()})
    if item is None:
        return "InTech пока не зарегистрировал отправку прогноза."
    return f"Утренний выпуск InTech {sent.astimezone(TZ):%d.%m %H:%M} · {len(days)} дн. · {len(item['hours'])} ч."


class Command(BaseCommand):
    help = "Получить сохранённый выпуск прогноза по действующему соединению InTech"

    def add_arguments(self, parser):
        parser.add_argument("--if-changed", action="store_true", help="Условное получение снимков после обновления InTech")
        parser.add_argument("--state-dir", type=Path, default=Path("/var/lib/jezsolar-plan"))

    def handle(self, *args, **options):
        state = options["state_dir"]
        try:
            with (state / "issue.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                target = (state / "target").read_text().strip()
                command = ["ssh", "-T", "-i", str(state / "id_ed25519"), "-o", "IdentitiesOnly=yes",
                           "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o",
                           f"UserKnownHostsFile={state / 'known_hosts'}", "-o", "ConnectTimeout=12",
                           "--", target, "issued"]
                with fetch_snapshot(command, state, "issued", enabled=options["if_changed"]) as (body, reused, size):
                    message = store_issue(json.loads(body))
                if options["if_changed"]:
                    self.stdout.write(f"issued cached={int(reused)} response_bytes={size}")
                self.stdout.write(message)
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, ArithmeticError) as exc:
            raise CommandError(str(exc)) from exc
