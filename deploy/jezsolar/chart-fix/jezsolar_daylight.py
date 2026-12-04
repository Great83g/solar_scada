"""JezSolar hourly chart in station time. All stored timestamps denote interval starts."""
import calendar
import math
from datetime import datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo


@lru_cache(maxsize=2048)
def window(day, lat, lon, zone):
    # NOAA General Solar Position Calculations, apparent sunrise and sunset at 90.833 degrees.
    latitude = math.radians(lat)
    angle = math.tau * (day.timetuple().tm_yday - 1) / (366 if calendar.isleap(day.year) else 365)
    c, s = math.cos, math.sin
    eq = 229.18 * (0.000075 + 0.001868*c(angle) - 0.032077*s(angle) - 0.014615*c(2*angle) - 0.040849*s(2*angle))
    dec = (0.006918 - 0.399912*c(angle) + 0.070257*s(angle) - 0.006758*c(2*angle)
           + 0.000907*s(2*angle) - 0.002697*c(3*angle) + 0.00148*s(3*angle))
    cosine = (c(math.radians(90.833)) - s(latitude)*s(dec)) / (c(latitude)*c(dec))
    if cosine >= 1:
        return 0, 0
    if cosine <= -1:
        return 0, 24
    noon = datetime.combine(day, time(12), ZoneInfo(zone))
    transit = 720 - 4*lon - eq + noon.utcoffset().total_seconds()/60
    half_day = 4*math.degrees(math.acos(cosine))
    return max(0, math.floor((transit-half_day)/60)), min(24, math.ceil((transit+half_day)/60))


def local_config(station):
    lat, lon = float(station.latitude), float(station.longitude)
    zone = str(station.timezone)
    if not (-89 < lat < 89 and -180 <= lon <= 180):
        raise ValueError("Проверь координаты станции №2")
    ZoneInfo(zone)
    return lat, lon, zone


def daylight(ts, station):
    if station.pk != 2:
        return True
    lat, lon, zone = local_config(station)
    if ts.tzinfo is None:
        raise ValueError("Время измерения без часового пояса")
    local = ts.astimezone(ZoneInfo(zone))
    start, stop = window(local.date(), lat, lon, zone)
    return start <= local.hour < stop


def scored_hour(ts, station, error):
    local = ts.astimezone(ZoneInfo(str(station.timezone)))
    return f"{local:%H:%M}–{local + timedelta(hours=1):%H:%M}", float(error)


def chart_context(context, timestamps, full_fact):
    station = context["station"]
    if station.pk != 2:
        return context
    labels = context["labels"]
    if not labels:
        return context
    # Only modify hourly charts. Aggregated daily/monthly charts retain their own date axis.
    stamp_values = context.get("timestamps_iso")
    if stamp_values is None:
        stamp_values = timestamps
    dates = [datetime.fromisoformat(x.replace("Z", "+00:00")) if isinstance(x, str) else x for x in stamp_values]
    if len(dates) != len(labels) or any(ts.tzinfo is None for ts in dates):
        return context
    if not context.get("is_single_day_range") and not all(":" in str(label) for label in labels):
        return context
    if any(ts.minute or ts.second or ts.microsecond for ts in dates):
        return context
    lat, lon, zone = local_config(station)
    tz = ZoneInfo(zone)
    source = {ts.astimezone(tz): i for i, ts in enumerate(dates)}
    if len(source) != len(dates):
        return context
    first, last = min(source).date(), max(source).date()
    grid = []
    gap_indices = set()
    current = first
    while current <= last:
        a, b = window(current, lat, lon, zone)
        midnight = datetime.combine(current, time.min, tz)
        if grid and a > 0:
            gap_indices.add(len(grid))
            grid.append(midnight)
        grid.extend(midnight + timedelta(hours=h) for h in range(a, b))
        current += timedelta(days=1)
    if not grid:
        return context
    positions = [None if i in gap_indices else source.get(ts) for i, ts in enumerate(grid)]
    result = context.copy()
    for name, values in context.items():
        if name.endswith("_series") and isinstance(values, (list, tuple)) and len(values) == len(labels):
            result[name] = [values[i] if i is not None else None for i in positions]
    pattern = "%H:%M" if context.get("is_single_day_range") else "%d.%m %H:%M"
    for i, (ts, src) in enumerate(zip(grid, positions)):
        if src is None and i not in gap_indices and full_fact.get(ts) is not None:
            result["fact_series"][i] = round(full_fact[ts]/1000, 4)
    result["labels"] = ["" if i in gap_indices else ts.strftime(pattern) for i,ts in enumerate(grid)]
    result["timestamps_iso"] = [ts.isoformat() for ts in grid]
    result["jezsolar_daylight_chart"] = True
    return result
