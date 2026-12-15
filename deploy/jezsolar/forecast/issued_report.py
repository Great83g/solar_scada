"""Read the completed main mailing for station 2. Never run a forecast or send email."""
import base64
import hashlib
import io
from datetime import timedelta

from formats import TZ, read_report


def archive_sun(user):
    from dashboard.views import _get_station_or_404
    from solar.models import SolarForecast
    from math import isfinite

    station = _get_station_or_404(user, 2)
    samples = SolarForecast.objects.filter(station=station, forecast_scope="main",
                                           irradiation_fc__isnull=False).values_list("timestamp", "irradiation_fc")
    days = {}
    count = 0
    for timestamp, value in samples.iterator():
        if timestamp.tzinfo is None:
            raise ValueError("В InTech отсутствует часовой пояс измерения")
        local = timestamp.astimezone(TZ)
        if local.minute or local.second or local.microsecond or not isfinite(value):
            raise ValueError("Некорректное время или значение иррадиации в InTech")
        hours = days.setdefault(local.date().isoformat(), [None] * 24)
        if hours[local.hour] is not None:
            raise ValueError("Повтор часа иррадиации в InTech")
        hours[local.hour] = value
        count += 1
    return {"schema": 1, "station": 2, "scope": "main", "timezone": TZ.key, "unit": "W/m²",
            "count": count, "days": days}


def recipients(value):
    return {part.strip().casefold() for part in value.replace(";", ",").split(",") if part.strip()}


def snapshot(user):
    from dashboard.models import ForecastReport, ForecastSchedule
    from dashboard.views import _get_station_or_404

    station = _get_station_or_404(user, 2)
    schedule = ForecastSchedule.objects.filter(
        station=station, last_email_sent_at__isnull=False,
        last_email_forecast_date__isnull=False,
    ).order_by("-last_email_sent_at").first()
    result = {"station": 2, "scope": "main", "schema": 1, "issue": None}
    if schedule is None:
        return result
    sent = schedule.last_email_sent_at
    # The upstream scheduler records its start time on successful delivery and
    # creates the report during that run. The model has no report FK in older releases.
    # Accept only a unique matching report in that run, with the same recipients and target.
    reports = ForecastReport.objects.filter(station=station)
    linked_id = getattr(schedule, "last_email_report_id", None)
    if linked_id is not None:
        reports = reports.filter(pk=linked_id)
    else:
        reports = reports.filter(created_at__gte=sent.replace(second=0, microsecond=0),
                                 created_at__lt=sent + timedelta(hours=1))
    reports = reports.order_by("created_at")
    if any(f.name == "forecast_scope" for f in ForecastReport._meta.fields):
        reports = reports.filter(forecast_scope="main")
    expected = recipients(schedule.emails)
    candidates = []
    for report in reports:
        if not expected or recipients(report.recipients) != expected or not report.file:
            continue
        with report.file.open("rb") as handle:
            body = handle.read(8 * 1024 * 1024 + 1)
        if len(body) > 8 * 1024 * 1024:
            raise ValueError("Слишком большой файл почасового прогноза")
        rows = read_report(io.BytesIO(body), "final")
        if schedule.last_email_forecast_date not in {hour.date() for hour in rows}:
            continue
        candidates.append((report.pk, body, rows))
    if len(candidates) != 1:
        raise ValueError("Не удалось однозначно сопоставить утреннюю отправку с её Excel для СЭС 1,2 МВт")
    report_id, body, rows = candidates[0]
    result["issue"] = {
        "report_id": report_id, "issued_at": sent.astimezone(TZ).isoformat(),
        "sha256": hashlib.sha256(body).hexdigest(), "attachment": base64.b64encode(body).decode("ascii"),
        "target": schedule.last_email_forecast_date.isoformat(),
        "hours": [[stamp.isoformat(), str(pair[0])] for stamp, pair in sorted(rows.items())],
    }
    return result


if __name__ == "__main__":
    import argparse
    import contextlib
    import json
    import os
    import sys

    parser = argparse.ArgumentParser()
    for name in ("project", "settings", "reader", "web-host"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    mode = os.environ.get("SSH_ORIGINAL_COMMAND")
    previous = None
    if mode and mode.startswith("if-changed "):
        from forecast_conditional import parse_request, fingerprint, UNCHANGED
        try:
            previous, mode = parse_request(mode)
        except ValueError as exc:
            sys.exit(str(exc))
    if mode not in {"issued", "irradiance-archive"}:
        sys.exit("Ожидается чтение утреннего выпуска")
    with contextlib.redirect_stdout(sys.stderr):
        os.chdir(args.project)
        sys.path.insert(0, os.path.abspath(args.project))
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", args.settings)
        import django
        django.setup()
        from django.contrib.auth import get_user_model
        reader = get_user_model()._default_manager.get_by_natural_key(args.reader)
        if not reader.is_active:
            sys.exit("Пользователь чтения станции отключён")
        data = archive_sun(reader) if mode == "irradiance-archive" else snapshot(reader)
    if previous is not None and previous == fingerprint(mode, data):
        sys.stdout.buffer.write(UNCHANGED)
        sys.exit(0)
    print(json.dumps(data, separators=(",", ":")))
