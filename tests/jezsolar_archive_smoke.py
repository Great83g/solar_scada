"""Integration smoke test against a disposable PostgreSQL named solar_scada."""
import csv
import io
import os
import tempfile
import unittest
from pathlib import Path
from openpyxl import load_workbook
from datetime import datetime, timedelta
from types import SimpleNamespace
import json
from unittest.mock import patch
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

import django
from django.conf import settings
from django.db import connection, transaction
from django.test import RequestFactory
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
        write_csv(zf, archive.HOUR, ["ds", "power_kw"],
                  [[times[0], "4" if changed else "3"]])


class ImportTests(unittest.TestCase):
    def test_november_report_matches_chart_and_keeps_gaps(self):
        from dashboard.live import LOCAL, UNITS, data, export_history
        from dashboard.report import SHEET

        def request(view, first, last, interval):
            req = RequestFactory().get("/", {"from": first, "to": last, "interval": interval})
            req.user = SimpleNamespace(is_authenticated=True)
            return view(req)

        with transaction.atomic(), connection.cursor() as c:
            schema = sql.Identifier("test_export_" + uuid4().hex)
            c.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            c.execute(sql.SQL("SET LOCAL search_path TO {}").format(schema))
            archive.prepare(c)
            first = datetime(2026, 11, 1, tzinfo=LOCAL)
            for dataset, headers in [(archive.RAW, ["Pac(kW)", "Eac Total(kWh)"]),
                                     (archive.HOUR, ["power_kw"]),
                                     (archive.TEN, ["station_kw"])]:
                c.execute("INSERT INTO telemetry_jezsolar_archive_files VALUES (%s,'x',%s,0)",
                          (dataset, json.dumps(headers)))
            for line, value in enumerate(["0", "12.34567"], 1):
                c.execute("""
                    INSERT INTO telemetry_jezsolar_archive_rows (dataset,line_no,observed_at,cells)
                    VALUES (%s,%s,%s,%s)
                """, (archive.HOUR, line, first + timedelta(hours=line - 1), json.dumps([value])))
            for line, name in enumerate(UNITS.values(), 1):
                for minute, power, total in [(0,"0","50"), (5,"2","50"), (60,"0","50")]:
                    c.execute("""
                        INSERT INTO telemetry_jezsolar_archive_rows
                        (dataset,line_no,observed_at,device_key,cells) VALUES (%s,%s,%s,%s,%s)
                    """, (archive.RAW, line * 100 + minute, first + timedelta(minutes=minute),
                          name, json.dumps([power, total])))
            c.execute("""
                INSERT INTO telemetry_jezsolar_archive_rows
                (dataset,line_no,observed_at,station_kw,cells) VALUES (%s,1,%s,6,'[]')
            """, (archive.TEN, first))
            params = ("2026-11-01", "2026-11-30", "60")
            chart = json.loads(request(data, *params).content)
            response = request(export_history, *params)
            self.assertIn("JezSolar_2026-11-01_2026-11-30_60min.xlsx", response["Content-Disposition"])
            self.assertEqual(len(chart["history"]), 720)
            self.assertEqual((chart["energy_hours"], chart["energy_expected_hours"]), (2, 720))
            self.assertEqual(chart["history_energy_kwh"], "12.34567")

            def cells(response):
                with ZipFile(io.BytesIO(response.content)) as book:
                    sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet2.xml"))
                return [{cell.attrib["r"]: "".join(cell.itertext()) for cell in row}
                        for row in sheet.findall(f".//{{{SHEET}}}row")]

            report = cells(response)
            self.assertEqual(len(report), 721)
            point = chart["history"][1]
            self.assertEqual((report[2]["A3"], report[2]["B3"], report[2]["C3"]),
                             (point["date"], point["time"], point["kw"]))
            self.assertEqual((report[1]["C2"], report[1]["D2"], report[1]["J2"]), ("0", "0", "Полные"))
            self.assertIsNone(chart["history"][2]["kw"])
            self.assertNotIn("C4", report[3])
            self.assertEqual(report[3]["J4"], "Нет данных")
            ten_minutes = cells(request(export_history, "2026-11-01", "2026-11-01", "10"))
            self.assertEqual((ten_minutes[1]["C2"], ten_minutes[1]["D2"]), ("6", "1"))
            def workbook(response):
                return load_workbook(io.BytesIO(response.content), data_only=True)

            month = workbook(response)
            self.assertEqual(month.sheetnames, ["Сводка", "История мощности"])
            self.assertEqual(month.active["C5"].value, 12.34567)
            self.assertEqual(month.active["C6"].value, "2 из 720 · неполный период")
            self.assertFalse(month.active._charts)
            month.close()

            # The irradiance register uses measured ten-minute slots. A quality-checked
            # archive mean replaces the live value for the same slot; it isn't counted twice.
            c.execute("""CREATE TABLE telemetry_jezsolar_meteo
                      (slot_start timestamptz, input_register int, reported_value float8, unit text, quality text)""")
            c.execute("""CREATE TABLE jezsolar_meteo_archive
                      (slot timestamptz, device text, channel text, kind text, aggregation text,
                       interval_seconds int, quality text, value numeric, unit text)""")
            c.executemany("INSERT INTO telemetry_jezsolar_meteo VALUES (%s,100,%s,'W/m²',%s)",
                          [(first + timedelta(minutes=n*10), n*10, "reported" if n != 7 else "unavailable")
                           for n in range(8)])
            c.execute("""INSERT INTO jezsolar_meteo_archive VALUES
                      (%s,'D222152','Solar Sensor;solar_irradiance','statistics','Avg',600,'reported',70,'W/m²')""",
                      [first + timedelta(minutes=10)])
            for step in ("10", "60"):
                day = workbook(request(export_history, "2026-11-01", "2026-11-01", step))
                summary, detail = day.worksheets
                self.assertEqual(summary["C5"].value, float(chart["history_energy_kwh"]))
                self.assertEqual(summary["C6"].value, "2 из 24 · неполный период")
                self.assertEqual(len(summary._charts), 1)
                parts = summary._charts[0]._charts
                self.assertEqual([p.series[0].val.numRef.f for p in parts],
                                 [f"'История мощности'!$C$2:$C${detail.max_row}", f"'История мощности'!$K$2:$K${detail.max_row}"])
                self.assertEqual(sum(cell.value for cell in detail["L"][1:] if cell.value is not None), 12.34567)
                self.assertEqual(detail["L2"].value, 0)
                if step == "10":
                    self.assertEqual((detail["K2"].value, detail["K3"].value, detail["K9"].value), (0, 70, None))
                    self.assertIsNone(detail["L3"].value)
                else:
                    self.assertEqual(detail["K2"].value, 35)
                    self.assertIsNone(detail["K3"].value)
                day.close()
            empty = workbook(request(export_history, "2026-11-02", "2026-11-02", "60"))
            self.assertEqual(empty.active["C5"].value, "Нет данных")
            empty.close()
            three_months = json.loads(request(data, "2026-09-01", "2026-11-30", "60").content)
            self.assertEqual(len(three_months["history"]), 91 * 24)
            self.assertEqual(three_months["history"][-1]["date"], "2026-11-30")
            transaction.set_rollback(True)

    def test_hourly_chart_uses_counter_deltas_and_valid_archive(self):
        from dashboard.live import LOCAL, data
        from tools.jezsolar_db_pilot import CREATE_TABLE

        def request(step):
            req = RequestFactory().get("/data/", {"date":"2026-07-01", "interval":step})
            req.user = SimpleNamespace(is_authenticated=True)
            return data(req)

        with transaction.atomic(), connection.cursor() as c:
            schema = sql.Identifier("test_chart_" + uuid4().hex)
            c.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            c.execute(sql.SQL("SET LOCAL search_path TO {}").format(schema))
            c.execute(CREATE_TABLE)
            archive.prepare(c)
            c.execute("INSERT INTO telemetry_jezsolar_archive_files VALUES (%s,'x',%s,1)",
                      (archive.HOUR, json.dumps(["ds","power_kw"])))
            start = datetime(2026, 7, 1, tzinfo=LOCAL)
            c.execute("""INSERT INTO telemetry_jezsolar_archive_rows
                      (dataset,line_no,observed_at,cells) VALUES (%s,1,%s,%s)""",
                      (archive.HOUR, start, json.dumps(["2026-07-01 00:00:00","0.0"])))
            # 21:00 to 22:00 is incomplete, 22:00 to 23:00 has one reset,
            # 23:00 to the following midnight is complete and contributes 6 kWh.
            for h in (21,22,23,24):
                slot = start + timedelta(hours=h)
                for unit in range(1,7):
                    delay = 90 if (h,unit)==(21,6) else 1
                    counter = h + (100 if h==22 and unit==1 else 0)
                    c.execute("INSERT INTO telemetry_jezsolar_pilot VALUES (%s,%s,%s,5,8,%s)",
                              (slot,unit,slot+timedelta(seconds=delay),counter))
            result = json.loads(request("60").content)
            self.assertEqual(result["energy_hours"], 2)
            self.assertEqual(float(result["history_energy_kwh"]), 6.0)
            self.assertEqual([row["time"] for row in result["history"]], ["00:00","21:00","22:00","23:00"])
            self.assertEqual([row["kw"] is None for row in result["history"]], [False,True,True,False])
            ten = json.loads(request("10").content)
            self.assertEqual(ten["history_energy_kwh"], result["history_energy_kwh"])
            self.assertEqual(float(ten["history"][-1]["kw"]), 30)
            self.assertEqual(request("15").status_code,400)
            transaction.set_rollback(True)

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
    settings.configure(SECRET_KEY="test", USE_TZ=True, INSTALLED_APPS=["django.contrib.contenttypes","django.contrib.auth","operator_plan"],
                       DATABASES={"default": {"ENGINE":"django.db.backends.postgresql", "NAME":"solar_scada",
                                             "HOST":os.environ["PGHOST"],"USER":os.environ["PGUSER"],
                                             "PASSWORD":os.environ["PGPASSWORD"]}})
    django.setup()
    unittest.main()
