"""Import the combined JezSolar export without changing live telemetry."""
import argparse
import csv
import hashlib
import io
import json
import re
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from zipfile import ZipFile
from zoneinfo import ZoneInfo

LOCAL = ZoneInfo("Asia/Almaty")
MEMBERS = ("all_inverters_5min.csv", "station_10min.csv", "station_hourly.csv")
RAW, TEN, HOUR = MEMBERS
EXPECTED_RAW = 155522
EXPECTED_TEN = 12744
EXPECTED_HOUR = 3749
MISSING = {"", "-", "—", "na", "nan", "n/a", "null", "none"}


def timestamp(value):
    value = value.strip()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        dt = datetime.strptime(value, "%d.%m.%Y %H:%M:%S")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL)
    return dt.astimezone(LOCAL)


def number(value):
    value = value.strip().replace(",", ".")
    if value.casefold() in MISSING:
        return None
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"Некорректное число: {value!r}") from exc
    if not result.is_finite():
        raise ValueError(f"Некорректное число: {value!r}")
    return result


@contextmanager
def records(zf, entry):
    with zf.open(entry) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
        head = stream.readline()
        dialect = csv.Sniffer().sniff(head, delimiters=",;\t")
        header = next(csv.reader([head], dialect=dialect))
        yield header, csv.reader(stream, dialect=dialect)


def locate_time(header, row):
    possible = []
    for i, value in enumerate(row):
        if not re.search(r"\d{1,4}[-.]\d\d[-.]\d{2,4}[ T]\d\d:", value):
            continue
        try:
            timestamp(value)
        except ValueError:
            continue
        possible.append(i)
    for hint in ("start|начал", "local|местн"):
        if len(possible) <= 1:
            break
        preferred = [i for i in possible if re.search(hint, header[i], re.I)]
        if preferred:
            possible = preferred
    if len(possible) > 1 and len({timestamp(row[i]) for i in possible}) == 1:
        possible = possible[:1]
    if len(possible) != 1:
        raise ValueError(f"Не удалось определить время: {header}")
    return possible[0]


def device(value):
    match = re.search(r"COM\s*([12])[-_ ]+(1[234])\b", value, re.I)
    if match:
        return f"COM{match[1]}-{match[2]}"
    if re.fullmatch(r"ES\d{9,}", value.strip(), re.I):
        return value.strip().upper()
    return None


def locate_device(row):
    candidates = [(i, device(value)) for i, value in enumerate(row) if device(value)]
    for i, name in candidates:
        if name.startswith("COM"):
            return i
    if candidates:
        return candidates[0][0]
    raise ValueError("В строке архива отсутствует имя COM или серийный номер инвертора.")


def station_column(zf, entry):
    # The inspected release contains precisely this many unambiguous station intervals.
    # Validate the data as well as the heading, and fail closed on ambiguous exports.
    with records(zf, entry) as (header, rows):
        scores = {}
        station_named = set()
        for i, name in enumerate(header):
            name = name.casefold()
            if re.search(r"kw|квт|power|мощност", name) and not re.search(r"kwh|квт.?ч|energy", name):
                scores[i] = 0
                if re.search(r"station|plant|сэс|станци|сумм|total|sum", name):
                    station_named.add(i)
        for row in rows:
            if not row:
                continue
            for i in list(scores):
                try:
                    scores[i] += number(row[i]) is not None
                except (ValueError, IndexError):
                    del scores[i]
        matched = [i for i, n in scores.items() if n == EXPECTED_TEN]
        matched = [i for i in matched if i in station_named] or matched
        if len(matched) != 1:
            raise ValueError(f"Столбец мощности станции неоднозначен: {header}; заполнено {scores}")
        return matched[0]


def find_members(zf):
    entries = {}
    for info in zf.infolist():
        name = PurePosixPath(info.filename).name
        if name in MEMBERS:
            if name in entries:
                raise ValueError(f"Два файла {name} в ZIP.")
            entries[name] = info
    if set(entries) != set(MEMBERS):
        raise ValueError(f"Нужен ZIP с файлами {', '.join(MEMBERS)}; найдено {list(entries)}")
    return entries


def digest(zf, entry):
    sha = hashlib.sha256()
    with zf.open(entry) as reader:
        for block in iter(lambda: reader.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def prepare(cur):
    cur.execute("""CREATE TABLE IF NOT EXISTS telemetry_jezsolar_archive_files (
        dataset text PRIMARY KEY, sha256 text NOT NULL, headers jsonb NOT NULL, row_count integer NOT NULL)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS telemetry_jezsolar_archive_rows (
        dataset text NOT NULL REFERENCES telemetry_jezsolar_archive_files(dataset),
        line_no integer NOT NULL, observed_at timestamptz NOT NULL, device_key text,
        station_kw numeric, cells jsonb NOT NULL, PRIMARY KEY(dataset,line_no))""")
    cur.execute("""CREATE INDEX IF NOT EXISTS jezsolar_archive_time_idx
        ON telemetry_jezsolar_archive_rows(dataset,observed_at)""")


def store_member(cur, zf, name, entry, sha):
    from itertools import chain
    power_index = station_column(zf, entry) if name == TEN else None
    with records(zf, entry) as (header, rows):
        first = next(rows)
        ti = locate_time(header, first)
        di = locate_device(first) if name == RAW else None
        if len(first) != len(header):
            raise ValueError(f"{name}: заголовок и первая строка различаются по ширине")
        cur.execute("INSERT INTO telemetry_jezsolar_archive_files VALUES (%s,%s,%s,0)", (name, sha, json.dumps(header)))
        devices = set()
        count = 0
        with cur.copy("""COPY telemetry_jezsolar_archive_rows
                (dataset,line_no,observed_at,device_key,station_kw,cells) FROM STDIN""") as writer:
            for row in chain([first], rows):
                if not row:
                    continue
                count += 1
                if len(row) != len(header):
                    raise ValueError(f"{name}, строка {count}: ширина строки изменилась")
                key = device(row[di]) if di is not None else None
                if di is not None:
                    if not key:
                        raise ValueError(f"Неизвестный инвертор, строка {count}")
                    devices.add(key)
                kw = number(row[power_index]) if power_index is not None else None
                writer.write_row((name, count, timestamp(row[ti]), key, kw, json.dumps(row, ensure_ascii=False)))
        if name == RAW and (count != EXPECTED_RAW or len(devices) != 6):
            raise ValueError(f"Архив: {count} строк и {len(devices)} инверторов, ожидалось {EXPECTED_RAW} и 6")
        cur.execute("UPDATE telemetry_jezsolar_archive_files SET row_count=%s WHERE dataset=%s", (count, name))


def report(cur):
    cur.execute("""SELECT f.dataset, f.row_count, count(r.line_no), min(r.observed_at), max(r.observed_at),
                   count(r.station_kw), count(DISTINCT r.observed_at)
            FROM telemetry_jezsolar_archive_files f LEFT JOIN telemetry_jezsolar_archive_rows r USING (dataset)
            GROUP BY f.dataset, f.row_count""")
    counts = {}
    for name, expected, count, start, end, valid, unique_times in cur.fetchall():
        if count != expected or not start:
            raise ValueError(f"Контроль числа строк: {name} ожидается {expected}, прочитано {count}")
        if name in (TEN, HOUR) and unique_times != count:
            raise ValueError(f"Повтор метки в готовом ряду {name}")
        if name == TEN and valid != EXPECTED_TEN:
            raise ValueError(f"Контроль десятиминуток: получено {valid}, ожидается {EXPECTED_TEN}")
        counts[name] = count
        print(f"{name}: {count} строк; {start.astimezone(LOCAL):%F %R} — {end.astimezone(LOCAL):%F %R}", flush=True)
    if set(counts) != set(MEMBERS) or counts[RAW] != EXPECTED_RAW or counts[HOUR] < EXPECTED_HOUR:
        raise ValueError(f"Неполный архив: {counts}")
    cur.execute("""SELECT device_key, count(*), min(observed_at), max(observed_at) FROM telemetry_jezsolar_archive_rows
                   WHERE dataset=%s GROUP BY device_key ORDER BY device_key""", (RAW,))
    devices = cur.fetchall()
    if devices and (
        min(r[2] for r in devices).astimezone(LOCAL).strftime("%Y-%m-%d %H:%M") != "2026-06-28 19:10"
        or max(r[3] for r in devices).astimezone(LOCAL).strftime("%Y-%m-%d %H:%M") != "2026-12-02 12:00"
    ):
        raise ValueError("Диапазон архива не совпал с проверенным экспортом")
    if len(devices) != 6:
        raise ValueError("В PostgreSQL не подтверждены шесть инверторов")
    for device_key, count, start, end in devices:
        print(f"{device_key}: {count}; {start.astimezone(LOCAL):%F %R} — {end.astimezone(LOCAL):%F %R}", flush=True)


def run(path):
    import django
    from django.db import connection, transaction
    django.setup()
    with ZipFile(path) as zf, transaction.atomic():
        entries = find_members(zf)
        with connection.cursor() as cursor:
            cur = cursor.cursor
            cur.execute("SELECT current_database(), pg_advisory_xact_lock(646879111)")
            if cur.fetchone()[0] != "solar_scada":
                raise ValueError("Ожидалась БД solar_scada")
            prepare(cur)
            for name in MEMBERS:
                sha = digest(zf, entries[name])
                cur.execute("SELECT sha256 FROM telemetry_jezsolar_archive_files WHERE dataset=%s", (name,))
                previous = cur.fetchone()
                if previous is None:
                    store_member(cur, zf, name, entries[name], sha)
                elif previous[0] != sha:
                    raise ValueError(f"В базе уже есть другая версия {name}. Исходные данные сохранены.")
            report(cur)
    print(f"Архив в PostgreSQL: {EXPECTED_RAW} исходных строк, 6 инверторов, {EXPECTED_TEN} полных десятиминуток.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive")
    run(parser.parse_args().archive)
