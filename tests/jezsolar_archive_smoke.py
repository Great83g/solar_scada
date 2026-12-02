"""Integration smoke test against a disposable PostgreSQL named solar_scada."""
import csv
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

import django
from django.conf import settings
from django.db import connection, transaction
from psycopg import sql

from tools import jezsolar_archive as archive


def write_csv(zf, name, header, rows):
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(header)
    writer.writerows(rows)
    zf.writestr(name, stream.getvalue().encode("utf-8-sig"))


def sample(path, changed=False):
    with ZipFile(path, "w") as zf:
        times = ["2026-06-28 19:10:00", "2026-12-02 12:00:00"]
        rows = [[f"COM{port}-{addr}", stamp, "1.000", "0"] for stamp in times
                for port in (1, 2) for addr in (12, 13, 14)]
        rows.append(["COM1-12", times[0], "2.000", "1"])
        write_csv(zf, archive.RAW, ["inverter", "timestamp", "Pac(kW)", "alarm"], rows)
        write_csv(zf, archive.TEN, ["interval_start_local", "station_power_kw", "quality"],
                  [[times[0], "0", "ok"], [times[1], "", "missing"]])
        write_csv(zf, archive.HOUR, ["interval_start_local", "station_avg_kw"],
                  [[times[0], "4" if changed else "3"]])


class ImportTests(unittest.TestCase):
    def test_import_rerun_conflict_and_rollback(self):
        from dashboard.live import combine_history
        with tempfile.TemporaryDirectory() as temp, transaction.atomic():
            schema = sql.Identifier("test_archive_" + uuid4().hex)
            with connection.cursor() as cur:
                cur.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
                cur.execute(sql.SQL("SET LOCAL search_path TO {}").format(schema))
            path = Path(temp) / "archive.zip"
            sample(path)
            with patch.multiple(archive, EXPECTED_RAW=13, EXPECTED_TEN=1, EXPECTED_HOUR=1):
                with patch.object(archive, "EXPECTED_RAW", 14), self.assertRaises(ValueError):
                    archive.run(path)
                with connection.cursor() as cur:
                    cur.execute("SELECT to_regclass('telemetry_jezsolar_archive_rows')")
                    self.assertIsNone(cur.fetchone()[0])
                archive.run(path)
                archive.run(path)
                sample(path, changed=True)
                with self.assertRaises(ValueError):
                    archive.run(path)
                with connection.cursor() as cur:
                    cur.execute("SELECT count(*) FROM telemetry_jezsolar_archive_rows")
                    self.assertEqual(cur.fetchone()[0], 16)
                    cur.execute("SELECT cells->>1 FROM telemetry_jezsolar_archive_rows WHERE dataset=%s", (archive.HOUR,))
                    self.assertEqual(cur.fetchone()[0], "3")
                    cur.execute("SELECT count(*) FROM telemetry_jezsolar_archive_rows WHERE dataset=%s AND device_key='COM1-12'", (archive.RAW,))
                    self.assertEqual(cur.fetchone()[0], 3)
                self.assertEqual(combine_history([(1, 5, 30), (2, 6, 0)], [(1, 6, 40), (2, 6, 5)]),
                                 [(1, 6, 40, "archive"), (2, 6, 0, "live")])
            transaction.set_rollback(True)


if __name__ == "__main__":
    settings.configure(SECRET_KEY="test", USE_TZ=True, INSTALLED_APPS=["django.contrib.contenttypes","django.contrib.auth"],
                       DATABASES={"default": {"ENGINE":"django.db.backends.postgresql", "NAME":"solar_scada",
                                             "HOST":os.environ["PGHOST"],"USER":os.environ["PGUSER"],
                                             "PASSWORD":os.environ["PGPASSWORD"]}})
    django.setup()
    unittest.main()
