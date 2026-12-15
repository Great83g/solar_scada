import fcntl
import json
import subprocess
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from operator_plan.forecast_conditional import fetch_snapshot

from operator_plan.exchange_files import publish
from operator_plan.formats import TZ
from operator_plan.irradiance import save_archive
from operator_plan.models import PlanSync
from operator_plan.sync import parse_snapshot, save_rows


class Command(BaseCommand):
    help = "Проверка и загрузка почасовых планов JezSolar"
    def add_arguments(self, parser):
        parser.add_argument("--if-changed", action="store_true", help="Условное получение снимков после обновления InTech")
        parser.add_argument("--irradiance-only", action="store_true", help="Загрузить только почасовую иррадиацию")
        parser.add_argument("--seed", type=Path, help="Нормализованная копия финального Excel")
        parser.add_argument("--check-day", help="Контроль итога План / Факт YYYY-MM-DD=кВт·ч")
        parser.add_argument("--state-dir", type=Path, default=Path("/var/lib/jezsolar-plan"))

    def handle(self, *args, **opts):
        folder = opts["state_dir"]
        with (folder / "sync.lock").open("a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            if opts["seed"]:
                data = json.loads(opts["seed"].read_text())
                _, _, rows, _ = parse_snapshot(data, "final")
                changed = save_rows("final", rows)
                self.stdout.write(f"Финальный Excel: {len(rows)} часов, добавлено {changed}.")
                return
            target = (folder / "target").read_text().strip()
            errors = []
            sources = ["final", "plan"]
            if opts["irradiance_only"]:
                sources = ["irradiance-archive"]
            elif (folder / "irradiance-enabled").exists():
                sources.append("irradiance-archive")
            for source in sources:
                try:
                    cmd = ["ssh", "-T", "-i", str(folder / "id_ed25519"), "-o", "IdentitiesOnly=yes",
                           "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o",
                           f"UserKnownHostsFile={folder / 'known_hosts'}", "-o", "ConnectTimeout=12",
                           "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3", "--", target, source]
                    if source == "irradiance-archive":
                        with fetch_snapshot(cmd, folder, source, enabled=opts["if_changed"]) as (body, reused, size):
                            count = save_archive(json.loads(body))
                        if opts["if_changed"]:
                            self.stdout.write(f"{source} cached={int(reused)} response_bytes={size}")
                        self.stdout.write(f"Иррадиация InTech: {count} почасовых значений.")
                        continue
                    state = PlanSync.objects.filter(pk=source).first()
                    control = opts["check_day"]
                    if source == "plan" and not control and (not state or not state.last_full) and (folder / "control").exists():
                        control = (folder / "control").read_text().strip()
                    full = source == "final" or bool(control) or not state or not state.last_full or (
                        timezone.now() - state.last_full > timedelta(days=6))
                    mode = "final" if source == "final" else ("plan-full" if full else "plan-recent")
                    mailbox = folder / "exchange-root"
                    published = Path(mailbox.read_text().strip()) / "plans" if mailbox.exists() else None
                    with fetch_snapshot(cmd, folder, mode, enabled=opts["if_changed"],
                                        linked=(folder / "folder-linked").exists(),
                                        published=published) as (body, reused, size):
                        start, end, rows, excluded = parse_snapshot(json.loads(body), source)
                        if source == "plan" and control:
                            day, total = control.split("=")
                            selected = [e for t, (_, e) in rows.items() if t.astimezone(TZ).date() == date.fromisoformat(day)]
                            if not selected or abs(sum(selected) - Decimal(total)) > Decimal("0.5"):
                                raise ValueError(f"{day}: итог архива {sum(selected)}, контроль {total} кВт·ч")
                        changed = save_rows(source, rows, via_vpn=True, full=full, span=(start, end), excluded=excluded)
                        if published is not None and (not reused or not (published / (mode + ".json")).exists()):
                            publish(published, mode, body)
                    if opts["if_changed"]:
                        self.stdout.write(f"{mode} cached={int(reused)} response_bytes={size}")
                    if excluded:
                        self.stdout.write(f"В плане InTech обнаружены некорректные единицы за {len(excluded)} дн. Даты сохранены для сверки.")
                    self.stdout.write(f"InTech {source}: {len(rows)} часов, изменений {changed}.")
                except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
                    errors.append(f"{source}: {exc}")
            if errors:
                raise CommandError(" | ".join(errors))
