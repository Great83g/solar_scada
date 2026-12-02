"""Two live SCADA polls, ten minutes apart. Run from the Django project directory."""
import argparse
import os
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

UNITS = {2: "COM1-12", 1: "COM1-13", 3: "COM1-14",
         5: "COM2-12", 4: "COM2-13", 6: "COM2-14"}
LOCAL_ZONE = ZoneInfo("Asia/Almaty")
PERIOD_SECONDS = 600

CREATE_TABLE = """
    CREATE TABLE IF NOT EXISTS telemetry_jezsolar_pilot (
        slot_start TIMESTAMPTZ NOT NULL,
        unit_id SMALLINT NOT NULL,
        observed_at TIMESTAMPTZ NOT NULL,
        active_power_kw NUMERIC(12, 3) NOT NULL,
        daily_energy_kwh NUMERIC(14, 2) NOT NULL,
        total_energy_kwh NUMERIC(14, 2) NOT NULL,
        PRIMARY KEY (slot_start, unit_id)
    )
"""
INSERT_READING = """
    INSERT INTO telemetry_jezsolar_pilot
        (slot_start, unit_id, observed_at, active_power_kw, daily_energy_kwh, total_energy_kwh)
    VALUES (%s, %s, %s, %s, %s, %s)
    ON CONFLICT (slot_start, unit_id) DO NOTHING
"""
SELECT_SLOT = """
    SELECT unit_id, observed_at, active_power_kw, daily_energy_kwh, total_energy_kwh
    FROM telemetry_jezsolar_pilot WHERE slot_start = %s ORDER BY unit_id
"""


def read_value(client, unit_id, address, scale, signed=False):
    reply = client.read_holding_registers(address, count=2, device_id=unit_id)
    if reply.isError():
        raise ValueError(f"регистр {address}: {reply}")
    if len(reply.registers) != 2:
        raise ValueError(f"регистр {address}: ожидалось два слова")
    high, low = reply.registers
    value = (high << 16) | low
    invalid = (0x80000000, 0x7fffffff) if signed else (0xffffffff,)
    if value in invalid:
        raise ValueError(f"регистр {address}: показание недоступно")
    if signed and value >= 0x80000000:
        value -= 1 << 32
    return Decimal(value) / scale


def poll(client, connection, atomic, communication_errors):
    started = datetime.now(timezone.utc)
    slot = started.replace(minute=(started.minute // 10) * 10, second=0, microsecond=0)
    print(f"Опрос начат {started.astimezone(LOCAL_ZONE):%F %T}, интервал {slot.astimezone(LOCAL_ZONE):%H:%M}", flush=True)
    samples = []
    try:
        if not client.connect():
            raise OSError("нет соединения с логгером")
        for unit_id, name in UNITS.items():
            try:
                power = read_value(client, unit_id, 32080, 1000, signed=True)
                daily = read_value(client, unit_id, 32114, 100)
                total = read_value(client, unit_id, 32106, 100)
            except communication_errors as exc:
                print(f"{name}: пропуск ({exc})", flush=True)
                continue
            samples.append((slot, unit_id, datetime.now(timezone.utc), power, daily, total))
    except communication_errors as exc:
        print(f"SmartLogger: {exc}", flush=True)
    finally:
        client.close()

    inserted = 0
    with atomic(), connection.cursor() as cur:
        for sample in samples:
            cur.execute(INSERT_READING, sample)
            inserted += cur.rowcount
    # A new query after commit is the acceptance check, including idempotent reruns.
    with connection.cursor() as cur:
        cur.execute(SELECT_SLOT, [slot])
        stored = cur.fetchall()
    for uid, observed, power, daily, total in stored:
        print(f"{observed.astimezone(LOCAL_ZONE):%T} {UNITS[uid]} | {power:.3f} кВт | "
              f"за день {daily:.2f} кВт·ч | всего {total:.2f} кВт·ч")
    print(f"Получено {len(samples)}/6 | новых строк {inserted} | из базы {len(stored)}/6", flush=True)
    return len(samples) == len(stored) == len(UNITS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", help="LAN-адрес SmartLogger")
    parser.add_argument("--cycles", type=int, choices=(1, 2), default=2)
    args = parser.parse_args()

    sys.path.insert(0, os.getcwd())
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.db import connection, transaction
    from pymodbus.client import ModbusTcpClient
    from pymodbus.exceptions import ModbusException

    if connection.vendor != "postgresql":
        parser.exit(1, "Проверь настройки подключения Django к PostgreSQL.\n")
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
            if db != "solar_scada":
                parser.exit(1, f"Пилот рассчитан на БД solar_scada. Django подключён к {db}.\n")
            cur.execute(CREATE_TABLE)
        print(f"База {db}, таблица telemetry_jezsolar_pilot", flush=True)
        successful = True
        for cycle in range(args.cycles):
            cycle_start = time.monotonic()
            client = ModbusTcpClient(args.host, port=502, timeout=3, retries=0)
            complete = poll(client, connection, transaction.atomic, (ModbusException, OSError, ValueError))
            successful = successful and complete
            if cycle + 1 < args.cycles:
                print("Следующий опрос через 10 минут от начала первого. Ctrl+C завершает тест.", flush=True)
                time.sleep(max(0, cycle_start + PERIOD_SECONDS - time.monotonic()))
        return 0 if successful else 1
    finally:
        connection.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nТест остановлен.")
