from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from .live import LOCAL, UNITS, data, overview, snapshot


class TelemetryTests(SimpleTestCase):
    def test_partial_and_zero_samples(self):
        slot = datetime(2026, 12, 2, 13, tzinfo=LOCAL)
        rows = [(slot, unit, slot, Decimal("0"), Decimal("1.2"), Decimal("5")) for unit in UNITS]
        complete = snapshot(rows, [(slot, 6, 0)], slot.date(), slot)
        self.assertEqual(complete["power"], 0)
        self.assertEqual(complete["energy"], Decimal("7.2"))
        self.assertFalse(complete["stale"])
        partial = snapshot(rows[:-1], [(slot, 5, 0)], slot.date(), slot + timedelta(minutes=16))
        self.assertIsNone(partial["power"])
        self.assertIsNone(partial["history"][0]["kw"])
        self.assertTrue(partial["stale"])
        self.assertIsNone(partial["devices"][-1]["kw"])

    def test_equipment_freshness_and_previous_response(self):
        slot = datetime(2026, 12, 2, 0, tzinfo=LOCAL)
        rows = [(slot, unit, slot, Decimal("0"), Decimal("0"), Decimal("5")) for unit in UNITS]
        full = snapshot(rows, [], slot.date(), slot)
        self.assertEqual(full["count"], 6)
        self.assertTrue(all(device["fresh"] and device["kw"] == 0 for device in full["devices"]))

        unit = rows[-1][1]
        previous = slot - timedelta(minutes=10)
        partial = snapshot(rows[:-1], [], slot.date(), slot, {unit: previous})
        self.assertEqual(partial["count"], 5)
        missing = partial["devices"][-1]
        self.assertEqual(missing["name"], UNITS[unit])
        self.assertFalse(missing["fresh"])
        self.assertIsNone(missing["kw"])
        self.assertEqual(missing["last_response"], "01.12.2026 23:50:00")

        stale = snapshot(rows, [], slot.date(), slot + timedelta(minutes=16))
        self.assertTrue(all(not device["fresh"] for device in stale["devices"]))

    def test_installed_equipment_photos(self):
        request = RequestFactory().get("/")
        request.user = SimpleNamespace(is_authenticated=True)
        page = overview(request)
        for route, count in (("sun2000_photo", 6), ("smartlogger_photo", 1), ("ammonit_photo", 1)):
            with self.subTest(route=route):
                url = reverse("dashboard:" + route)
                self.assertContains(page, f'src="{url}"', count=count)
                response = self.client.get(url)
                try:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response["Content-Type"], "image/webp")
                    self.assertEqual(next(iter(response.streaming_content))[8:12], b"WEBP")
                finally:
                    response.close()

    def test_access_and_date_validation(self):
        req = RequestFactory().get("/data/", {"date": "invalid"})
        req.user = AnonymousUser()
        self.assertEqual(data(req).status_code, 403)
        self.assertEqual(overview(req).status_code, 302)
        req.user = SimpleNamespace(is_authenticated=True)
        self.assertEqual(data(req).status_code, 400)
        self.assertContains(overview(req), "JezSolar")
