import csv
import json
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryFile
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from dashboard import live
from dashboard.recovery import LOCAL, TEN, read_export, recovered_slots


GAPS = """
    WITH bounds AS (SELECT min(slot_start) AS first FROM telemetry_jezsolar_pilot)
    SELECT slot, unit FROM bounds
    CROSS JOIN LATERAL generate_series(first, %s::timestamptz - interval '10 min', interval '10 min') AS t(slot)
    CROSS JOIN generate_series(1, 6) AS u(unit)
    WHERE NOT EXISTS (SELECT 1 FROM jezsolar_history_samples h WHERE h.slot_start=t.slot AND h.unit_id=u.unit)
"""
STORE = """
    INSERT INTO jezsolar_recovered_slots
        (slot_start,unit_id,active_power_kw,daily_energy_kwh,total_energy_kwh)
    SELECT %s, %s, %s, %s, %s
    WHERE NOT EXISTS (SELECT 1 FROM telemetry_jezsolar_pilot WHERE slot_start=%s AND unit_id=%s)
    ON CONFLICT (slot_start,unit_id) DO NOTHING
"""


def load_gaps(cursor, end):
    gaps = defaultdict(set)
    cursor.execute(GAPS, [end])
    for slot, unit in cursor.fetchall():
        gaps[unit].add(slot.astimezone(LOCAL))
    if gaps:
        cursor.execute("SELECT min(observed_at), max(observed_at) FROM telemetry_jezsolar_archive_rows WHERE dataset=%s", [live.RAW_INVERTERS])
        first, last = cursor.fetchone()
        if first is not None:
            days = {slot.date() for slots in gaps.values() for slot in slots if first <= slot <= last}
            for day in sorted(days):
                start = datetime.combine(day, time.min, LOCAL)
                archived = live.archived_inverters(cursor, start, start + timedelta(days=1), 10)
                for unit, name in live.UNITS.items():
                    gaps[unit].difference_update(slot for slot, device in archived if device == name)
    return gaps


def inventory(cursor):
    columns = live.inverter_archive_columns(cursor)
    if not {"loggersn", "invertersn"} <= columns.keys():
        raise CommandError("Нужны серийные номера из первоначального архива инверторов.")
    devices = {}
    for unit, name in live.UNITS.items():
        cursor.execute("""
            SELECT cells->>%s::integer, cells->>%s::integer FROM telemetry_jezsolar_archive_rows
            WHERE dataset=%s AND device_key=%s LIMIT 1
        """, [columns["loggersn"], columns["invertersn"], live.RAW_INVERTERS, name])
        identity = cursor.fetchone()
        if not identity or not all(identity) or identity in devices:
            raise CommandError(f"Не подтверждены серийные номера {name}")
        devices[identity] = unit
    return devices


def fetch_csv(url, config, stream):
    # Use only explicitly configured HTTPS exports; authentication stays on the station.
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Нужен адрес штатной HTTPS-выгрузки без встроенного пароля")
    args = ["curl", "--disable", "--proto", "=https", "--fail", "--silent",
            "--noproxy", "*", "--connect-timeout", "8", "--max-time", "120"]
    for key, flag in (("ca_file", "--cacert"), ("netrc_file", "--netrc-file")):
        if config.get(key):
            args.extend([flag, config[key]])
    result = subprocess.run([*args, "--", url], stdout=stream, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError(f"Ошибка HTTPS-выгрузки (curl {result.returncode})")
    stream.seek(0)


def collect(config, devices, wanted, points, log):
    errors = []
    incoming = Path(config.get("directory", "/var/lib/jezsolar-recovery/incoming"))
    for path in sorted(incoming.glob("*.csv")):
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                read_export(stream, devices, wanted, points)
        except (OSError, ValueError, csv.Error) as exc:
            errors.append(f"{path.name}: {exc}")
    for (_, serial), unit in devices.items():
        template = config.get("urls", {}).get(live.UNITS[unit])
        if not template:
            continue
        days = sorted({slot.date() for slot in wanted.get(unit, ())})
        # A whole-history export has the same URL for every requested day.
        try:
            urls = dict.fromkeys(template.format(date=day.isoformat(), serial=serial) for day in days)
        except (KeyError, ValueError):
            errors.append(f"{live.UNITS[unit]}: неверный шаблон адреса")
            continue
        for url in urls:
            try:
                with TemporaryFile(mode="w+", encoding="utf-8-sig", newline="") as stream:
                    fetch_csv(url, config, stream)
                    read_export(stream, devices, wanted, points, unit)
            except (OSError, ValueError, csv.Error) as exc:
                errors.append(f"{live.UNITS[unit]}: {exc}")
    for error in errors:
        log(error)
    return len(errors)


class Command(BaseCommand):
    help = "Сверить закрытые интервалы JezSolar с архивом SmartLogger и дозагрузить пропуски"

    def add_arguments(self, parser):
        parser.add_argument("--config", type=Path, default=Path("/etc/jezsolar-recovery.json"))
        parser.add_argument("--check-only", action="store_true", help="Только проверить покрытие PostgreSQL")

    def handle(self, *args, **options):
        now = timezone.now().astimezone(LOCAL)
        end = now.replace(minute=now.minute // 10 * 10, second=0, microsecond=0)
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), pg_try_advisory_lock(646879112)")
            db, locked = cursor.fetchone()
            if not locked:
                self.stdout.write("Сверка уже выполняется")
                return
            try:
                if db != "solar_scada":
                    raise CommandError("Ожидалась база solar_scada")
                self.reconcile(cursor, end, options)
            finally:
                cursor.execute("SELECT pg_advisory_unlock(646879112)")

    def reconcile(self, cursor, end, options):
        gaps = load_gaps(cursor, end)
        cursor.execute("SELECT min(slot_start) FROM telemetry_jezsolar_pilot")
        first = cursor.fetchone()[0]
        if first is None:
            raise CommandError("Нет первого опроса для определения начала контроля")
        before = sum(map(len, gaps.values()))
        self.stdout.write(f"До {end:%F %R} UTC+5 пропущено интервалов по инверторам: {before}")
        if options["check_only"]:
            self.report_gaps(gaps)
            return
        config_path = options["config"]
        config = json.loads(config_path.read_text()) if config_path.exists() else {}
        devices = inventory(cursor)
        wanted = defaultdict(set, {unit: slots.copy() for unit, slots in gaps.items()})
        midnight = datetime.combine(end.date(), time.min, LOCAL)
        yesterday = [midnight - timedelta(days=1) + i * TEN for i in range(144)]
        yesterday = [stamp for stamp in yesterday if stamp >= first]
        for unit in live.UNITS:
            wanted[unit].update(yesterday)
        points = defaultdict(set)
        errors = collect(config, devices, wanted, points, self.stderr.write)
        verified = {(unit, slot): daily for slot, unit, _, daily, _ in recovered_slots(
            {unit: yesterday for unit in live.UNITS}, points)}
        cursor.execute("""
            SELECT unit_id,slot_start,daily_energy_kwh FROM telemetry_jezsolar_pilot
            WHERE slot_start >= %s AND slot_start < %s ORDER BY slot_start
        """, [midnight - timedelta(days=1), midnight])
        online = defaultdict(dict)
        for unit, slot, daily in cursor.fetchall():
            online[unit][slot.astimezone(LOCAL)] = daily
        for unit, name in live.UNITS.items():
            confirmed = {slot for uid, slot in verified if uid == unit}
            common = confirmed.intersection(online[unit])
            message = (f"{name} за {midnight.date() - timedelta(days=1)}: ожидалось {len(yesterday)}, "
                       f"онлайн {len(online[unit])}, архив {len(confirmed)}, совпали по времени {len(common)}")
            if common:
                slot = max(common)
                message += (f"; в {slot:%R} суточный счётчик: онлайн {online[unit][slot]}, "
                            f"SmartLogger {verified[unit, slot]} кВт·ч")
            self.stdout.write(message)
        added = 0
        with transaction.atomic():
            for slot, unit, power, daily, total in recovered_slots(gaps, points):
                cursor.execute(STORE, [slot, unit, power, daily, total, slot, unit])
                added += cursor.rowcount
        remaining = load_gaps(cursor, end)
        if any(remaining.values()):
            self.stderr.write("Открытые интервалы будут повторно проверены при следующем запуске.")
        self.stdout.write(f"Добавлено: {added}; осталось пропусков: {sum(map(len, remaining.values()))}")
        self.report_gaps(remaining)
        if errors:
            raise CommandError("Часть архивных выгрузок недоступна. Повтор при следующей сверке.")
        if (before or yesterday) and not points:
            raise CommandError("Нет измерений SmartLogger за проверяемые даты. Проверьте источник архива.")

    def report_gaps(self, gaps):
        for unit, slots in sorted(gaps.items()):
            if not slots:
                continue
            counts = Counter(slot.date() for slot in slots)
            pending = ", ".join(f"{day}: {counts[day]}" for day in sorted(counts))
            self.stdout.write(f"{live.UNITS[unit]} — {pending}")
