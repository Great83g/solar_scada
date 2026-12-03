import csv
import gzip
import hashlib
import io
import json
import os
import re
import tempfile
from configparser import ConfigParser
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zipfile import ZipFile

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

DEVICE = "D222152"


def members(path):
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            for entry in archive.infolist():
                if entry.filename.lower().endswith((".csv", ".csv.gz")):
                    yield Path(entry.filename).name, archive.read(entry)
    else:
        yield path.name, path.read_bytes()


def parse(name, payload, kind, source_timezone=None):
    raw = gzip.decompress(payload) if name.lower().endswith(".gz") else payload
    text = raw.decode("utf-8-sig")
    data, separator, footer = text.partition("\n[System]")
    config = ConfigParser(interpolation=None, strict=False)
    if separator:
        config.read_string("[System]" + footer)
    elif kind == "source" and source_timezone:
        config["System"] = {"serial": DEVICE, "timezone": source_timezone,
                            "metadata_origin": "operator-confirmed"}
    else:
        raise ValueError("Отсутствуют метаданные [System]. Для Source подтвердите --source-timezone.")
    system = config["System"]
    if system["serial"] != DEVICE:
        raise ValueError("Идентификатор прибора не совпадает.")
    match = re.fullmatch(r"UTC([+-])(\d{2}):(\d{2})", system["timezone"])
    if not match:
        raise ValueError("В метаданных неизвестный часовой пояс.")
    sign, hours, minutes = match.groups()
    tz = timezone(timedelta(hours=int(hours), minutes=int(minutes)) * (-1 if sign == "-" else 1))
    interval = 0
    if kind == "statistics":
        window = re.fullmatch(r"(\d+)\s*(s|min|h)", config["Evaluation"]["stat_interval"])
        if not window:
            raise ValueError("Неизвестный интервал статистики.")
        interval = int(window[1]) * {"s": 1, "min": 60, "h": 3600}[window[2]]
    rows = csv.reader(io.StringIO(data))
    header = next(rows)
    if header[0].strip().casefold() != "date/time":
        raise ValueError("Первый столбец должен содержать Date/time.")
    columns = []
    for index, label in enumerate(header[1:], 1):
        if label.strip().lower() == "addr":
            continue
        channel, aggregation = label.rsplit(";", 1) if kind == "statistics" else (label, "")
        columns.append((index, channel, aggregation, config.get(channel, "unit", fallback="")))
    if not columns or len({(name, agg) for _, name, agg, _ in columns}) != len(columns):
        raise ValueError("В файле отсутствуют каналы или повторяются заголовки.")
    output = []
    seen = set()
    for line in rows:
        if not line:
            continue
        if len(line) != len(header):
            raise ValueError("Число полей отличается от заголовка.")
        date = datetime.fromisoformat(line[0])
        slot = date.replace(tzinfo=tz) if date.tzinfo is None else date
        if slot in seen:
            raise ValueError(f"Повтор времени {slot}.")
        seen.add(slot)
        for index, channel, aggregation, unit in columns:
            token = line[index].strip()
            value, quality = None, "missing"
            if token and token != "-":
                try:
                    value = Decimal(token.replace(",", "."))
                    if not value.is_finite():
                        raise InvalidOperation
                    quality = "reported"
                except InvalidOperation:
                    value, quality = None, "invalid"
            output.append((DEVICE, channel, slot, kind, interval, aggregation, unit, value, quality))
    if not output:
        raise ValueError("Файл не содержит измерений.")
    return output, {section: dict(config[section]) for section in config.sections()}


def preserve(root, digest, payload):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / digest
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Контрольная сумма копии не совпадает: {target}")
        return
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as file:
        file.write(payload)
        temporary = file.name
    os.replace(temporary, target)


class Command(BaseCommand):
    help = "Проверить или загрузить выгрузки Ammonit D222152."

    def add_arguments(self, parser):
        parser.add_argument("paths", nargs="+", type=Path)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--originals", type=Path)
        parser.add_argument("--kind", choices=("statistics", "source"), default="statistics")
        parser.add_argument("--source-timezone", help="Подтверждённый пояс Source без метаданных, например UTC+05:00.")

    def handle(self, **options):
        dry, originals = options["dry_run"], options["originals"]
        if not dry and originals is None:
            raise CommandError("Укажите --originals.")
        if not dry:
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database()")
                if cursor.fetchone()[0] != "solar_scada":
                    raise CommandError("Нужна база solar_scada.")
        seen, slots, failures = set(), set(), []
        total = 0
        for path in options["paths"]:
            try:
                for name, payload in members(path):
                    digest = hashlib.sha256(payload).hexdigest()
                    if digest in seen:
                        continue
                    try:
                        rows, metadata = parse(name, payload, options["kind"], options["source_timezone"])
                        if not dry:
                            preserve(originals, digest, payload)
                            with transaction.atomic(), connection.cursor() as cursor:
                                cursor.execute("""
                                    INSERT INTO jezsolar_meteo_import (sha256, filename, metadata, rows)
                                    VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING sha256
                                """, [digest, name, json.dumps(metadata), len(rows)])
                                if cursor.fetchone():
                                    cursor.executemany("""
                                        INSERT INTO jezsolar_meteo_archive VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                                        ON CONFLICT DO NOTHING
                                    """, [(*row, digest) for row in rows])
                        seen.add(digest)
                        slots.update(row[2] for row in rows)
                        total += sum(row[7] is not None for row in rows)
                        self.stdout.write(f"{name}: {len({row[2] for row in rows})} интервалов, {digest}")
                    except Exception as exc:
                        failures.append(f"{name}: {exc}")
            except Exception as exc:
                failures.append(f"{path.name}: {exc}")
        self.stdout.write(f"Файлов: {len(seen)}, меток: {len(slots)}, числовых значений: {total}")
        if slots:
            self.stdout.write(f"Покрытие: {min(slots).isoformat()} — {max(slots).isoformat()}")
        if not seen or failures:
            raise CommandError("\n".join(failures) or "Подходящих файлов нет.")
