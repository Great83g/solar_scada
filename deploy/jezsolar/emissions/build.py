"""Build the incremental JezSolar emissions installer for Windows."""
import argparse
import io
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ENTRY = """import os, sys, tempfile, zipfile
os.umask(0o022)
with tempfile.TemporaryDirectory(prefix='jezsolar-co2-') as tmp:
    with zipfile.ZipFile(sys.argv[0]) as package:
        package.extractall(tmp)
    sys.path.insert(0, tmp)
    from install import install
    install()
"""


def build(output):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as package:
        package.writestr("__main__.py", ENTRY)
        package.write(HERE.parent / "camera-settings/install.py", "station_release.py")
        for name in ("hooks.py", "install.py", "jezsolar-emissions.timer", "jezsolar-emissions.service"):
            package.write(HERE / name, name)
        package.writestr("settings.inc", 'from importlib.util import find_spec\n\n'
                         'if find_spec("jezsolar_emissions") and "jezsolar_emissions" not in INSTALLED_APPS:\n'
                         '    INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_emissions"]\n')
        additions = [*(ROOT / "jezsolar_emissions").rglob("*.py"),
                     *(ROOT / "dashboard/templates/dashboard").glob("emissions_*.html")]
        for path in sorted(additions):
            package.write(path, "new/" + path.relative_to(ROOT).as_posix())
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarCO2.pyz", buffer.getvalue())
        launcher = HERE.parent / "camera-settings/01_CAMERA_SETTINGS.cmd"
        bundle.writestr("01_CO2_HISTORY.cmd", launcher.read_text().replace("\n", "\r\n").encode("ascii"))
        script = (HERE / "install.ps1").read_text().replace("\n", "\r\n")
        bundle.writestr("install.ps1", script.encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
