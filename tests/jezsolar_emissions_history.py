"""Exercise the station's real hourly queries, dated factors and incremental installer."""
from datetime import datetime, timedelta
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from django.conf import settings

settings.configure(SECRET_KEY="test", USE_TZ=True, TIME_ZONE="Asia/Almaty", ROOT_URLCONF=__name__,
    DATABASES={"default": {"ENGINE": "django.db.backends.postgresql", "NAME": "solar_scada",
        "HOST": os.environ["PGHOST"], "PORT": os.getenv("PGPORT", "5432"),
        "USER": os.getenv("PGUSER", "postgres"), "PASSWORD": os.getenv("PGPASSWORD", "")}},
    INSTALLED_APPS=["django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
                    "django.contrib.sessions", "django.contrib.messages", "jezsolar_emissions"],
    MIDDLEWARE=["django.contrib.sessions.middleware.SessionMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware",
                "django.contrib.messages.middleware.MessageMiddleware"],
    TEMPLATES=[{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True, "OPTIONS": {
        "context_processors": ["django.contrib.auth.context_processors.auth", "django.template.context_processors.request",
                               "django.contrib.messages.context_processors.messages"]}}])
import django
django.setup()
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import path, reverse
from dashboard import live
from jezsolar_emissions.history import summary, sync
from jezsolar_emissions.models import EmissionHour, GridFactor

urlpatterns = [path("admin/", admin.site.urls)]
ROOT = Path(__file__).resolve().parents[1]


class HistoryTest(TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 5, 22, tzinfo=live.LOCAL)
        self.end = self.start + timedelta(hours=5, minutes=50)
        with connection.cursor() as cur:
            cur.execute("""CREATE TEMP TABLE telemetry_jezsolar_pilot (slot_start timestamptz, unit_id integer,
                total_energy_kwh numeric, observed_at timestamptz, active_power_kw numeric, daily_energy_kwh numeric)""")
            cur.execute("""CREATE TEMP TABLE telemetry_jezsolar_archive_files(dataset text, headers jsonb)""")
            cur.execute("""CREATE TEMP TABLE telemetry_jezsolar_archive_rows(dataset text, observed_at timestamptz,
                            cells jsonb, station_kw numeric)""")
            cur.execute("""INSERT INTO telemetry_jezsolar_archive_files VALUES ('station_hourly.csv','["power_kw"]')""")
            for h, meter in enumerate([1000, 1000, 1010, 1015, 1020, 1022, 1025]):
                stamp = self.start + timedelta(hours=h)
                for unit in range(1, 7):
                    if unit == 6 and h == 4:
                        continue
                    cur.execute("INSERT INTO telemetry_jezsolar_pilot VALUES (%s,%s,%s,%s,0,0)", [stamp, unit, meter, stamp])

    def test_history_backfill_versions_and_missing_boundary(self):
        sync(self.end)
        self.assertEqual(list(EmissionHour.objects.order_by("hour").values_list("energy_kwh", flat=True)), [0, 60, 30])
        self.assertFalse(EmissionHour.objects.filter(avoided_kg__isnull=False).exists())
        day = self.start.date()
        next_day = day + timedelta(days=1)
        self.assertFalse(summary(self.start, self.end, self.end)["configured"])
        f = GridFactor.objects.create(valid_from=next_day, kg_per_kwh="0.7", source="Согласование A", source_year=2026)
        sync(self.end)
        result = summary(self.start, self.end, self.end)
        self.assertEqual((result["kg"], result["calculated"], result["measured"], result["expected"]), (21, 1, 3, 5))
        GridFactor.objects.create(valid_from=day, kg_per_kwh="0.5", source="Согласование Б", source_year=2025)
        sync(self.end)
        self.assertEqual(EmissionHour.objects.get(hour=self.start).avoided_kg, 0)
        self.assertEqual(summary(self.start, self.end, self.end)["kg"], 51)
        revision = GridFactor.objects.create(valid_from=next_day, kg_per_kwh="0.6", source="Исправление", source_year=2026)
        sync(self.end)
        hour = EmissionHour.objects.get(hour=self.start + timedelta(hours=2))
        self.assertEqual((hour.avoided_kg, hour.factor_id), (18, revision.pk))
        self.assertTrue(GridFactor.objects.filter(pk=f.pk).exists())
        with connection.cursor() as cur:
            cur.execute("INSERT INTO telemetry_jezsolar_archive_rows VALUES ('station_hourly.csv',%s,'[16]',NULL)",
                        [self.start + timedelta(hours=3)])
        sync(self.end, full=True)
        self.assertEqual(EmissionHour.objects.get(hour=self.start + timedelta(hours=3)).source, "archive")
        with connection.cursor() as cur:
            stamp = self.start + timedelta(hours=4)
            cur.execute("INSERT INTO telemetry_jezsolar_pilot VALUES (%s,6,1020,%s,0,0)", [stamp, stamp])
        sync(self.end)
        sync(self.end)
        self.assertEqual(summary(self.start, self.end, self.end)["kg"], Decimal("73.2"))
        self.assertEqual(EmissionHour.objects.count(), 5)
        with connection.cursor() as cur:
            cur.execute("DELETE FROM telemetry_jezsolar_pilot WHERE slot_start=%s", [self.start + timedelta(hours=4)])
        sync(self.end)
        self.assertEqual(EmissionHour.objects.count(), 4)

    def test_old_archive_correction_and_period_filter(self):
        old = self.start - timedelta(days=30)
        with connection.cursor() as cur:
            cur.execute("INSERT INTO telemetry_jezsolar_archive_rows VALUES ('station_hourly.csv',%s,'[39.3]',NULL)", [old])
        GridFactor.objects.create(valid_from=old.date(), kg_per_kwh="0.6", source="Проверка", source_year=2026)
        sync(self.end)
        self.assertEqual(EmissionHour.objects.get(hour=old).avoided_kg, Decimal("23.58"))
        with connection.cursor() as cur:
            cur.execute("UPDATE telemetry_jezsolar_archive_rows SET cells='[48.2]' WHERE observed_at=%s", [old])
        sync(self.end + timedelta(days=1))
        self.assertEqual(EmissionHour.objects.get(hour=old).avoided_kg, Decimal("28.92"))
        results = []
        for interval in ("10", "60"):
            request = RequestFactory().get("/", {"date": old.date().isoformat(), "interval": interval})
            request.user = SimpleNamespace(is_authenticated=True)
            with patch("dashboard.live.timezone.now", return_value=self.end):
                response = live.data(request)
            self.assertEqual(response.status_code, 200)
            results.append(json.loads(response.content)["co2"])
        self.assertEqual(results[0], results[1])
        self.assertEqual((Decimal(results[0]["kg"]),results[0]["expected"]), (Decimal("28.92"),24))

    def test_apply_existing_factor_without_reading_telemetry(self):
        sync(self.end)
        GridFactor.objects.create(valid_from=self.start.date() + timedelta(days=1), kg_per_kwh="0.698",
                                  source="Проверка", source_year=2022)
        waiting = summary(self.start, self.end, self.end)
        self.assertEqual((waiting["eligible"], waiting["measured"], waiting["calculated"]), (1, 3, 0))
        with patch.object(live, "hourly_history", side_effect=AssertionError("unexpected telemetry scan")):
            for expected in (1, 0):
                output = io.StringIO()
                call_command("jezsolar_sync_emissions", "--factors-only", stdout=output)
                self.assertIn(f"Пересчитано часов: {expected}.", output.getvalue())
        done = summary(self.start, self.end, self.end)
        self.assertEqual((done["eligible"], done["calculated"], done["kg"]), (1, 1, Decimal("20.94")))

    def test_admin_adds_a_version(self):
        sync(self.end)
        self.assertFalse(EmissionHour.objects.filter(avoided_kg__isnull=False).exists())
        admin_user = get_user_model().objects.create_superuser("owner", "owner@example.test", "test")
        self.client.force_login(admin_user)
        form = reverse("admin:jezsolar_emissions_gridfactor_add")
        values = {"valid_from": "2026-12-01", "kg_per_kwh": "0.5", "source": "Утверждённый документ", "source_year": 2026}
        self.assertEqual(self.client.post(form, values).status_code, 302)
        saved = GridFactor.objects.get()
        fresh = summary(self.start, self.end, self.end)
        self.assertEqual((fresh["eligible"], fresh["calculated"], fresh["kg"]), (3, 3, 45))
        self.assertEqual(self.client.post(reverse("admin:jezsolar_emissions_gridfactor_change", args=[saved.pk]),
                                         dict(values, kg_per_kwh="0.9")).status_code, 403)
        self.assertContains(self.client.get(reverse("admin:jezsolar_emissions_emissionhour_changelist")), "Почасовая история CO₂")


class InstallerTest(SimpleTestCase):
    def test_repeat_on_customized_station(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "co2.zip"
            subprocess.run([sys.executable, ROOT / "deploy/jezsolar/emissions/build.py", archive], check=True)
            with ZipFile(archive) as outer, ZipFile(io.BytesIO(outer.read("JezSolarCO2.pyz"))) as inner:
                self.assertIsNone(outer.testzip())
                self.assertIsNone(inner.testzip())
                self.assertIn("01_CO2_HISTORY.cmd", outer.namelist())
                inner.extractall(root / "payload")
            sys.path.insert(0, str(root / "payload"))
            try:
                from install import stage_files
                from hooks import HOOKS
                stage = root / "station"
                custom = {}
                for path, hooks in HOOKS.items():
                    dest = stage / path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    original = (ROOT / path).read_text()
                    before = original
                    for anchor, prefix, suffix in hooks:
                        before = before.replace(prefix + anchor + suffix, anchor)
                    extra = "\n# station-only edit\n" if path.suffix == ".py" else "\n<!-- station-only edit -->\n"
                    dest.write_text(before + extra)
                    custom[path] = original + extra
                (stage / "site_settings.py").write_text("INSTALLED_APPS=[]\n")
                for _ in range(2):
                    stage_files(stage, root / "payload")
                    for path, expected in custom.items():
                        self.assertEqual((stage / path).read_text(), expected)
                self.assertEqual((stage / "site_settings.py").read_text().count('find_spec("jezsolar_emissions")'), 1)
            finally:
                sys.path.pop(0)


if __name__ == "__main__":
    call_command("makemigrations", "jezsolar_emissions", dry_run=True, check=True, verbosity=0)
    call_command("test", __name__, interactive=False, verbosity=1)
