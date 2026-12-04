"""Private VPN HTTP API. All measurement queries run in a read-only snapshot."""
import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

from weather_source import weather

PATH = "/api/v1/stations/2/hourly-history"
TZ = ZoneInfo("Asia/Almaty")
CONF = Path("/etc/jezsolar-history-api")


def snapshot(first, end):
    from django.db import connection, transaction
    from dashboard import live
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cur.execute("SELECT to_regclass('telemetry_jezsolar_pilot'),to_regclass('jezsolar_recovered_slots')")
        has_live, has_recovered=cur.fetchone()
        if not has_live:
            raise RuntimeError("Live telemetry table unavailable")
        # Select the physical logger and its recovered counter archive explicitly.
        # The station also hosts historical FusionSolar tables used by older charts.
        readings="""SELECT slot_start,unit_id,observed_at,total_energy_kwh,false AS recovered
                    FROM telemetry_jezsolar_pilot WHERE slot_start BETWEEN %s AND %s"""
        args=[first,end]
        if has_recovered:
            readings+="""
                UNION ALL SELECT b.slot_start,b.unit_id,b.slot_start,b.total_energy_kwh,true
                FROM jezsolar_recovered_slots b WHERE b.slot_start BETWEEN %s AND %s AND NOT EXISTS (
                  SELECT 1 FROM telemetry_jezsolar_pilot p WHERE p.slot_start=b.slot_start AND p.unit_id=b.unit_id)"""
            args.extend([first,end])
        cur.execute(live.LIVE_HOURS.format(readings="("+readings+") AS readings"),[*args,first,end])
        values = {}
        for ts, count, kw, *_ in cur.fetchall():
            if count == len(live.UNITS) and kw is not None:
                if not first <= ts < end or ts in values or ts.minute or ts.second or ts.microsecond:
                    raise ValueError("Invalid SCADA hour")
                values[ts] = float(kw)
        meteo = weather(cur, first, end)
        rows = []
        ts=first
        while ts<end:
            rows.append([int(ts.timestamp()),values.get(ts),*(meteo.get((ts,r)) for r in (100,124,122))])
            ts += timedelta(hours=1)
    return {"schema":"jezsolar-history-v1","station_id":2,"start":int(first.timestamp()),"end":int(end.timestamp()),
            "interval_seconds":3600,"rows":rows}


def app(env, respond):
    def reply(status, data):
        raw=json.dumps(data,allow_nan=False,separators=(",",":")).encode()
        respond(status,[("Content-Type","application/json"),("Content-Length",str(len(raw))),("Cache-Control","no-store")])
        return [raw]
    if env.get("PATH_INFO")!=PATH:
        return reply("404 Not Found",{"error":"unknown endpoint"})
    if env.get("REQUEST_METHOD")!="GET":
        return reply("405 Method Not Allowed",{"error":"GET required"})
    header=env.get("HTTP_AUTHORIZATION","")
    if not header.startswith("Bearer ") or not hmac.compare_digest(
        hashlib.sha256(header[7:].encode()).hexdigest(),(CONF/"token.sha256").read_text().strip()):
        return reply("403 Forbidden",{"error":"access denied"})
    try:
        args=parse_qs(env.get("QUERY_STRING",""),strict_parsing=True,max_num_fields=2)
        if set(args)!={"start","end"} or any(len(v)!=1 or not v[0].isascii() or not v[0].isdigit() for v in args.values()):
            raise ValueError
        a,b=(int(args[k][0]) for k in ("start","end"))
        if a%3600 or b%3600 or not 0<b-a<=31*86400 or b>int(datetime.now(timezone.utc).timestamp()):
            raise ValueError
        first,end=(datetime.fromtimestamp(v,TZ) for v in (a,b))
    except (ValueError,OverflowError,OSError):
        return reply("400 Bad Request",{"error":"invalid range of completed hours"})
    try:
        return reply("200 OK",snapshot(first,end))
    except Exception:
        logging.exception("SCADA hourly history read failed")
        return reply("503 Service Unavailable",{"error":"SCADA history unavailable"})


def create_app():
    import django
    django.setup()
    return app
