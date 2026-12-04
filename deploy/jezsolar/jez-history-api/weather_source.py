"""Weather channels used by the confirmed SCADA hourly import."""
from collections import defaultdict
import math
from zoneinfo import ZoneInfo
TZ = ZoneInfo("Asia/Almaty")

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
