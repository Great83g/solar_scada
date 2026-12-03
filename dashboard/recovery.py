"""Read the standard single-inverter Performance Data CSV exported by SmartLogger."""
import csv
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

LOCAL = ZoneInfo("Asia/Almaty")
FIVE = timedelta(minutes=5)
TEN = 2 * FIVE


def serial(reader, prefix):
    row = next(reader, [])
    if len(row) != 1 or not row[0].startswith(prefix):
        raise ValueError(f"Нет строки {prefix}")
    value = row[0][len(prefix):].strip()
    if not value:
        raise ValueError(f"Пустой {prefix}")
    return value


def read_export(stream, devices, gaps, points, requested_unit=None):
    """Merge candidates from overlapping exports, retaining conflicting readings."""
    reader = csv.reader(stream, strict=True)
    logger = serial(reader, "#SmartLogger SN:")
    inverter = serial(reader, "#INV SN:")
    unit = devices.get((logger, inverter))
    if unit is None or requested_unit is not None and unit != requested_unit:
        raise ValueError("Серийные номера в CSV не совпадают с оборудованием станции")
    header = [field.strip() for field in next(reader, [])]
    required = ("#Time", "Pac(kW)", "Eac(kWh)", "Eac Total(kWh)")
    if any(header.count(field) != 1 for field in required):
        raise ValueError("В CSV отсутствует однозначный столбец времени, мощности или счётчика")
    fields = [header.index(field) for field in required]
    wanted = gaps.get(unit, set())
    # Commit the file's candidates only after the entire CSV has parsed successfully.
    found = defaultdict(set)
    for row in reader:
        if not row:
            continue
        if len(row) == len(header) + 1 and row[-1] == "":
            row.pop()
        if len(row) != len(header):
            raise ValueError(f"Строка {reader.line_num}: число полей отличается от заголовка")
        timestamp = datetime.fromisoformat(row[fields[0]])
        stamp = timestamp.replace(tzinfo=LOCAL) if timestamp.tzinfo is None else timestamp.astimezone(LOCAL)
        if stamp.minute % 5 or stamp.second or stamp.microsecond:
            continue
        slot = stamp.replace(minute=stamp.minute // 10 * 10)
        if slot not in wanted:
            continue
        try:
            values = tuple(Decimal(row[i].strip()) for i in fields[1:])
        except InvalidOperation:
            values = None
        if values and (not all(v.is_finite() for v in values) or min(values[1:]) < 0):
            values = None
        found[unit, stamp].add(values)
    for key, values in found.items():
        points[key].update(values)
    return unit


def recovered_slots(gaps, points):
    for unit, slots in gaps.items():
        for slot in sorted(slots):
            first = points.get((unit, slot), set())
            second = points.get((unit, slot + FIVE), set())
            if len(first) != 1 or len(second) != 1 or None in first or None in second:
                continue
            (power, daily, total), = first
            (later_power, _, _), = second
            yield slot, unit, (power + later_power) / 2, daily, total
