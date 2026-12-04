import fcntl
import json
import hashlib
import subprocess
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from operator_plan.exchange_files import publish
from operator_plan.formats import TZ
from operator_plan.irradiance import save_archive
from operator_plan.models import PlanSync
from operator_plan.sync import parse_snapshot, save_rows


class Command(BaseCommand):
    help = "Проверка и загрузка почасовых планов JezSolar"
    def add_arguments(self, parser):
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
                        result = subprocess.run(cmd, stdout=subprocess.PIPE, check=True, timeout=150)
                        count = save_archive(json.loads(result.stdout))
                        self.stdout.write(f"Иррадиация InTech: {count} почасовых значений.")
                        continue
                    state = PlanSync.objects.filter(pk=source).first()
                    control = opts["check_day"]
                    if source == "plan" and not control and (not state or not state.last_full) and (folder / "control").exists():
                        control = (folder / "control").read_text().strip()
                    full = source == "final" or bool(control) or not state or not state.last_full or (
                        timezone.now() - state.last_full > timedelta(days=6))
                    mode = "final" if source == "final" else ("plan-full" if full else "plan-recent")
                    cmd[-1] = mode
                    if (folder / "folder-linked").exists():
                        cmd[-1] = "refresh-" + mode
                        digest = subprocess.run(cmd, stdout=subprocess.PIPE, check=True, timeout=900).stdout.strip()
                        cmd[cmd.index("-i") + 1] = str(folder / "delivery_key")
                        cmd[-1] = "get " + mode
                        result = subprocess.run(cmd, stdout=subprocess.PIPE, check=True, timeout=900)
                        if hashlib.sha256(result.stdout).hexdigest().encode() != digest:
                            raise ValueError("Контрольная сумма выгрузки InTech изменилась при доставке")
                    else:
                        result = subprocess.run(cmd, stdout=subprocess.PIPE, check=True, timeout=900)
                    start, end, rows, excluded = parse_snapshot(json.loads(result.stdout), source)
                    if source == "plan" and control:
                        day, total = control.split("=")
                        selected = [e for t, (_, e) in rows.items() if t.astimezone(TZ).date() == date.fromisoformat(day)]
                        if not selected or abs(sum(selected) - Decimal(total)) > Decimal("0.5"):
                            raise ValueError(f"{day}: итог архива {sum(selected)}, контроль {total} кВт·ч")
                    changed = save_rows(source, rows, via_vpn=True, full=full, span=(start, end), excluded=excluded)
                    mailbox = folder / "exchange-root"
                    if mailbox.exists():
                        publish(Path(mailbox.read_text().strip()) / "plans", mode, result.stdout)
                    if excluded:
                        self.stdout.write(f"В плане InTech обнаружены некорректные единицы за {len(excluded)} дн. Даты сохранены для сверки.")
                    self.stdout.write(f"InTech {source}: {len(rows)} часов, изменений {changed}.")
                except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
                    errors.append(f"{source}: {exc}")
            if errors:
                raise CommandError(" | ".join(errors))
