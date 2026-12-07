"""Build the mobile-only update for the published station web service."""
import argparse
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
WEB = HERE.parent / "public-web" / "webapp"
ENTRY = """import runpy, sys, tempfile
from pathlib import Path
from zipfile import ZipFile
with tempfile.TemporaryDirectory(prefix="jezsolar-mobile-") as tmp:
    with ZipFile(sys.argv[0]) as app:
        app.extractall(tmp)
    runpy.run_path(str(Path(tmp)/"install.py"), run_name="__main__")
"""


def build(output):
    payload = BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as app:
        app.writestr("__main__.py", ENTRY)
        app.write(HERE / "install.py", "install.py")
        files = [WEB / name for name in ("views.py", "urls.py", "mobile.py")]
        files.extend(sorted((WEB / "icons").glob("*.png")))
        files.extend(sorted((WEB / "mobile_assets").iterdir()))
        for path in files:
            app.write(path, "files/" + path.relative_to(WEB).as_posix())
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarMobile.pyz", payload.getvalue())
        for source, name in [(HERE.parent / "camera-settings/01_CAMERA_SETTINGS.cmd", "01_INSTALL_MOBILE.cmd"),
                             (HERE / "install.ps1", "install.ps1")]:
            bundle.writestr(name, source.read_text().replace("\n", "\r\n").encode("ascii"))
        bundle.write(HERE / "README.md", "README.md")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
