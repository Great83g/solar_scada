"""Run from repository root with python -m unittest discover -s tests -p jezsolar_db_backup.py."""
from contextlib import chdir
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.jezsolar.backup import backup as b


class DiskTests(unittest.TestCase):
    def test_exclude_os_and_pg_and_duplicate_uuids(self):
        with tempfile.TemporaryDirectory() as tmp:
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


if __name__=='__main__':
    unittest.main()
