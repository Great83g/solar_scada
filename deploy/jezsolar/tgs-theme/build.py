"""Build the incremental Windows installer for the station's operator pages."""
import argparse
import io
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BASE = "786d7a3170333694116d3846533533e250b7bc98"
TEMPLATES = Path("dashboard/templates/dashboard")
CHANGED = ("navigation", "navigation_style", "live", "meteo", "forecast",
           "forecast_chart", "forecast_home_style", "camera_card")
ENTRY = """import runpy, sys, tempfile, zipfile
from pathlib import Path
with tempfile.TemporaryDirectory(prefix="jezsolar-theme-") as tmp:
    with zipfile.ZipFile(sys.argv[0]) as app:
        app.extractall(tmp)
    sys.path.insert(0, tmp)
    runpy.run_path(str(Path(tmp) / "install.py"), run_name="__main__")
"""


def build(output):
    payload = io.BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as app:
        app.writestr("__main__.py", ENTRY)
        app.write(HERE / "install.py", "install.py")
        app.write(HERE.parent / "camera-settings/install.py", "station_release.py")
        for name in CHANGED:
            filename = name + ".html"
            path = TEMPLATES / filename
            baseline = subprocess.check_output(["git", "show", f"{BASE}:{path.as_posix()}"], cwd=REPO)
            app.writestr("before/" + filename, baseline)
            app.write(REPO / path, "after/" + filename)
        app.write(REPO / TEMPLATES / "tgs_logo.html", "after/tgs_logo.html")
    launcher = HERE.parent / "camera-settings/01_CAMERA_SETTINGS.cmd"
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarTheme.pyz", payload.getvalue())
        for source, name in [(launcher, "01_TGS_THEME.cmd"), (HERE / "install.ps1", "install.ps1")]:
            bundle.writestr(name, source.read_text().replace("\n", "\r\n").encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
