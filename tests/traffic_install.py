"""Exercise the installer in a temporary filesystem with no real units or traffic."""
from contextlib import ExitStack
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

BASE = Path(__file__).resolve().parents[1]
HERE = BASE / 'deploy/jezsolar/traffic'


def load(name, source):
    spec = importlib.util.spec_from_file_location(name, source)
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(HERE))
web = load('station_release', HERE.parent / 'camera-settings/install.py')
portal = load('public_release', HERE.parent / 'mobile/install.py')
inst = load('traffic_installer', HERE / 'install.py')
builder = load('traffic_build', HERE / 'build.py')
import tick


class Deployment(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        tmp = Path(stack.enter_context(TemporaryDirectory()))
        self.root, self.home = tmp/'code', tmp/'private'
        archive = tmp / 'meter.pyz'
        builder.build(archive)
        with ZipFile(archive) as z:
            self.assertIsNone(z.testzip())
            self.files = {name:z.read(name) for name in z.namelist()}
        stack.enter_context(patch.multiple(inst, ROOT=self.root, HOME=self.home, STATE=self.home/'deployment.json',
                                          verify=lambda *a,**k:None, system=self.system, unit_absent=lambda name:False))
        stack.enter_context(patch.multiple(web, BASE=tmp/'web', CURRENT=tmp/'web/current', UNITS=tmp/'units'))
        stack.enter_context(patch.multiple(portal, ROOT=tmp/'portal', CURRENT=tmp/'portal/current', endpoint=lambda:None))
        web.UNITS.mkdir()
        self.old = (web.BASE/'before', portal.ROOT/'before')
        for folder in self.old:
            folder.mkdir(parents=True)
        for p, text in [(inst.URLS, 'urlpatterns = []\n# AI routes'), (inst.NAV, '<nav>dashboard:askue AI</nav>')]:
            (self.old[0] / p).parent.mkdir(parents=True, exist_ok=True)
            (self.old[0] / p).write_text(text)
        (self.old[1]/inst.GATE).parent.mkdir()
        (self.old[1]/inst.GATE).write_text('NAMES = {"askue", "ai"}')
        web.switch(self.old[0])
        portal.switch(self.old[1])
        self.new = (web.BASE/'after', portal.ROOT/'after')
        for a,b in zip(self.old,self.new):
            shutil.copytree(a,b)
        inst.configure(*self.new, self.files)
        self.initial = inst.code_hashes(*self.old)
        self.samples = 0
        self.active = False
        self.restart = stack.enter_context(patch.object(inst, 'restart'))
        self.delete = stack.enter_context(patch.object(inst.meter, 'remove'))
        stack.enter_context(patch.object(os, 'chown'))
        stack.enter_context(patch.object(subprocess, 'run'))
        stack.enter_context(patch.object(time, 'sleep'))

    def system(self, action, *args):
        if action == 'show':
            return str(web.UNITS/args[0]) if 'FragmentPath' in args else ('active' if 'ActiveState' in args else '')
        if action == 'start':
            t = int(time.time()) - 4 + 2*self.samples
            with patch.object(tick.meter, '_route'), patch.object(tick.meter, 'sample',
                    return_value=('test', self.samples*600, self.samples*300)):
                tick.collect('wan0', self.home, now=lambda:t)
            self.samples += 1
        if action in ('enable','disable'):
            self.active = action == 'enable'
        return 'active' if self.active else 'inactive'

    def deploy(self):
        inst.deploy('wan0', self.files, os.getgid(), None, self.old, self.new, self.initial)

    def check_old(self):
        self.assertFalse(self.active)
        self.assertFalse(self.root.exists())
        self.assertFalse(any(web.UNITS.iterdir()))
        self.assertTrue((self.home/'ledger.sqlite3').exists())
        self.assertEqual(self.old, inst.old_releases())
        self.assertEqual(self.initial, inst.code_hashes(*self.old))
        self.delete.assert_called_once_with('wan0')

    def test_deploy_rollback(self):
        self.deploy()
        self.assertTrue(self.active)
        self.assertEqual(self.new, inst.old_releases())
        self.assertIn('AI', (self.new[0]/inst.NAV).read_text())
        self.assertIn('"ai"', (self.new[1]/inst.GATE).read_text())
        self.assertIn('wan0', (web.UNITS/inst.SERVICE).read_text())
        self.assertEqual(self.samples, 2)
        # The fake filesystem belongs to the test account. Override the ownership
        # check on its manifest only, keeping all content/identity checks intact.
        check = inst.require
        def verify(ok, message):
            if message != 'Проверьте манифест.':
                check(ok, message)
        with patch.object(inst, 'require', side_effect=verify):
            edit = self.new[0]/'later.py'
            edit.write_text('later')
            with self.assertRaisesRegex(RuntimeError, 'Содержимое'):
                inst.rollback()
            edit.unlink()
            inst.rollback()
        self.check_old()

    def test_unhealthy_new_web(self):
        self.restart.side_effect = [RuntimeError('health failed'),None]
        with self.assertRaisesRegex(RuntimeError, 'health failed'):
            self.deploy()
        self.assertEqual(self.restart.call_count,2)
        self.check_old()

    def test_unknown_navigation(self):
        self.assertRaises(RuntimeError, inst.configure, *self.new, self.files)
        self.assertEqual(self.old, inst.old_releases())


if __name__ == '__main__':
    unittest.main()
