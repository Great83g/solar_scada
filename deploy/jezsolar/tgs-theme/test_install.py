"""The deployable package must preserve station edits on the same lines as a paint change."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

from build import build


class ThemePackageTest(unittest.TestCase):
    def test_custom_station(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle, payload, stage = root / "theme.zip", root / "payload", root / "stage"
            build(bundle)
            with ZipFile(bundle) as outer, ZipFile(io.BytesIO(outer.read("JezSolarTheme.pyz"))) as inner:
                self.assertFalse(any("forecast" in name for name in inner.namelist()))
                inner.extractall(payload)
            sys.path.insert(0, str(payload))
            self.addCleanup(sys.path.remove, str(payload))
            from install import TEMPLATES, apply_templates

            templates = stage / TEMPLATES
            templates.mkdir(parents=True)
            backend = stage / "dashboard/forecast.py"
            backend.write_bytes(b"# field version\n")
            nav = ('<a class="brand" href="/"><span class="brand-mark">S</span>'
                   '<span>SOLAR<span class="brand-sub">SCADA</span></span></a>'
                   '<div class="workspace"><strong>Academ-ai</strong><small>Солнечная энергетика</small></div>'
                   '<nav><a href="/custom/">Station link</a></nav>')
            (templates / "navigation.html").write_text(nav)
            (templates / "navigation_style.html").write_text('<style>:root { --bg:#f6f7f4; --custom:7px }</style>')
            chart = templates / "forecast_chart.html"
            field = ("<script>\r\nconst green = '#17745a', unit = 'kW';\r\n"
                     "ctx.strokeStyle='#e4eae5'; ctx.lineTo(x(endHour*6 + fieldOffset), yy);\r\n"
                     "wash.addColorStop(0, 'rgba(29, 138, 99, .31)'); drawLocalSeries(green);\r\n"
                     "document.querySelector('#e4eae5'); const eventId = '#17745a';\r\n</script>")
            chart.write_bytes(field.encode())
            self.assertTrue(apply_templates(stage, payload))
            expected = field.replace("green = '#17745a'", "green = '#3971af'").replace(
                "strokeStyle='#e4eae5'", "strokeStyle='#dce5ef'").replace("29, 138, 99", "57,113,175")
            self.assertEqual(chart.read_bytes(), expected.encode())
            self.assertEqual(backend.read_bytes(), b"# field version\n")
            self.assertIn('href="/custom/"', (templates / "navigation.html").read_text())
            self.assertNotIn("Academ-ai", (templates / "navigation.html").read_text())
            css = (templates / "navigation_style.html").read_text()
            self.assertIn("--custom:7px", css)
            self.assertIn("tgs_brand_style.html", css)
            self.assertFalse(apply_templates(stage, payload))


if __name__ == "__main__":
    unittest.main()
