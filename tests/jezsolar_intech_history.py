"""Integration check. Pass the private reconciliation ZIP, which is never committed."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from django.conf import settings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/jezsolar/intech-history"))
import build

settings.configure(SECRET_KEY="test", USE_TZ=True, INSTALLED_APPS=["operator_plan"], ROOT_URLCONF=__name__,
                   DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
                   TEMPLATES=[{"BACKEND": "django.template.backends.django.DjangoTemplates",
                               "DIRS": [ROOT / "dashboard/templates"]}])
import django
django.setup()
from django.core.management import call_command
from django.urls import include, path
from django.test import RequestFactory
from openpyxl import load_workbook
from dashboard import forecast, intech_history
from operator_plan.models import MorningDay, MorningIssue, PlanHour

views = [path("forecast/", forecast.overview, name="forecast")]
views += [path(name + "/", forecast.overview, name=name) for name in ("home", "meteo", "alarm_journal")]
urlpatterns = [path("", include((views, "dashboard")))]


def main(source, legacy=None):
    call_command("migrate", verbosity=0)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        output = folder / "install.zip"
        build.build(source, output)
        with ZipFile(output) as bundle:
            payload = bundle.read("JezSolarHistory.pyz")
            assert sha256(payload).hexdigest().encode() in bundle.read("refresh.ps1")
            with ZipFile(BytesIO(payload)) as app:
                assert app.testzip() is None
                app.extractall(folder)
        sys.path.insert(0, temp)
        import install
        stage = folder / "stage"
        names = ("dashboard/forecast.py", "dashboard/templates/dashboard/forecast.html")
        for name in names:
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            (stage / name).write_bytes(subprocess.check_output(["git", "show", build.BASELINE + ":" + name], cwd=ROOT))
        with patch.object(install.shutil, "chown"):
            assert install.apply(stage)
            assert not install.apply(stage)
            for name in names:
                assert (stage / name).read_text() == (ROOT / name).read_text()
            if legacy:
                for variant in (False, True):
                    text = (legacy / names[0]).read_text()
                    if variant:
                        text = text.replace("from . import live", "from . import live\nfrom .jezsolar_daylight import window")
                        text = text.replace('"chart": {"plan":', '"chart": {"daylightHours": window(day, 47.88, 67.62, \'Asia/Almaty\'), "plan":')
                    (stage / names[0]).write_text(text)
                    (stage / names[1]).write_bytes((legacy / names[1]).read_bytes())
                    assert install.apply(stage) and not install.apply(stage)
                    result = (stage / names[0]).read_text()
                    assert ("47.88" in result) == variant
                    assert "day_plan(" not in result
        intech_history.FILE = stage / "dashboard/intech_delivery.json"
        intech_history.history.cache_clear()
        day = date(2026, 12, 7)
        start = datetime.combine(day, time.min, forecast.live.LOCAL)
        record = intech_history.history()[str(day)]
        issue = MorningIssue.objects.create(issued_at=start-timedelta(hours=18), sha256=record["sha256"],
                                           report_id=record["report"], attachment=b"unchanged")
        MorningDay.objects.create(day=day, issue=issue, hours_kw=record["original"])
        PlanHour.objects.create(hour=start, source="plan", energy_kwh=45, power_kw=45)
        facts = [(start + timedelta(hours=h), 6, Decimal("708.85") if h == 12 else Decimal(0)) for h in range(24)]
        with patch.object(forecast, "issued_sun", return_value={day: [23]*24}), \
             patch.object(forecast, "measured_sun", return_value=[None]*144), \
             patch.object(forecast.live, "available_tables", return_value=(True, False)), \
             patch.object(forecast.live, "read_history", return_value=([], facts)), \
             patch.object(forecast.live, "hourly_history", return_value=facts), \
             patch.object(forecast.timezone, "now", return_value=start+timedelta(days=3)):
            exec(install.CHECK, {})
            def get(d, **params):
                req = RequestFactory().get("/forecast/", {"date":d, **params})
                req.user = SimpleNamespace(is_authenticated=True)
                response = forecast.overview(req)
                assert response.status_code == 200
                return response.content
            for d, row in intech_history.history().items():
                for mode, key in (("auto", "aligned"), ("original", "original")):
                    page = get(d, series=mode).decode()
                    assert f"series={mode}&amp;download=hours" in page
                    data = json.loads(page.split('id="series" type="application/json">')[1].split("</script>")[0])
                    numbers = [float(v) if v is not None else None for v in row[key]]
                    assert data["plan"] == numbers
                    assert all(data["daylightHours"][0] <= i < data["daylightHours"][1]
                               for i, v in enumerate(numbers) if v is not None)
                    book = load_workbook(BytesIO(get(d, series=mode, download="hours")), data_only=True)
                    table = book.worksheets[0]
                    for h, value in enumerate(numbers):
                        cell = table.cell(row=h+2, column=4).value
                        assert (cell is None if value is None else abs(cell - value) < 1e-9)
                    if d == str(day):
                        assert table["J14"].value == data["hourlyActual"][12] == 708.85
                        assert data["sunPlan"] == [23]*24
            assert get(str(day), series="issued", issue=issue.pk, download="original") == b"unchanged"
            assert float(json.loads(get(str(day), series="plan", summary="1"))["total_kwh"]) == 45
            assert json.loads(get("2026-12-10", summary="1"))["hours"] == 0
            assert MorningDay.objects.get().hours_kw == record["original"]
            assert PlanHour.objects.count() == 1
            assert len(intech_history.history()) == 39
        print("PASS: repeat install, all 78 chart/Excel pairs, unchanged fact, original attachment, other series and date")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
