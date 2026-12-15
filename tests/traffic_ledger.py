"""Offline tests. Run from the project root with python3 -B tests/traffic_ledger.py."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy/jezsolar/traffic'))
from ledger import record, report


class TrafficLedger(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.p = Path(directory.name) / 'traffic ?#.sqlite'
        self.t = int(datetime.fromisoformat('2026-12-31T23:59:45+05:00').timestamp())

    def test_start_restart_and_month_boundary(self):
        t = self.t
        with self.assertRaises(FileNotFoundError):
            report(self.p, t)
        self.assertFalse(self.p.exists())
        record(self.p, t, 'A', 100, 200)
        self.assertEqual(report(self.p, t)['days'], {})
        record(self.p, t + 60, 'A', 141, 215)
        record(self.p, t + 60, 'A', 142, 216)
        record(self.p, t + 120, 'A', 145, 222)
        result = report(self.p, t + 120)
        self.assertEqual(result['days'], {'2026-12-31': [10, 3], '2027-01-01': [35, 19]})
        self.assertEqual(result['hours'], {'2027-01-01T00': [35, 19]})
        self.assertEqual((result['first'],result['last'],result['gaps']), (t, t+120, 0))
        self.assertEqual(result['plan_bytes'], 50_000_000_000)
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertFalse(result['stale'])
        self.assertTrue(report(self.p, t + 301)['stale'])
        self.assertTrue(report(self.p, t + 119)['stale'])

    def test_reset_or_decrease_preserves_past_data_and_leaves_holes(self):
        t = self.t
        record(self.p, t - 60, 'A', 50, 80)
        record(self.p, t, 'A', 70, 90)
        record(self.p, t + 86420, 'B', 1200, 1200)
        record(self.p, t + 86480, 'B', 0, 1300)
        record(self.p, t + 86540, 'B', 3, 1303)
        result = report(self.p, t + 86540)
        self.assertEqual(result['days'], {'2026-12-31': [20, 10], '2027-01-02': [3, 3]})
        self.assertEqual(result['gaps'], 2)
        self.assertEqual(result['gap_days'], ['2026-12-31', '2027-01-01', '2027-01-02'])
        result = report(self.p, t + 32 * 86400)
        self.assertEqual(result['days'], {'2027-01-02': [3, 3]})
        self.assertEqual(result['gap_days'], ['2027-01-02'])
        self.assertEqual(result['hours'], {})

    def test_late_sample_conserves_totals_and_marks_uncertain_hours(self):
        t = self.t
        record(self.p, t, 'boot-id', 0, 0)
        record(self.p, t + 7215, 'boot-id', 7215, 211)
        result = report(self.p, t + 7215)
        self.assertEqual(result['gaps'], 1)
        self.assertEqual(result['hours'], {'2027-01-01T00': [3600, 105], '2027-01-01T01': [3600, 106]})
        self.assertEqual(result['days'], {'2026-12-31': [15, 0], '2027-01-01': [7200, 211]})

    def test_errors_do_not_advance_checkpoint(self):
        t = self.t
        record(self.p, t, 'A', 2**63, 0)
        for sample in [(t-1, 'A', 1, 2), (t+1, '', 1, 2), (t+1, 'A', -1, 0),
                       (t+1, 'A', 1, True), (t+1, 'A', 0, 2**64)]:
            with self.assertRaises(ValueError):
                record(self.p, *sample)
        with self.assertRaises(OverflowError):
            record(self.p, t + 3600, 'A', 2**63, 2**64 - 1)
        self.assertEqual(report(self.p, t)['gaps'], 0)
        record(self.p, t + 15, 'A', 2**63 + 100, 0)
        self.assertEqual(report(self.p, t + 15)['days'], {'2026-12-31': [100, 0]})

    def test_read_only_and_foreign_database(self):
        with closing(sqlite3.connect(self.p)) as db:
            db.execute('CREATE TABLE app(value INTEGER)')
        body = self.p.read_bytes()
        with self.assertRaises(ValueError):
            record(self.p, self.t, 'A', 0, 0)
        self.assertEqual(self.p.read_bytes(), body)
        self.p.unlink()
        record(self.p, self.t, 'A', 0, 0)
        before = self.p.stat().st_mtime_ns
        self.p.chmod(0o440)
        self.assertEqual(report(self.p, self.t)['last'], self.t)
        self.assertEqual(self.p.stat().st_mtime_ns, before)
        self.assertEqual(list(self.p.parent.iterdir()), [self.p])


if __name__ == '__main__':
    unittest.main()
