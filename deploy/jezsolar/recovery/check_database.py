"""Run from the release with django shell. Only temporary objects, rolled back at exit."""
from datetime import datetime, timedelta
from decimal import Decimal
from os import environ

from django.db import connection, transaction
from dashboard import live
from dashboard.management.commands.reconcile_jezsolar import GAPS, STORE

start = datetime(2026, 12, 1, tzinfo=live.LOCAL)
end = start + timedelta(days=2)
ten = timedelta(minutes=10)
with transaction.atomic(), connection.cursor() as cursor:
    cursor.execute("CREATE TEMP TABLE telemetry_jezsolar_pilot (LIKE public.telemetry_jezsolar_pilot INCLUDING ALL)")
    cursor.execute("SET LOCAL search_path = pg_temp")
    schema = environ["RECOVERY_SCHEMA_SQL"]
    cursor.execute(schema.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE").replace(
        "CREATE OR REPLACE VIEW", "CREATE TEMP VIEW"))
    cursor.execute("""
        INSERT INTO telemetry_jezsolar_pilot VALUES (%s,1,%s,11,22,100)
    """, [start, start])
    cursor.execute(GAPS, [end])
    assert len(cursor.fetchall()) == 2 * 144 * 6 - 1
    for stamp in (start, start + timedelta(hours=1)):
        for unit in range(1, 7):
            args = [stamp, unit, Decimal("12.5"), 22, 100 if stamp == start else 107, stamp, unit]
            cursor.execute(STORE, args)
            cursor.execute(STORE, args)
            assert cursor.rowcount == 0
    cursor.execute(GAPS, [end])
    assert len(cursor.fetchall()) == 2 * 144 * 6 - 12
    history, hours = live.read_history(cursor, start, end, 10, False, True)
    assert history[0][1:] == (6, Decimal("73.5"), "mixed"), history
    assert history[1][1:] == (6, Decimal("75"), "logger"), history
    assert hours[0][1:] == (6, 42, "mixed"), hours
    assert live.live_inverters(cursor, start, end, 10)[start, "COM1-13"] == 11
    assert live.live_inverters(cursor, start, end, 60)[start, "COM1-13"] == 7
    cursor.execute("INSERT INTO telemetry_jezsolar_pilot VALUES (%s,2,%s,15,22,100)", [start, start])
    history, _ = live.read_history(cursor, start, end, 10, False, True)
    assert history[0][1:3] == (6, 76), history
    cursor.execute(live.LATEST)
    assert len(cursor.fetchall()) == 2
    transaction.set_rollback(True)
print("Проверена SQL-сверка двухдневного пропуска, повтор, приоритет онлайн и оба шага графика.")
