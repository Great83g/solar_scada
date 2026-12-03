"""Collect one live snapshot of the JezSolar Ammonit Meteo-40 into PostgreSQL."""
import csv
import math
import os
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HOST = "192.168.40.40"
SOURCE = "192.168.40.67"
UNIT_ID = 1
LOCAL = ZoneInfo("Asia/Almaty")
MAP_PATH = Path(__file__).with_name("channels.csv")

CREATE_TABLE = """
    CREATE TABLE IF NOT EXISTS telemetry_jezsolar_meteo (
        slot_start TIMESTAMPTZ NOT NULL,
        observed_at TIMESTAMPTZ NOT NULL,
        input_register INTEGER NOT NULL,
        measurement TEXT NOT NULL,
        unit TEXT NOT NULL,
        reported_value DOUBLE PRECISION,
        quality TEXT NOT NULL,
        PRIMARY KEY (slot_start, input_register),
        CHECK ((quality = 'reported' AND reported_value IS NOT NULL) OR
               (quality IN ('unmapped', 'unavailable') AND reported_value IS NULL))
    )
"""
INSERT = """
    INSERT INTO telemetry_jezsolar_meteo
        (slot_start, observed_at, input_register, measurement, unit, reported_value, quality)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (slot_start, input_register) DO UPDATE
    SET observed_at = EXCLUDED.observed_at, reported_value = EXCLUDED.reported_value,
        quality = EXCLUDED.quality, measurement = EXCLUDED.measurement, unit = EXCLUDED.unit
    WHERE telemetry_jezsolar_meteo.reported_value IS NULL AND EXCLUDED.reported_value IS NOT NULL
"""


def channel_map():
    with MAP_PATH.open(encoding="utf-8", newline="") as handle:
        return [(int(row["address"]), row["measurement"], row["unit"], row["encoding"])
                for row in csv.DictReader(handle)]


def read_snapshot(client, channels):
    first = channels[0][0]
    last, _, _, last_encoding = channels[-1]
    count = last - first + (2 if last_encoding == "float32" else 1)
    if not client.connect():
        raise OSError(f"Нет связи с Meteo-40 по адресу {HOST}:502")
    reply = client.read_input_registers(first, count=count, device_id=UNIT_ID)
    if reply.isError():
        raise OSError(f"Meteo-40 вернула ошибку Modbus: {reply}")
    if len(reply.registers) != count:
        raise ValueError(f"Получено {len(reply.registers)} регистров из {count}")
    readings = []
    for address, label, unit, encoding in channels:
        offset = address - first
        word = reply.registers[offset]
        if encoding == "uint16":
            value, quality = word, "reported"
            if word == 0xffff:
                value, quality = None, "unmapped"
            elif word == 0x7fff:
                value, quality = None, "unavailable"
        else:
            low = reply.registers[offset + 1]
            value, = struct.unpack(">f", struct.pack(">HH", word, low))
            quality = "reported"
            if word == low == 0xffff:
                value, quality = None, "unmapped"
            elif not math.isfinite(value):
                value, quality = None, "unavailable"
        readings.append((address, label, unit, value, quality))
    return readings


def save_snapshot(cursor, observed_at, readings):
    slot = observed_at.replace(minute=observed_at.minute // 10 * 10, second=0, microsecond=0)
    cursor.executemany(INSERT, [(slot, observed_at, *reading) for reading in readings])
    cursor.execute("""
        SELECT count(reported_value), count(*) FROM telemetry_jezsolar_meteo WHERE slot_start = %s
    """, [slot])
    return slot, cursor.fetchone()


def main():
    import django
    from pymodbus.client import ModbusTcpClient
    from pymodbus.exceptions import ModbusException

    sys.path.insert(0, os.getcwd())
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()
    from django.db import connection, transaction

    channels = channel_map()
    client = ModbusTcpClient(HOST, port=502, source_address=(SOURCE, 0), timeout=3, retries=0)
    try:
        readings = read_snapshot(client, channels)
        observed_at = datetime.now(timezone.utc)
    except (ModbusException, OSError, ValueError) as exc:
        sys.exit(str(exc))
    finally:
        client.close()

    if connection.vendor != "postgresql":
        sys.exit("Нужна база PostgreSQL solar_scada")
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        if cursor.fetchone()[0] != "solar_scada":
            sys.exit("Нужна база PostgreSQL solar_scada")
        cursor.execute(CREATE_TABLE)
        slot, (stored, total) = save_snapshot(cursor, observed_at, readings)
    for addr, label, unit, value, status in readings:
        result = f"{value:g} {unit}" if value is not None else status
        print(f"{addr:3}  {label}: {result}")
    received = sum(value is not None for _, _, _, value, _ in readings)
    print(f"Meteo-40 | {slot.astimezone(LOCAL):%F %H:%M} | получено {received}/{len(channels)} | "
          f"в PostgreSQL {stored}/{total} каналов со значениями", flush=True)
    return 0 if received else 1


if __name__ == "__main__":
    sys.exit(main())
