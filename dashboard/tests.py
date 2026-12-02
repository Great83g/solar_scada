from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase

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

    def test_access_and_date_validation(self):
        req = RequestFactory().get("/data/", {"date": "invalid"})
        req.user = AnonymousUser()
        self.assertEqual(data(req).status_code, 403)
        self.assertEqual(overview(req).status_code, 302)
        req.user = SimpleNamespace(is_authenticated=True)
        self.assertEqual(data(req).status_code, 400)
        self.assertContains(overview(req), "JezSolar")
