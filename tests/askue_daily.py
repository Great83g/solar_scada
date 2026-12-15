"""PYTHONPATH=. python -B tests/askue_daily.py — isolated SQLite and synthetic reports."""
from contextlib import contextmanager, ExitStack
from datetime import date
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import django
from django.conf import settings

settings.configure(
    SECRET_KEY='test', USE_TZ=True, INSTALLED_APPS=['jezsolar_askue'],
    DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
)
django.setup()
from django.core.management import call_command
from jezsolar_askue import ingest, reader
from jezsolar_askue.models import FolderCheck, MeterHour, Receipt


def workbook(power=1):
    """Only the XML parts read by the production Observer parser."""
    cells = {'A2': 'СЭС Жезказган Солар', 'A6': '(UTC+1)', 'A7': '(UTC+5)',
             'A8': 'Отпайка 10 кВ', 'A20': 'ТСН 0,4 кВ', 'C4': '10.12.2026'}
    for i, col in enumerate(reader.COLS):
        for row, offset in [(6, 1), (7, 5)]:
            cells[f'{col}{row}'] = f'{(i + offset) / 24:.12f}'
        for row, label in reader.CHANNELS.items():
            cells[f'B{row}'] = label
            cells[f'C{row+2}'] = 'кВт·ч' if row in (8, 14, 20) else 'квар·ч'
            step = power if row == 8 else 0
            for j, value in enumerate([i * step, (i + 1) * step, step]):
                cells[f'{col}{row+j}'] = f'{value:03d}'
    xml = ''.join(f'<c r="{ref}" t="inlineStr"><is><t>{v}</t></is></c>' for ref, v in cells.items())
    out = io.BytesIO()
    with ZipFile(out, 'w') as book:
        book.writestr('xl/workbook.xml', '<workbook xmlns:r="http://schemas.openxmlformats.org/'
                      'officeDocument/2006/relationships"><sheets><sheet name="Лист1" r:id="r1"/></sheets></workbook>')
        book.writestr('xl/_rels/workbook.xml.rels', '<Relationships><Relationship Id="r1" '
                      'Target="worksheets/sheet1.xml"/></Relationships>')
        book.writestr('xl/worksheets/sheet1.xml', f'<worksheet><sheetData><row>{xml}</row></sheetData></worksheet>')
    return out.getvalue()


@contextmanager
def forbid_excel_open():
    def guarded(opener):
        def checked(path, *args, **kwargs):
            if not isinstance(path, int) and os.fsdecode(path).lower().endswith('.xlsx'):
                raise AssertionError(f'Unexpected XLSX access: {path}')
            return opener(path, *args, **kwargs)
        return checked

    with ExitStack() as stack:
        for key, opener in [('os.open', os.open), ('io.open', io.open), ('builtins.open', open)]:
            stack.enter_context(patch(key, guarded(opener)))
        yield


class DailyImport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        call_command('migrate', verbosity=0)

    def setUp(self):
        MeterHour.objects.all().delete()
        Receipt.objects.all().delete()
        FolderCheck.objects.all().delete()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state, self.inbox = Path(tmp.name)/'state', Path(tmp.name)/'inbox'
        self.state.mkdir()
        self.inbox.mkdir()
        self.report = self.inbox / 'daily.xlsx'
        self.body = workbook()
        self.report.write_bytes(self.body)
        os.utime(self.report, (1000, 1000))

    def run_import(self, **options):
        output = io.StringIO()
        call_command('import_askue', folder=self.inbox, state=self.state, stdout=output, **options)
        return output.getvalue().split()

    def assert_no_read(self, **options):
        with forbid_excel_open():
            stats = self.run_import(**options)
        self.assertIn('read_files=0', stats)
        self.assertIn('read_bytes=0', stats)

    def test_preview_and_existing_archive(self):
        self.assert_no_read(preview=True)
        self.assertFalse(FolderCheck.objects.exists())
        self.assertFalse(Receipt.objects.exists())
        self.assertEqual(ingest.receive(self.report.name, self.body), 'active')
        self.assert_no_read(seed_existing=True)
        self.assert_no_read()
        self.assertEqual(Receipt.objects.get().day, date(2026, 12, 10))
        self.assertEqual(MeterHour.objects.count(), 24)

    def test_unchanged_then_same_size_correction(self):
        stats = self.run_import()
        self.assertIn('read_files=1', stats)
        self.assertIn(f'read_bytes={len(self.body)}', stats)
        self.assert_no_read()
        corrected = workbook(power=2)
        self.assertEqual(len(corrected), len(self.body))
        self.report.write_bytes(corrected)
        os.utime(self.report, (2000, 2000))
        self.assert_no_read(preview=True)
        self.assertIn('conflict=1', self.run_import())
        self.assert_no_read()
        original = Receipt.objects.get(status='active')
        revised = Receipt.objects.get(status='conflict')
        self.assertEqual(original.hours.filter(exported=1).count(), 24)
        self.assertEqual(revised.hours.filter(exported=2).count(), 24)
        with forbid_excel_open():
            self.run_import(approve=revised.pk)
        self.assertEqual(Receipt.objects.get(status='active').pk, revised.pk)
        self.assertEqual(MeterHour.objects.count(), 48)


if __name__ == '__main__':
    unittest.main()
