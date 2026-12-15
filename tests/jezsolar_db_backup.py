"""Run from repository root with python -m unittest discover -s tests -p jezsolar_db_backup.py."""
from contextlib import chdir, nullcontext, redirect_stdout
import io
import subprocess
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.jezsolar.backup import backup as b


class DiskTests(unittest.TestCase):
    def test_exclude_os_and_pg_and_duplicate_uuids(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            def volume(num,uuid):
                return dict(type='part',name='test',uuid=uuid,ro=False,fstype='ext4',
                            mountpoints=[tmp],**{'maj:min':num})

            def drive(num,parts):
                return dict(type='disk',uuid=None,children=parts,**{'maj:min':num})

            candidate = volume('8:17','backup')
            root = drive('8:0',[volume('8:1','system')])
            disk = drive('8:16',[candidate])
            graph = {'blockdevices':[root,disk]}
            info = dict(data='/data/pg',spaces=[])
            paths={tmp:'8:17'}

            def fake(*args):
                if args[0]=='lsblk':
                    return json.dumps(graph)
                return '/'

            with patch.object(b,'output',fake), patch.object(Path,'is_mount',return_value=True), \
                    patch.object(b,'devnum',side_effect=lambda p:paths.get(str(p),'8:1')):
                cfg=dict(uuid='backup',path=tmp)
                self.assertEqual(b.identify(cfg,info)['num'],'8:17')
                paths['/data/pg']='8:17'
                self.assertFalse(b.disks(info))
                paths.pop('/data/pg')
                paths['/data/pg/pg_wal']='8:17'
                self.assertFalse(b.disks(info))
                paths.pop('/data/pg/pg_wal')
                paths['/tablespace']='8:17'
                self.assertFalse(b.disks(dict(data='/data/pg',spaces=['/tablespace'])))
                paths.pop('/tablespace')
                root['children'].append(volume('8:2','backup'))
                self.assertFalse(b.disks(info))
                root['children'].pop()
                # A striped LV depending on both disks cannot be a backup target.
                root['children'].append(candidate)
                self.assertFalse(b.disks(info))
                root['children'].pop()
                candidate['mountpoints']=[None]
                with self.assertRaises(RuntimeError):
                    b.identify(cfg,info)
                candidate['mountpoints']=[tmp]
                candidate['uuid']='replacement'
                with self.assertRaises(RuntimeError):
                    b.identify(cfg,info)

    def test_no_fallback_when_destination_gone(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp), patch.object(b,'disks',return_value=[]):
            with self.assertRaises(RuntimeError):
                with b.target({'path':tmp,'uuid':'gone'}, {}, create=True):
                    self.fail()
            self.assertFalse(Path(b.FOLDER).exists())

    def test_retention_and_failed_export(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            cfg=dict(id='my-install',keep=0)

            def create(day,tag='my-install'):
                path=Path(f'scada-202604{day:02}-063500-01234567')
                path.mkdir(mode=0o700)
                record=dict(id=tag,name=path.name,db=b.DB,checksums={b.DUMP:'digest'})
                (path/'manifest.json').write_text(json.dumps(record))
                (path/b.DUMP).write_text('sample')
                (path/'SHA256SUMS').write_text('sample')
                return path

            other=create(1,'other')
            old=create(2)
            newer=create(3)
            newest=create(4)
            b.prune(cfg)
            self.assertTrue(old.exists())
            cfg['keep']=2
            with patch.object(b,'pg',side_effect=RuntimeError('interrupted')), \
                    patch.object(b,'RESERVE',0), self.assertRaises(RuntimeError):
                b.snapshot(cfg,dict(bytes=0))
            self.assertTrue(old.exists())
            self.assertFalse(list(Path('.').glob('.partial-*')))
            b.prune(cfg)
            self.assertFalse(old.exists())
            self.assertTrue(newer.exists() and newest.exists() and other.exists())


class NightTests(unittest.TestCase):
    def test_only_selected_disk(self):
        choices=[dict(path='/mnt/one'),dict(path='/mnt/two')]
        with self.assertRaises(RuntimeError):
            b.choose(choices,'/mnt/other',30)
        with self.assertRaises(RuntimeError):
            b.choose(choices,'/mnt/two',-1)
        self.assertEqual(b.choose(choices,'/mnt/two',30),(choices[1],30))

    def test_night_schedule(self):
        files=b.unit_files(dict(path='/mnt/backup'))
        self.assertIn('RequiresMountsFor=/mnt/backup',files[b.SERVICE])
        self.assertIn('OnCalendar=*-*-* 02:35:00 Asia/Qyzylorda',files[b.TIMER])
        self.assertIn('Persistent=false',files[b.TIMER])
        self.assertNotIn('OnBoot',files[b.TIMER])
        before=b.datetime(2026,12,31,2,34,tzinfo=b.ZONE)
        self.assertEqual(b.first_due(before).isoformat(),'2026-12-31T02:35:00+05:00')
        after=before+b.timedelta(hours=4)
        self.assertEqual(b.first_due(after).isoformat(),'2027-01-01T02:35:00+05:00')
        with tempfile.TemporaryDirectory() as tmp:
            for name,text in files.items():
                (Path(tmp)/name).write_text(text)
            subprocess.run(['systemd-analyze','verify',*(Path(tmp)/name for name in files)],check=True)

    def test_install_only_enables_timer(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(b,'BASE',Path(tmp)/'install'), \
                patch.object(b,'UNITS',Path(tmp)), patch.object(b,'TRAFFIC',Path(tmp)/'meter'/b.LEDGER), \
                patch.object(b,'output',return_value='active'), patch.object(b,'history',return_value=None), \
                patch.object(b.subprocess,'run',return_value=subprocess.CompletedProcess([],4,'not-found')), \
                patch.object(b,'install_files') as install, patch.object(b,'timer_status'), \
                patch.object(b,'run') as invoke, patch.object(b,'inspect') as inspect:
            item=dict(path=tmp,uuid='vol',free=b.RESERVE+1000)
            inspect.return_value=([item],dict(bytes=100))
            b.configure(tmp,30)
            config=install.call_args.args[0]
            self.assertEqual(config['uuid'],'vol')
            self.assertEqual(config['keep'],30)
            invoke.assert_called_once_with('systemctl','enable','--now',b.TIMER)
            item['free']=b.RESERVE+10
            with self.assertRaises(RuntimeError):
                b.configure(tmp,30)
            self.assertEqual(install.call_count,1)

    def test_waiting_before_first_run_only(self):
        now=b.datetime.now(b.ZONE)
        cfg=dict(path='/mnt/example',uuid='ok',first_due=b.first_due(now).isoformat())
        with patch.object(b,'read_config',return_value=cfg), patch.object(b,'database'), \
                patch.object(b,'check_units'), patch.object(b,'timer_status'), patch.object(b,'run'), \
                patch.object(b,'output',return_value='success') as output, \
                patch.object(b,'target',return_value=nullcontext()), patch.object(b,'completed',return_value=[]), \
                redirect_stdout(io.StringIO()) as messages:
            b.status()
            self.assertIn('WAITING',messages.getvalue())
            self.assertNotIn('STATUS OK',messages.getvalue())
            cfg['first_due']=(now-b.timedelta(hours=1)).isoformat()
            with self.assertRaisesRegex(RuntimeError,'missing'):
                b.status()
            output.return_value='exit-code'
            with self.assertRaisesRegex(RuntimeError,'failed'):
                b.status()

    def test_lost_meter_preserves_pg_and_prevents_rotation(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp), \
                patch.object(b,'TRAFFIC',Path(tmp)/'gone'), patch.object(b,'pg'), \
                patch.object(b,'history',return_value=None), patch.object(b,'latest',return_value={}), \
                patch.object(b,'RESERVE',0), patch.object(b,'validate_dump',return_value=[]), \
                patch.object(b,'prune') as prune:
            cfg=dict(traffic=True,keep=30,id='x')
            with self.assertRaisesRegex(RuntimeError,'rotation skipped'):
                b.snapshot(cfg,dict(bytes=1,version='test'))
            prune.assert_not_called()
            [(folder,info)]=list(b.completed(cfg))
            self.assertTrue((folder/b.DUMP).is_file())
            self.assertFalse((folder/b.LEDGER).exists())
            self.assertIn('Traffic history',str(info['warnings']))


if __name__=='__main__':
    unittest.main()
