"""Daily report, per-recipient mail state machine and admin; optional PostgreSQL counter fixture."""
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import smtplib
import subprocess
import sys
import tempfile
from unittest import skipUnless
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from django.conf import settings

db = {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}
if os.environ.get("PGHOST"):
    db = {"ENGINE": "django.db.backends.postgresql", "NAME": "solar_scada",
          "HOST": os.environ["PGHOST"], "USER": os.environ.get("PGUSER", "postgres"),
          "PORT": os.environ.get("PGPORT", "5432"), "PASSWORD": os.environ.get("PGPASSWORD", "")}
settings.configure(SECRET_KEY="test-only", USE_TZ=True, TIME_ZONE="Asia/Almaty", ALLOWED_HOSTS=["testserver"],
    STATIC_URL="/static/", ROOT_URLCONF=__name__, DEFAULT_AUTO_FIELD="django.db.models.BigAutoField", DATABASES={"default": db},
    INSTALLED_APPS=["django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
                    "django.contrib.sessions", "django.contrib.messages", "operator_plan", "jezsolar_reports"],
    MIDDLEWARE=["django.contrib.sessions.middleware.SessionMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware",
                "django.contrib.messages.middleware.MessageMiddleware"],
    TEMPLATES=[{"BACKEND":"django.template.backends.django.DjangoTemplates","APP_DIRS":True,"OPTIONS":{
        "context_processors":["django.template.context_processors.request","django.contrib.auth.context_processors.auth",
                              "django.contrib.messages.context_processors.messages"]}}])
import django
django.setup()
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.urls import path, reverse
from django.utils import timezone
from dashboard.live import LOCAL
from dashboard.xlsx import SHEET
from jezsolar_reports import delivery, report
from jezsolar_reports.models import Delivery, ReportArchive, ReportSettings
from operator_plan.models import MorningDay, MorningIssue, PlanHour, PlanSync

urlpatterns = [path("admin/", admin.site.urls)]
D = Decimal


def values(blob):
    with ZipFile(io.BytesIO(blob)) as book:
        root = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
        return {c.get("r"): "".join(c.itertext()) for c in root.iter("{%s}c" % SHEET)}


class Installer(SimpleTestCase):
    def test_bundle_preserves_station_forecast_and_reinstalls(self):
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "reports.zip"
            payload = root / "payload"
            subprocess.run([sys.executable, str(repo / "deploy/jezsolar/daily-reports/build.py"), str(bundle)], check=True)
            with ZipFile(bundle) as outer, ZipFile(io.BytesIO(outer.read("JezSolarDailyReports.pyz"))) as inner:
                inner.extractall(payload)
            stage = root / "station"
            dashboard = stage / "dashboard"
            dashboard.mkdir(parents=True)
            forecast = dashboard / "forecast.py"
            forecast_bytes = b'def overview(request):\n    return "station-specific chart"\n'
            forecast.write_bytes(forecast_bytes)
            site_settings = stage / "site_settings.py"
            site_settings.write_text("INSTALLED_APPS = []\n")
            install = [sys.executable, "-B", "-c",
                       "import install, sys; from pathlib import Path; "
                       "install.install_report_files(Path(sys.argv[1]), install.HERE)", str(stage)]
            subprocess.run(install, cwd=payload, check=True)
            self.assertEqual(forecast.read_bytes(), forecast_bytes)
            reader = dashboard / "forecast_plan.py"
            self.assertEqual(reader.read_bytes(), (repo / "dashboard/forecast_plan.py").read_bytes())
            self.assertTrue((stage / "jezsolar_reports/report.py").is_file())
            previous_settings = site_settings.read_bytes()
            local_reader = reader.read_bytes() + b"\n# On-station plan choice\n"
            reader.write_bytes(local_reader)
            subprocess.run(install, cwd=payload, check=True)
            self.assertEqual(reader.read_bytes(), local_reader)
            self.assertEqual(forecast.read_bytes(), forecast_bytes)
            self.assertEqual(site_settings.read_bytes(), previous_settings)


class Reports(TestCase):
    def setUp(self):
        self.day = timezone.now().astimezone(LOCAL).date() - timedelta(days=2)
        self.start = datetime.combine(self.day, time.min, LOCAL)
        self.now = self.start + timedelta(days=1, hours=8)
        self.cfg = ReportSettings.objects.get(pk=1)
        self.cfg.recipients = "one@example.test, two@example.test; ONE@example.test"
        self.cfg.mode = ReportSettings.Mode.FIXED
        self.cfg.enabled = True
        self.cfg.full_clean()
        self.cfg.save()

    def calculated(self, day):
        return report.make_report(day, "InTech", [D(0),D(10),None,D(8)] + [None]*20,
                                  [D(0),D(8),D(3),None] + [None]*20)

    def test_values_and_gaps(self):
        r = self.calculated(self.day)
        data = values(r.workbook)
        self.assertEqual((data["C2"],data["D2"],data["E2"]), ("0","0","0"))
        self.assertNotIn("F2", data)
        self.assertNotIn("C4", data)
        self.assertNotIn("D5", data)
        self.assertEqual((data["C26"],data["D26"],data["E27"],data["F27"]), ("18","11","-2","-20"))
        self.assertIn("2/24", r.body)
        self.assertEqual(data["B25"], "23:00–24:00")
        empty = values(report.make_report(self.day,"InTech",[None]*24,[None]*24).workbook)
        self.assertNotIn("D26", empty)

    def test_admin_and_snapshot(self):
        url = reverse("admin:jezsolar_daily_preview")
        self.assertEqual(self.client.get(url).status_code,302)
        user = get_user_model().objects.create_user("user", is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get(url).status_code,403)
        user.is_superuser = True
        user.save()
        report_page = reverse("admin:jezsolar_reports_reportsettings_change",args=[1])
        response = self.client.get(report_page)
        self.assertContains(response, "Предпросмотр письма")
        self.assertContains(response, "После заката")
        if "--layout" in sys.argv:
            from jezsolar_admin_layout import check_form_layout
            check_form_layout(response.content.decode(), "#reportsettings_form", ".report-preview",
                              ".report-preview button[value=xlsx]")
        with patch.object(report,"build",side_effect=self.calculated) as build:
            params = {"day":self.day}
            self.assertContains(self.client.get(url, params), "Сопоставимые часы")
            self.assertEqual(build.call_count, 1)
            self.assertFalse(ReportArchive.objects.exists())
            saved = self.calculated(self.day)
            saved.save()
            self.assertEqual(self.client.get(url,{**params,"download":"xlsx"}).content,saved.workbook)
            self.assertEqual(build.call_count, 1)
        self.assertEqual(self.client.get(url, {"day":"bad"}).status_code,400)
        self.assertEqual(self.client.get(url, {"day":"2099-01-01"}).status_code,400)
        self.cfg.recipients = "bad-address"
        with self.assertRaises(ValidationError):
            self.cfg.full_clean()

    def test_routing_retry_and_idempotence(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CREDENTIALS_DIRECTORY=folder), \
                patch.object(report,"build",side_effect=self.calculated), patch.object(delivery.transport,"connect") as connect:
            Path(folder,"smtp.json").write_text(json.dumps({"sender":"station@example.test"}))
            smtp = connect.return_value
            delivery.tick(self.now-timedelta(minutes=1))
            self.assertFalse(Delivery.objects.exists())
            smtp.send_message.side_effect = [None, smtplib.SMTPDataError(451,b"temporary")]
            delivery.tick(self.now)
            self.assertEqual(Delivery.objects.count(),2)
            first,second = list(Delivery.objects.order_by("pk"))
            self.assertEqual(first.state,Delivery.State.SENT)
            self.assertEqual(second.state,Delivery.State.WAIT)
            msg = smtp.send_message.call_args_list[0].args[0]
            self.assertEqual(str(msg["To"]),first.recipient)
            self.assertIsNone(msg["Cc"])
            attachment, = msg.iter_attachments()
            self.assertEqual(attachment.get_payload(decode=True), bytes(first.report.workbook))
            self.assertEqual(attachment.get_filename(), report.filename(self.day))
            delivery.tick(self.now+timedelta(minutes=1))
            self.assertEqual(smtp.send_message.call_count,2)
            smtp.send_message.side_effect = smtplib.SMTPServerDisconnected()
            delivery.tick(self.now+timedelta(minutes=5))
            second.refresh_from_db()
            self.assertEqual(second.state,Delivery.State.UNKNOWN)
            delivery.tick(self.now+timedelta(hours=2))
            self.assertEqual(smtp.send_message.call_count,3)
            self.cfg.enabled = False
            self.cfg.save()
            delivery.tick(self.now+timedelta(days=1))
            self.assertEqual(ReportArchive.objects.count(),1)

    def test_solar_schedule_and_daylight_meter_delay(self):
        day = date(2026, 12, 7)
        due = datetime.combine(day, time(17, 10), LOCAL)
        self.assertEqual(report.evening_due(day), due)
        self.assertEqual(report.evening_due(date(2026, 6, 21)).time(), time(21, 10))
        self.cfg.mode = ReportSettings.Mode.SOLAR
        self.cfg.next_solar_day = day
        self.cfg.save()
        start = datetime.combine(day, time.min, LOCAL)
        # A genuine zero is complete. Five inverters for the last hour is incomplete.
        rows = [(start + timedelta(hours=h), 6, D(0), "live") for h in range(8, 16)]
        rows.append((start + timedelta(hours=16), 5, D(14), "live"))
        rows.append((start + timedelta(hours=17), 6, D(100), "live"))
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CREDENTIALS_DIRECTORY=folder), \
                patch.object(report.live, "available_tables", return_value=(True, False)), \
                patch.object(report.live, "hourly_history", return_value=rows) as read, \
                patch.object(delivery.transport, "connect") as connect:
            Path(folder, "smtp.json").write_text(json.dumps({"sender": "station@example.test"}))
            delivery.tick((due - timedelta(minutes=1)).astimezone(dt_timezone.utc))
            read.assert_not_called()
            delivery.tick(due)
            self.assertFalse(ReportArchive.objects.exists())
            connect.assert_not_called()
            rows[-2] = (start + timedelta(hours=16), 6, D(18), "live")
            delivery.tick(due + timedelta(minutes=5))
            r = ReportArchive.objects.get(day=day)
            self.assertIn("07.12.2026", r.subject)
            self.assertIn("9 из 9", r.body)
            data = values(r.workbook)
            self.assertEqual((data["D10"], data["D18"]), ("0", "18"))
            self.assertNotIn("D19", data)
            self.assertEqual(Delivery.objects.filter(state=Delivery.State.SENT).count(), 2)
            self.cfg.refresh_from_db()
            self.assertEqual(self.cfg.next_solar_day, day + timedelta(days=1))
            delivery.tick(due + timedelta(minutes=10))
            self.assertEqual(connect.return_value.send_message.call_count, 2)

    def test_solar_wait_timeout_and_catch_up_after_midnight(self):
        day = date(2026, 12, 7)
        due = report.evening_due(day)
        start = datetime.combine(day, time.min, LOCAL)
        rows = [(start + timedelta(hours=h), 6, D(0), "archive") for h in range(8, 16)]
        self.cfg.mode = ReportSettings.Mode.SOLAR
        self.cfg.next_solar_day = day
        self.cfg.save()
        with patch.object(report.live, "available_tables", return_value=(True, True)), \
                patch.object(report.live, "hourly_history", return_value=rows), \
                patch.object(delivery, "deliver") as send, \
                tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CREDENTIALS_DIRECTORY=folder):
            Path(folder, "smtp.json").write_text("{}")
            delivery.tick(due + report.METER_WAIT - timedelta(seconds=1))
            self.assertFalse(ReportArchive.objects.exists())
            send.assert_not_called()
            partial = report.build(day, evening_at=due + report.METER_WAIT, wait_for_meters=True)
            self.assertIn("16:00–17:00", partial.body)
            self.assertIn("8 из 9", values(partial.workbook)["A28"])
            self.assertNotIn("D18", values(partial.workbook))
            delivery.tick(start + timedelta(days=1, minutes=5))
            self.assertEqual(ReportArchive.objects.get().day, day)
            self.assertEqual(send.call_count, 2)
            self.cfg.refresh_from_db()
            self.assertEqual(self.cfg.next_solar_day, day + timedelta(days=1))

    def test_solar_preview_today_uses_closed_hours_without_sending(self):
        self.cfg.mode = ReportSettings.Mode.SOLAR
        self.cfg.save()
        now = datetime(2026, 12, 7, 14, 30, tzinfo=LOCAL)
        self.client.force_login(get_user_model().objects.create_superuser("preview", "preview@example.test", "example"))
        with patch.object(timezone, "now", return_value=now), \
                patch.object(report.live, "available_tables", return_value=(False, False)), \
                patch.object(report.live, "hourly_history", return_value=[]) as read:
            response = self.client.get(reverse("admin:jezsolar_daily_preview"))
            self.assertContains(response, "07.12.2026")
            self.assertEqual(read.call_args.args[2], now.replace(minute=0))
            self.assertFalse(ReportArchive.objects.exists())
            self.assertFalse(Delivery.objects.exists())

    def test_archive_plan_and_fallback(self):
        for source,qty in (("plan",10),("final",12)):
            PlanHour.objects.create(source=source,hour=self.start,power_kw=qty,energy_kwh=qty)
        with patch("dashboard.live.available_tables",return_value=(False,False)), \
                patch("dashboard.live.hourly_history",return_value=[(self.start,5,D(5),"live")]):
            x = values(report.build(self.day).workbook)
            self.assertEqual(D(x["C2"]),10)
            self.assertNotIn("D2",x)
            PlanSync.objects.create(source="plan", excluded_days=str(self.day))
            self.assertEqual(D(values(report.build(self.day).workbook)["C2"]),12)
            issue = MorningIssue.objects.create(issued_at=self.start-timedelta(days=1),report_id=1,sha256="0"*64,attachment=b"ref")
            MorningDay.objects.create(day=self.day, issue=issue,hours_kw=["13"]+[None]*23)
            self.assertEqual(D(values(report.build(self.day).workbook)["C2"]),13)

    @skipUnless(connection.vendor=="postgresql","PostgreSQL counter arithmetic")
    def test_full_hour_from_real_counter_query(self):
        with connection.cursor() as cursor:
            cursor.execute("""CREATE TEMP TABLE telemetry_jezsolar_pilot
                (slot_start timestamptz, observed_at timestamptz, unit_id integer, total_energy_kwh numeric)""")
            for h in range(4):
                for unit in range(1, 7):
                    if h==3 and unit==6:
                        continue
                    stamp = self.start+timedelta(hours=h)
                    cursor.execute("INSERT INTO telemetry_jezsolar_pilot VALUES (%s,%s,%s,%s)",
                                   [stamp,stamp,unit,100+max(0,h-1)])
        x = values(report.build(self.day).workbook)
        self.assertEqual((x["D2"],x["D3"]),("0","6"))
        self.assertNotIn("D4", x)


if __name__ == "__main__":
    call_command("makemigrations","jezsolar_reports",dry_run=True,check=True,verbosity=0)
    call_command("test",__name__,interactive=False,verbosity=1)
