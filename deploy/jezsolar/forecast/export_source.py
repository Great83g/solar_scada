"""Fixed read-only SSH command on the forecast VM. Stdout is one validated JSON response."""
import argparse
import contextlib
import io
import json
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

from formats import TZ, read_report
from exchange_files import publish


def export(options, mode):
    sys.path.insert(0, str(Path(options.project).resolve()))
    os.chdir(options.project)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", options.settings)
    import django
    django.setup()
    from django.contrib.auth import get_user_model
    from django.test import RequestFactory
    from django.urls import resolve, reverse
    from django.db.models import Max, Min
    from solar.models import SolarForecast

    user = get_user_model()._default_manager.get_by_natural_key(options.reader)
    if not user.is_active:
        raise ValueError("Учётная запись чтения InTech отключена")
    if mode in {"issued", "irradiance-archive"}:
        from issued_report import archive_sun, snapshot
        return archive_sun(user) if mode == "irradiance-archive" else snapshot(user)
    bounds = SolarForecast.objects.filter(station_id=2, forecast_scope="main").aggregate(
        first=Min("timestamp"), last=Max("timestamp"))
    now = datetime.now(TZ)
    earliest = min(date(2024, 1, 1), bounds["first"].astimezone(TZ).date()) if bounds["first"] else date(2024, 1, 1)
    latest = max(now.date(), bounds["last"].astimezone(TZ).date()) if bounds["last"] else now.date()
    first = max(earliest, now.date() - timedelta(days=7)) if mode == "plan-recent" else earliest
    end = latest + timedelta(days=1)
    source = "final" if mode == "final" else "plan"
    name = "station-forecast-export" if source == "final" else "station-plan-fact-export"
    url = reverse("dashboard:" + name, kwargs={"pk": 2})
    view = resolve(url)
    rows = {}
    excluded_days = set()
    day = first
    while day < end:
        next_month = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
        stop = end if source == "final" else min(end, next_month)
        query = {"scope": "main"}
        if source == "plan":
            query.update(date_from=day.isoformat(), date_to=(stop - timedelta(days=1)).isoformat())
        req = RequestFactory().get(url, query, HTTP_HOST=options.web_host, secure=True)
        req.user = user
        req.session = {}
        resp = view.func(req, *view.args, **view.kwargs)
        if resp.status_code != 200 or "spreadsheet" not in resp.get("Content-Type", ""):
            raise RuntimeError(f"InTech не вернул Excel, HTTP {resp.status_code}")
        for stamp, pair in read_report(io.BytesIO(resp.content), source, excluded_days).items():
            if not day <= stamp.date() < stop or stamp in rows:
                raise ValueError("Выгрузка InTech вышла за запрошенный период или содержит дубли")
            rows[stamp] = pair
        day = stop
    return {"schema": 1, "station": 2, "scope": "main", "timezone": TZ.key, "source": source,
            "exported_at": now.isoformat(), "start": datetime.combine(first, time.min, TZ).isoformat(),
            "end": datetime.combine(end, time.min, TZ).isoformat(), "count": len(rows),
            "excluded_days": sorted(day.isoformat() for day in excluded_days),
            "rows": [[stamp.isoformat(), str(kw), str(kwh)] for stamp, (kw, kwh) in sorted(rows.items())]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("project", "settings", "reader", "web-host"):
        parser.add_argument("--" + arg, required=True)
    opts = parser.parse_args()
    mode = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    previous = None
    if mode and mode.startswith("if-changed "):
        from forecast_conditional import parse_request, fingerprint, UNCHANGED
        try:
            previous, mode = parse_request(mode)
        except ValueError as exc:
            sys.exit(str(exc))
    refresh = mode.startswith("refresh-")
    if refresh:
        mode = mode.removeprefix("refresh-")
    if mode not in {"issued", "irradiance-archive", "final", "plan-recent", "plan-full"} or (refresh and mode in {"issued", "irradiance-archive"}):
        sys.exit("Доступно только чтение прогнозов станции")
    with contextlib.redirect_stdout(sys.stderr):
        snapshot = export(opts, mode)
    if previous is not None and previous == fingerprint(mode, snapshot):
        sys.stdout.buffer.write(UNCHANGED)
        sys.exit(0)
    content = json.dumps(snapshot, separators=(",", ":")).encode()
    if mode in {"issued", "irradiance-archive"}:
        sys.stdout.buffer.write(content)
        sys.exit(0)
    publish(Path.home() / "jezsolar-exchange" / "plans", mode, content)
    if refresh:
        import hashlib
        print(hashlib.sha256(content).hexdigest())
    else:
        sys.stdout.buffer.write(content)
