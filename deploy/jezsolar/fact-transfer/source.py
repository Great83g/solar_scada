"""Export the station's own verified hourly measurements using its installed dashboard."""
import gzip
import hashlib
import json
import math
import os
import tempfile
from collections import defaultdict
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Almaty")
OUT = Path("/var/lib/jezsolar-exchange/outbox/fact")


def weather(cur, start, end):
    from dashboard.meteo import MAIN
    channels = {MAIN[r]: r for r in (100, 122, 124)}
    samples = {}
    def collect(entries):
        for ts, address, value, unit in entries:
            r = channels.get(address, address)
            if r not in (100, 122, 124) or value is None:
                continue
            units = {"W/m²", "W/m2", "W/m^2", "Вт/м²"} if r == 100 else {"°C", "degC", "C", "°С"}
            local = ts.astimezone(TZ)
            if unit in units and not (local.minute % 10 or local.second or local.microsecond) and math.isfinite(float(value)):
                samples[local, r] = float(value)
    cur.execute("SELECT to_regclass('telemetry_jezsolar_meteo'),to_regclass('jezsolar_meteo_archive')")
    live, archive = cur.fetchone()
    if live:
        cur.execute("""SELECT slot_start,input_register,reported_value,unit FROM telemetry_jezsolar_meteo
            WHERE input_register IN (100,122,124) AND quality='reported' AND slot_start >= %s AND slot_start < %s""", [start,end])
        collect(cur.fetchall())
    if archive:
        cur.execute("""SELECT slot,channel,value,unit FROM jezsolar_meteo_archive WHERE device='D222152'
            AND channel IN (%s,%s,%s) AND kind='statistics' AND aggregation='Avg' AND interval_seconds=600
            AND quality='reported' AND slot >= %s AND slot < %s""", [*channels, start,end])
        collect(cur.fetchall())
    grouped = defaultdict(list)
    for (ts,r), value in samples.items():
        grouped[ts.replace(minute=0),r].append(value)
    return {key: sum(vals)/6 for key,vals in grouped.items() if len(vals)==6}


def export():
    import django
    django.setup()
    from django.db import connection, transaction
    from dashboard import live
    end = datetime.combine(datetime.now(TZ).date(), time.min, TZ)
    start = end - timedelta(days=365)
    rows = []
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        has_live, has_archive = live.available_tables(cur)
        if not (has_live or has_archive):
            raise RuntimeError("Нет таблиц факта SCADA")
        at = start
        while at < end:
            stop = min(end, at + timedelta(days=7))
            solar = {}
            for stamp, count, power, *_ in live.hourly_history(cur, at, stop, has_archive, has_live):
                local = stamp.astimezone(TZ)
                if count == len(live.UNITS) and power is not None:
                    if local in solar or not at <= local < stop or local.minute or local.second or local.microsecond:
                        raise ValueError("Неверная часовая метка SCADA")
                    solar[local] = float(power)
            meteo = weather(cur, at, stop)
            while at < stop:
                vals = [solar.get(at), *(meteo.get((at,r)) for r in (100,124,122))]
                if any(v is not None for v in vals):
                    rows.append([at.isoformat(), *vals])
                at += timedelta(hours=1)
    if not any(row[1] is not None for row in rows):
        raise RuntimeError("За год нет подтверждённой мощности станции")
    obj = dict(schema="jezsolar-hourly-v1", station=2, timezone=TZ.key, start=start.isoformat(),
               end=end.isoformat(), rows=rows)
    data = gzip.compress(json.dumps(obj,allow_nan=False,separators=(",",":")).encode(),mtime=0)
    name = f"jezsolar-hourly-{datetime.now(TZ):%Y%m%dT%H%M%S%f}-{hashlib.sha256(data).hexdigest()}.json.gz"
    with tempfile.NamedTemporaryFile(dir=OUT, prefix=".building-", delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, OUT/name)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    print(f"SCADA {start.date()} .. {end.date()} (конец исключён), часов с мощностью {sum(r[1] is not None for r in rows)} / 8760. Файл поставлен в очередь: {name}")

if __name__ == "__main__":
    export()
