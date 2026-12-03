"""Check recovery using an isolated two-day outage and native SmartLogger CSV."""
import csv
import io
import unittest
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from dashboard.recovery import LOCAL, TEN, read_export, recovered_slots


def snapshot(serial, rows):
    result = io.StringIO(newline="")
    writer = csv.writer(result)
    writer.writerows([["#SmartLogger SN: logger"], ["#INV SN: " + serial],
                      ["#Time", "Pac(kW)", "Eac(kWh)", "Eac Total(kWh)"]])
    for stamp, power in rows:
        writer.writerow([stamp.isoformat(sep=' '), power, "22.50", "1022.50", ""])
    result.seek(0)
    return result


class RecoveryTests(unittest.TestCase):
    def test_outage_partial_zero_conflict_and_replay(self):
        first = datetime(2026, 12, 1, tzinfo=LOCAL)
        stamps = [first + i * TEN for i in range(288)]
        identities = {("logger", str(u)): u for u in range(1, 7)}
        gaps = {u: set(stamps) for u in range(1, 7)}
        for u in range(1, 6):
            gaps[u].remove(first)  # Five responses already stored.
        points = defaultdict(set)
        for u in range(1, 7):
            rows = [(s + timedelta(minutes=m), "0" if s == first else str(m + 10))
                    for s in stamps for m in (0, 5)]
            if u == 3:
                rows.pop()  # One missing second sample.
            if u == 4:
                rows.append((stamps[-1], "100"))  # Conflicting device timestamp.
            for _ in range(2):
                read_export(snapshot(str(u), rows), identities, gaps, points, u)
        results = {(slot, u): (kw, daily, total) for slot, u, kw, daily, total in recovered_slots(gaps, points)}
        self.assertEqual(len(results), 288 * 6 - 5 - 2)
        self.assertEqual(results[first, 6][0], 0)
        self.assertEqual(results[stamps[1], 2], (Decimal("12.5"), Decimal("22.5"), Decimal("1022.5")))
        self.assertNotIn((stamps[-1], 3), results)
        self.assertNotIn((stamps[-1], 4), results)
        self.assertNotIn((first, 1), results)
        with self.assertRaises(ValueError):
            read_export(snapshot("1", []), identities, gaps, points, 2)


if __name__ == "__main__":
    unittest.main()
