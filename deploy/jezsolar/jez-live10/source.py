"""Read stored SmartLogger and weather measurements from the existing SCADA collector."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import fcntl
import gzip
import hashlib
import json
import math
import os
import sqlite3
import sys
import tempfile
import time

STATE = Path("/var/lib/jezsolar-live10")
OUT = Path("/var/lib/jezsolar-exchange/outbox/fact")


def readings(cur, start, end):
    from dashboard import live
    from dashboard.meteo import MAIN
    has_live, has_archive = live.available_tables(cur)
    if not (has_live or has_archive):
        raise RuntimeError("Таблицы SmartLogger недоступны")
    active, archive = [], []
    if has_live:
        source = live.history_input(cur)
        # A partial inverter sum must never become station power.
        cur.execute(f"""SELECT slot_start, count(DISTINCT unit_id) FILTER (WHERE active_power_kw IS NOT NULL),
               CASE WHEN count(*)=6 AND count(DISTINCT unit_id)=6 AND count(active_power_kw)=6
                    THEN sum(active_power_kw) END, {live.HISTORY_SOURCE}
            FROM {source} WHERE unit_id BETWEEN 1 AND 6 AND slot_start >= %s AND slot_start < %s
            GROUP BY slot_start ORDER BY slot_start""", [start, end])
        active = [(ts, count if power is not None or count<6 else 0, power, origin)
                  for ts, count, power, origin in cur.fetchall()]
    if has_archive:
        cur.execute(live.ARCHIVE_HISTORY, [start, end])
        archive = cur.fetchall()
    slots = {}
    for stamp, count, power, origin in live.combine_history(active, archive):
        slots[stamp] = [float(power) if count == 6 and power is not None else None,
                        None, None, None, int(count or 0), origin]

    channels = {MAIN[reg]: reg for reg in (100, 124, 122)}
    cur.execute("SELECT to_regclass('telemetry_jezsolar_meteo'), to_regclass('jezsolar_meteo_archive')")
    has_meteo, has_meteo_archive = cur.fetchone()

    def collect(rows):
        for stamp, channel, value, unit in rows:
            reg = channels.get(channel, channel)
            allowed = {"W/m²", "W/m2", "W/m^2", "Вт/м²"} if reg == 100 else {"°C", "degC", "C", "°С"}
            if reg in (100, 124, 122) and value is not None and unit in allowed and math.isfinite(float(value)):
                slots.setdefault(stamp, [None, None, None, None, 0, "meteo"])[{100:1,124:2,122:3}[reg]] = float(value)

    if has_meteo:
        cur.execute("""SELECT slot_start,input_register,reported_value,unit FROM telemetry_jezsolar_meteo
            WHERE input_register IN (100,124,122) AND quality='reported'
            AND slot_start >= %s AND slot_start < %s""", [start,end])
        collect(cur.fetchall())
    if has_meteo_archive:
        cur.execute("""SELECT slot,channel,value,unit FROM jezsolar_meteo_archive WHERE device='D222152'
            AND channel IN (%s,%s,%s) AND kind='statistics' AND aggregation='Avg' AND interval_seconds=600
            AND quality='reported' AND slot >= %s AND slot < %s""", [*channels,start,end])
        collect(cur.fetchall())
    result = []
    for stamp, values in sorted(slots.items()):
        if stamp.utcoffset() is None or stamp.microsecond or int(stamp.timestamp()) % 600:
            continue
        if values[0] is not None and not math.isfinite(values[0]):
            values[0] = None
        result.append([int(stamp.timestamp()), *values])
    return result


def publish(db, rows, out):
    if not rows:
        return 0
    previous = dict(db.execute("SELECT ts, data FROM samples WHERE ts BETWEEN ? AND ?", (rows[0][0], rows[-1][0])))
    changed = []
    cache = []
    for row in rows:
        encoded = json.dumps(row[1:], allow_nan=False, separators=(",",":"))
        if previous.get(row[0]) != encoded:
            changed.append(row)
            cache.append((row[0], encoded))
    if not changed:
        return 0
    last = db.execute("SELECT rev FROM clock WHERE id=1").fetchone()
    rev = max(time.time_ns() // 1000, last[0]+1 if last else 1)
    raw = json.dumps(dict(schema="jezsolar-live10-v1",station=2,revision=rev,rows=changed),
                     allow_nan=False,separators=(",",":")).encode()
    packet = gzip.compress(raw, mtime=0)
    dest = out / f"jezsolar-10min-{rev}-{hashlib.sha256(packet).hexdigest()}.json.gz"
    with tempfile.NamedTemporaryFile(dir=out, prefix=".live10-", delete=False) as pending:
        try:
            pending.write(packet)
            pending.flush()
            os.fsync(pending.fileno())
            os.replace(pending.name, dest)
            fd = os.open(out, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            Path(pending.name).unlink(missing_ok=True)
    # A crash after publication may replay a packet. The receiver is idempotent.
    with db:
        db.executemany("INSERT OR REPLACE INTO samples VALUES (?,?)",cache)
        db.execute("INSERT OR REPLACE INTO clock VALUES (1,?)",(rev,))
    return len(changed)


def export(mode):
    import django
    django.setup()
    from django.db import connection, transaction
    now = datetime.now(timezone.utc)
    stop = now.replace(second=0, microsecond=0) + timedelta(seconds=1)
    start = (stop - timedelta(days=365 if mode == "archive" else 2)).replace(minute=0,second=0)
    sent = 0
    with closing(sqlite3.connect(STATE/"export.sqlite3", timeout=60)) as db:
        db.executescript("CREATE TABLE IF NOT EXISTS samples(ts INTEGER PRIMARY KEY,data TEXT NOT NULL);"
                         "CREATE TABLE IF NOT EXISTS clock(id INTEGER PRIMARY KEY,rev INTEGER NOT NULL);")
        while start < stop:
            end = min(start + timedelta(days=7), stop)
            with (STATE/"export.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                with transaction.atomic(), connection.cursor() as cur:
                    cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    rows = readings(cur, start, end)
                sent += publish(db, rows, OUT)
            start = end
    print(f"SCADA {mode}: точек передано в очередь VPN: {sent}",flush=True)


if __name__ == "__main__":
    if sys.argv[1:] not in (["recent"], ["archive"]):
        sys.exit("recent | archive")
    export(sys.argv[1])
