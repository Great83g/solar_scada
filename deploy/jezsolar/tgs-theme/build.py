"""Build the incremental Windows installer for the station's operator pages."""
import argparse
import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
TEMPLATES = Path("dashboard/templates/dashboard")
ENTRY = """import runpy, sys, tempfile, zipfile
from pathlib import Path
with tempfile.TemporaryDirectory(prefix="jezsolar-theme-") as tmp:
    with zipfile.ZipFile(sys.argv[0]) as app:
        app.extractall(tmp)
    sys.path.insert(0, tmp)
    sys.argv[1:] = [{action}]
    runpy.run_path(str(Path(tmp) / "install.py"), run_name="__main__")
"""


def build(output, equipment_only=False):
    payload = io.BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as app:
        app.writestr("__main__.py", ENTRY.format(action=repr("equipment" if equipment_only else "theme")))
        app.write(HERE / "install.py", "install.py")
        app.write(HERE.parent / "camera-settings/install.py", "station_release.py")
        app.write(HERE / "theme.py", "theme.py")
        app.write(HERE / "equipment.py", "equipment.py")
        assets = ("equipment_connection.html",) if equipment_only else ("tgs_logo.html", "tgs_brand_style.html")
        for name in assets:
            app.write(REPO / TEMPLATES / name, name)
    launcher = HERE.parent / "camera-settings/01_CAMERA_SETTINGS.cmd"
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarTheme.pyz", payload.getvalue())
        command = "01_EQUIPMENT_ONLINE.cmd" if equipment_only else "01_TGS_THEME.cmd"
        for source, name in [(launcher, command), (HERE / "install.ps1", "install.ps1")]:
            bundle.writestr(name, source.read_text().replace("\n", "\r\n").encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--equipment-only", action="store_true")
    args = parser.parse_args()
    build(args.output, args.equipment_only)
