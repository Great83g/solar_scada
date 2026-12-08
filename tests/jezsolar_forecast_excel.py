"""Exercise the station's hourly export, choice of issue, missing hours and chart references."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from django.conf import settings
settings.configure(SECRET_KEY="tests", USE_TZ=True, INSTALLED_APPS=["operator_plan"],
                   DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}})
import django
django.setup()
from django.core.management import call_command
from django.http import Http404
from django.test import RequestFactory
from openpyxl import load_workbook

from dashboard import forecast
from operator_plan.models import MorningDay, MorningIssue, PlanHour


class ForecastExcel(unittest.TestCase):
    day = date(2026, 12, 7)

    @classmethod
    def setUpClass(cls):
        call_command("migrate", verbosity=0)
        start = datetime.combine(cls.day, time.min, forecast.live.LOCAL)
        for i in (1, 2):
            issue = MorningIssue.objects.create(issued_at=start + timedelta(hours=i), report_id=i,
                                               sha256=str(i)*64, attachment=b"original" + bytes([i]))
            slots = [None]*24
            slots[8], slots[10] = '0', str(i*75)
            MorningDay.objects.create(day=cls.day, issue=issue, hours_kw=slots)
            if i == 1:
                cls.issue_id = issue.pk
        for source, kw in (("plan", 40), ("final", 65)):
            PlanHour.objects.create(source=source, hour=start, power_kw=kw, energy_kwh=kw)

    def download(self, **params):
        request = RequestFactory().get("/forecast/", {"date": str(self.day), "download": "hours", **params})
        request.user = SimpleNamespace(is_authenticated=True)
        return forecast.overview(request)

    def test_selected_issue_chart_and_table(self):
        res = self.download(series="issued", issue=self.issue_id)
        self.assertIn("JezSolar_issued_2026-12-07.xlsx", res["Content-Disposition"])
        book = load_workbook(BytesIO(res.content), data_only=True)
        table, summary = book.worksheets
        self.assertEqual((table.title, book.active.title), ("Почасовой прогноз", "График"))
        self.assertEqual((table["C10"].value, table["C11"].value, table["C12"].value), (0, None, .075))
        self.assertEqual((table["D26"].value, summary["C5"].value, summary["C6"].value), (75, 75, "2 из 24"))
        self.assertEqual((table["B2"].value, table["B25"].value, table["F2"].value, table["G2"].value),
                         ("00:00–01:00", "23:00–24:00", "2026-12-06", "19:00–20:00"))
        with ZipFile(BytesIO(res.content)) as zipbook:
            chart = ET.fromstring(zipbook.read("xl/charts/chart1.xml"))
        ns = {"c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}
        series = chart.find(".//c:lineChart/c:ser", ns)
        self.assertEqual(series.findtext("c:cat/c:strRef/c:f", namespaces=ns), "'Почасовой прогноз'!$B$2:$B$25")
        self.assertEqual(series.findtext("c:val/c:numRef/c:f", namespaces=ns), "'Почасовой прогноз'!$C$2:$C$25")
        self.assertEqual({int(pt.get("idx")): Decimal(pt.findtext("c:v", namespaces=ns))
                          for pt in series.findall("c:val/c:numRef/c:numCache/c:pt", ns)}, {8: 0, 10: Decimal(".075")})
        self.assertEqual(summary._charts[0].display_blanks, "gap")

    def test_original_all_series_and_no_forecast(self):
        self.assertEqual(self.download(series="issued", issue=self.issue_id, download="original").content, b"original\x01")
        for source, kwh in (("auto", 150), ("final", 65), ("plan", 40)):
            res = self.download(series=source)
            self.assertEqual(load_workbook(BytesIO(res.content), data_only=True).active["C5"].value, kwh)
        with self.assertRaises(Http404):
            self.download(series="issued", date="2026-12-08")


if __name__ == "__main__":
    unittest.main()
