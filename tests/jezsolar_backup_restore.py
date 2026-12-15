"""Run with python3 tests/jezsolar_backup_restore.py on an unprivileged Ubuntu runner."""
from contextlib import chdir, closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy.jezsolar.backup import backup as b
from deploy.jezsolar.traffic.ledger import record


FIXTURE = """
CREATE TABLE telemetry_jezsolar_pilot (slot_start timestamptz, power numeric);
CREATE TABLE telemetry_jezsolar_meteo (slot_start timestamptz);
CREATE TABLE operator_plan_planhour (hour timestamptz);
CREATE TABLE operator_plan_morningissue (issued_at timestamptz);
CREATE TABLE jezsolar_askue_receipt (digest text PRIMARY KEY, day date, status text);
CREATE TABLE jezsolar_askue_meterhour (
    report_id text REFERENCES jezsolar_askue_receipt(digest), start timestamptz
);
INSERT INTO telemetry_jezsolar_pilot VALUES ('2026-12-14 12:00+05', 443.864);
INSERT INTO telemetry_jezsolar_meteo VALUES ('2026-12-14 12:10+05');
INSERT INTO operator_plan_planhour VALUES ('2026-12-14 13:00+05');
INSERT INTO operator_plan_morningissue VALUES ('2026-12-14 06:09+05');
INSERT INTO jezsolar_askue_receipt VALUES
    ('first', '2026-12-14', 'active'), ('second', '2026-12-15', 'rejected');
INSERT INTO jezsolar_askue_meterhour VALUES
    ('first', '2026-12-14 00:00+05'), ('second', '2026-12-15 00:00+05');
"""


class RestoreTest(unittest.TestCase):
    def test_round_trip(self):
        if os.geteuid() == 0:
            self.fail('Run the disposable cluster as an unprivileged user')
        bindir = Path(subprocess.check_output(['pg_config', '--bindir'], text=True).strip())
        with tempfile.TemporaryDirectory(dir='/tmp', prefix='jez-test-') as tmp, chdir(tmp):
            root = Path(tmp)
            data = root / 'data'
            # No inherited libpq options or system sockets, even for createdb and pg_restore.
            env = dict(PATH=f'{bindir}:/usr/bin:/bin', HOME=tmp, LANG='C.UTF-8',
                       PGHOST=tmp, PGPORT='56432', PGUSER='postgres', PGCONNECT_TIMEOUT='5')

            def pg(tool, *args, **kwargs):
                return subprocess.run([bindir / tool, *args], check=True, env=env, **kwargs)

            pg('initdb', '-D', data, '-U', 'postgres', '--auth-local=trust', '--auth-host=reject')
            pg('pg_ctl', '-D', data, '-l', root / 'postgres.log', '-o',
               f"-c listen_addresses='' -k {tmp} -p {env['PGPORT']}", '-w', 'start')
            try:
                with patch.object(b, 'pg', pg), patch.object(b, 'APP', root), \
                        patch.object(b, 'TRAFFIC', root / 'ledger.sqlite3'), \
                        patch.object(b, 'DB', 'fixture_source'):
                    self.check_snapshot(data)
            finally:
                pg('pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop')

    def check_snapshot(self, data):
        b.pg('createdb', '-T', 'template0', b.DB)
        b.pg('psql', '-Xw', '-v', 'ON_ERROR_STOP=1', '-d', b.DB, '-c', FIXTURE)
        db = b.database()
        self.assertEqual(Path(db['data']), data)
        history = b.APP / 'dashboard' / b.HISTORY
        history.parent.mkdir()
        history.write_text(json.dumps(dict(station=2, scope='main', days={'2026-12-14': [1] * 24})))
        at = int(datetime.fromisoformat('2026-12-14T12:00:00+05:00').timestamp())
        record(b.TRAFFIC, at, 'boot', 100, 200)
        record(b.TRAFFIC, at + 60, 'boot', 310, 430)
        cfg = dict(id='fixture', history=True, traffic=True, keep=0)
        b.snapshot(cfg, db)
        # Later samples in the live ledger must not change the saved copy.
        record(b.TRAFFIC, at + 120, 'boot', 1000, 2000)
        [(folder, info)] = list(b.completed(cfg))
        self.assertEqual(b.verify(folder, info), [])
        self.assertEqual(set(info['checksums']), {b.DUMP, b.HISTORY, b.LEDGER})
        self.assertEqual((folder / b.HISTORY).read_bytes(), history.read_bytes())
        uri = (folder / b.LEDGER).absolute().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True)) as ledger:
            self.assertEqual(ledger.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            self.assertEqual(ledger.execute('SELECT last FROM state').fetchall(), [(at + 60,)])
            self.assertEqual(ledger.execute('SELECT slot,rx,tx FROM hourly').fetchall(),
                             [('2026-12-14T12', 210, 230)])
        self.assertFalse(info['warnings'])
        self.assertEqual(info['latest']['ASKUE'], '2026-12-14')
        self.assertTrue(info['latest']['ASKUE hours'].startswith('2026-12-14 '))
        with patch.object(b, 'DB', 'fixture_restored'):
            b.pg('createdb', '-T', 'template0', b.DB)
            b.pg('pg_restore', '--exit-on-error', '--no-password', '-d', b.DB, folder / b.DUMP)
            self.assertEqual(b.latest(), info['latest'])
            self.assertEqual(b.query('SELECT power FROM telemetry_jezsolar_pilot'), '443.864')
            self.assertEqual(b.query('SELECT count(*) FROM jezsolar_askue_meterhour'), '2')
        with (folder / b.DUMP).open('ab') as archive:
            archive.write(b'corrupt')
        with self.assertRaisesRegex(RuntimeError, 'Checksum'):
            b.verify(folder, info)


if __name__ == '__main__':
    unittest.main()
