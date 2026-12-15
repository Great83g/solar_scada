"""Run offline with PYTHONPATH=. python3 -B tests/test_askue_incremental.py."""
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jezsolar_askue import incremental as mod

LIMIT = 2 * 1024**2


class Traffic(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.source = self.state/'inbox'
        self.source.mkdir()
        self.db = []
        self.index = self.state/'files-v1.json'

    def file(self, name='day.xlsx', body=b'123', at=10):
        path = self.source/name
        path.write_bytes(body)
        os.utime(path, (at, at))
        return path

    def receive(self, name, body):
        digest = sha256(body).hexdigest()
        if any(row[1] == digest for row in self.db):
            return 'seen'
        self.db.append((name, digest, datetime.fromtimestamp(100, timezone.utc)))
        return 'active'

    def run_scan(self, **options):
        return mod.collect(self.source, self.state, list(self.db), self.receive, LIMIT, **options)

    def no_open(self, **options):
        with patch.object(mod, '_read', side_effect=AssertionError('Unexpected XLSX read')):
            stats = self.run_scan(**options)
        self.assertEqual((stats['read_files'], stats['read_bytes']), (0, 0))
        return stats

    def test_old_without_download_new_once_then_changed(self):
        for i in range(350):
            body = str(i).encode()
            name = 'ASKUE_JezSolar_' + sha256(body).hexdigest()[:16] + '.xlsx'
            self.file(name, body)
            self.receive(name, body)
        self.assertEqual(self.no_open(preview=True)['seed_hash'], 350)
        self.assertFalse(self.index.exists())
        self.assertEqual(self.no_open(seed_existing=True)['seed_hash'], 350)
        self.assertEqual(self.no_open()['cached'], 350)
        self.file(body=b'new')
        stats = self.run_scan()
        self.assertEqual((stats['cached'], stats['read_files'], stats['read_bytes']), (350, 1, 3))
        self.assertEqual(self.no_open()['cached'], 351)
        self.file(body=b'fix', at=120)
        self.assertEqual(self.no_open(preview=True)['candidates'], 1)
        self.assertEqual(self.run_scan()['read_files'], 1)
        self.assertEqual(self.no_open()['cached'], 351)

    def test_bootstrap_matches_only_exact_unique_old_names(self):
        for name in ['old.xlsx', 'later.xlsx', 'changed.xlsx', 'ASKUE_JezSolar_aaaaaaaaaaaaaaaa.xlsx']:
            self.file(name, name.encode(), 200 if name == 'later.xlsx' else 10)
            self.receive(name, name.encode())
        self.receive('changed.xlsx', b'another')
        stats = self.no_open(seed_existing=True)
        self.assertEqual((stats['seed_name'], stats['candidates']), (1, 3))
        self.assertEqual(self.run_scan()['read_files'], 3)
        self.no_open()

    def test_no_index_no_accidental_reload(self):
        self.file()
        self.receive('day.xlsx', b'123')
        for kwargs in ({}, {'initial_load': True}):
            with self.assertRaises(mod.IndexErrorAskue):
                self.no_open(**kwargs)
        self.no_open(seed_existing=True)
        self.index.write_text('{}')
        with self.assertRaises(mod.IndexErrorAskue):
            self.no_open()

    def test_missing_database_row_invalidates_cache(self):
        self.file()
        self.run_scan()
        self.db.clear()
        self.assertEqual(self.run_scan()['read_files'], 1)

    def test_batch_limit(self):
        for i in range(8):
            self.file(f'{i}.xlsx', str(i).encode())
        self.assertEqual(self.no_open(preview=True)['blocked'], 1)
        with self.assertRaises(mod.IndexErrorAskue):
            self.no_open()
        self.assertEqual(self.run_scan(initial_load=True)['read_files'], 8)
        self.no_open()

    def test_bytes_limit(self):
        for i in range(3):
            self.file(f'{i}.xlsx', b'a'*LIMIT)
        with self.assertRaises(mod.IndexErrorAskue):
            self.no_open()

    def test_pending_and_unsafe(self):
        self.file('~$t.xlsx')
        self.file('.t.xlsx')
        self.file('t.xls')
        self.file('oversize.xlsx', b'a'*(LIMIT+1))
        (self.source/'link.xlsx').symlink_to(self.source/'t.xls')
        (self.source/'working.xlsx').write_bytes(b'abc')
        stats = self.no_open()
        self.assertEqual((stats['files'], stats['pending'], stats['unreadable']), (3, 1, 2))

    def test_db_failure_retried(self):
        self.file()
        with patch.object(self, 'receive', side_effect=RuntimeError('db')):
            with self.assertRaises(RuntimeError):
                self.run_scan()
        self.assertEqual(self.run_scan()['read_files'], 1)

    def test_replaced_between_listing_and_open(self):
        path = self.file()
        real_read = mod._read
        def replace(p, info, stats):
            self.file('replacement.tmp', b'xyz', 120).replace(path)
            return real_read(p, info, stats)
        with patch.object(mod, '_read', replace):
            stats = self.run_scan()
        self.assertEqual((stats['pending'], stats['read_bytes'], len(self.db)), (1, 0, 0))
        self.assertEqual(self.run_scan()['active'], 1)

    def test_mount_missing(self):
        with patch.object(mod, 'SHARE', self.source), self.assertRaises(mod.IndexErrorAskue):
            self.no_open(preview=True)


if __name__ == '__main__':
    unittest.main()
