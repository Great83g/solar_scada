"""No live SSH, Django project, private files, or external database required."""
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from operator_plan import forecast_conditional as fc


class SnapshotChecks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.payload = {"rows": [["a", "2", "2"]], "exported_at": "t1", "start": "a", "end": "z"}
        self.body = json.dumps(self.payload).encode()
        mock = patch.object(fc.subprocess, "run")
        self.run = mock.start()
        self.addCleanup(mock.stop)
        self.command = ["ssh", "-i", "test", "--", "fixture", "plan"]

    def pull(self, mode="final", **kw):
        kw.setdefault("enabled", True)
        with fc.fetch_snapshot(self.command, self.root, mode, **kw) as data:
            return data

    def test_clock_only(self):
        key = fc.fingerprint("final", self.payload)
        self.assertEqual(key, fc.fingerprint("final", dict(self.payload, exported_at="t2")))
        for update in ({"start": "b"}, {"rows": []}, {"excluded_days": ["d"]}, {"end": "zz"}):
            self.assertNotEqual(key, fc.fingerprint("final", dict(self.payload, **update)))
        self.assertNotEqual(key, fc.fingerprint("plan-recent", self.payload))
        for mode in ("issued", "irradiance-archive"):
            self.assertNotEqual(fc.fingerprint(mode, self.payload),
                                fc.fingerprint(mode, dict(self.payload, exported_at="t2")))

    def test_server_syntax(self):
        for mode in fc.MODES:
            self.assertEqual(fc.parse_request("if-changed - " + mode), ("-", mode))
        for command in ["if-changed - refresh-issued", "if-changed - final X",
                        "if-changed - unknown", "if-changed xx final", "if-changed - refresh-irradiance-archive"]:
            with self.assertRaises(ValueError):
                fc.parse_request(command)

    def test_legacy_never_uses_cache(self):
        self.run.return_value.stdout = self.body
        self.assertEqual(self.pull(enabled=False), (self.body, False, len(self.body)))
        self.assertEqual(self.run.call_args.args[0][-1], "final")
        self.assertFalse(list(self.root.iterdir()))

    def test_legacy_delivery_checksum(self):
        self.run.side_effect = [SimpleNamespace(stdout=hashlib.sha256(self.body).hexdigest().encode()),
                                SimpleNamespace(stdout=self.body)]
        self.assertEqual(self.pull(enabled=False, linked=True)[0], self.body)
        self.assertEqual([c.args[0][-1] for c in self.run.call_args_list], ["refresh-final", "get final"])

    def test_all_modes_reuse_and_change(self):
        for mode in fc.MODES:
            self.run.return_value.stdout = self.body
            self.assertEqual(self.pull(mode), (self.body, False, len(self.body)))
            self.assertEqual(self.run.call_args.args[0][-1], "if-changed - " + mode)
            self.run.return_value.stdout = fc.UNCHANGED
            self.assertEqual(self.pull(mode), (self.body, True, len(fc.UNCHANGED)))
            self.assertEqual(self.run.call_args.args[0][-1],
                             "if-changed " + fc.fingerprint(mode, self.payload) + " " + mode)
            newest = json.dumps(dict(self.payload, rows=[["b", "3", "3"]])).encode()
            self.run.return_value.stdout = newest
            self.assertEqual(self.pull(mode)[0], newest)
            self.run.return_value.stdout = fc.UNCHANGED
            self.assertEqual(self.pull(mode)[0], newest)

    def test_existing_snapshot_skips_get(self):
        (self.root / "final.json").write_bytes(self.body)
        self.run.return_value.stdout = fc.UNCHANGED
        self.assertEqual(self.pull(linked=True, published=self.root), (self.body, True, len(fc.UNCHANGED)))
        self.assertEqual(self.run.call_count, 1)
        self.assertTrue(self.run.call_args.args[0][-1].endswith(" refresh-final"))

    def test_changed_snapshot_verifies_exact_digest(self):
        self.run.side_effect = [SimpleNamespace(stdout=b"e"*64), SimpleNamespace(stdout=self.body)]
        with self.assertRaises(ValueError):
            self.pull(linked=True)
        self.assertFalse(list(self.root.iterdir()))

    def test_rejected_or_failed_snapshots_never_cached(self):
        self.run.return_value.stdout = fc.UNCHANGED
        with self.assertRaises(ValueError):
            self.pull()
        self.run.return_value.stdout = self.body
        with self.assertRaises(RuntimeError):
            with fc.fetch_snapshot(self.command, self.root, "issued", enabled=True):
                raise RuntimeError("database rejected")
        self.assertFalse(list(self.root.iterdir()))
        self.run.side_effect = fc.subprocess.CalledProcessError(1, ["fixture"])
        with self.assertRaises(fc.subprocess.CalledProcessError):
            self.pull()
        self.assertEqual(self.run.call_count, 3)  # no automatic legacy retry

    def test_corrupt_cache_does_not_refetch_archive(self):
        (self.root / "snapshot-plan-full.json").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            self.pull("plan-full")
        self.run.assert_not_called()

    def test_forced_export_for_issued(self):
        # Run the source entry point with a fake station and no external services.
        source = Path(__file__).resolve().parents[1] / "deploy/jezsolar/forecast/export_source.py"
        django = Mock()
        django.contrib.auth.get_user_model.return_value._default_manager.get_by_natural_key.return_value.is_active = True
        modules = {"forecast_conditional": fc, "formats": Mock(), "exchange_files": Mock(),
                   "django": django, "django.contrib": django.contrib, "django.contrib.auth": django.contrib.auth,
                   "django.test": django.test, "django.urls": django.urls, "django.db": django.db,
                   "django.db.models": django.db.models, "solar": Mock(), "solar.models": Mock(),
                   "issued_report": Mock(snapshot=Mock(return_value=self.payload))}
        args = [str(source), "--project", str(self.root), "--settings", "test_settings",
                "--reader", "fixture", "--web-host", "fixture"]
        key = fc.fingerprint("issued", self.payload)
        for command in ["issued", "if-changed - issued", "if-changed " + key + " issued"]:
            stream = io.BytesIO()
            with patch.dict(sys.modules, modules), patch.dict(os.environ, SSH_ORIGINAL_COMMAND=command), \
                    patch.object(sys, "argv", args), patch.object(sys, "path", list(sys.path)), \
                    patch.object(sys, "stdout", SimpleNamespace(buffer=stream)), patch.object(os, "chdir"), \
                    self.assertRaises(SystemExit) as result:
                runpy.run_path(str(source), run_name="__main__")
            self.assertEqual(result.exception.code, 0)
            if key in command:
                self.assertEqual(stream.getvalue(), fc.UNCHANGED)
            else:
                self.assertEqual(json.loads(stream.getvalue()), self.payload)


if __name__ == "__main__":
    unittest.main()
