"""Build a Windows launcher and offline station update for phone invitations."""
import argparse
from importlib.metadata import distribution
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ENTRY = """import os,runpy,sys,tempfile,zipfile
from pathlib import Path
os.umask(0o022)
with tempfile.TemporaryDirectory(prefix='jezsolar-qr-') as tmp:
    with zipfile.ZipFile(sys.argv[0]) as payload:
        payload.extractall(tmp)
    sys.path.insert(0,tmp)
    runpy.run_path(str(Path(tmp)/'install.py'),run_name='__main__')
"""


def build(output):
    reportlab = distribution("reportlab")
    if reportlab.version != "4.4.9":
        raise RuntimeError("Соберите обновление с версией reportlab из requirements.txt.")
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as payload:
        payload.writestr("__main__.py", ENTRY)
        for name in ("install.py", "settings.inc", "urls.inc"):
            payload.write(HERE / name, name)
        payload.write(HERE.parent / "camera-settings/install.py", "station_release.py")
        for path in sorted((ROOT / "jezsolar_access").rglob("*")):
            if path.suffix in (".py", ".html"):
                payload.write(path, str(path.relative_to(ROOT)))
        payload.write(reportlab.locate_file("reportlab/graphics/barcode/qrencoder.py"), "jezsolar_access/_qrencoder.py")
        license_file = next(f for f in reportlab.files if f.name == "LICENSE" and ".dist-info" in str(f))
        payload.write(reportlab.locate_file(license_file), "jezsolar_access/REPORTLAB-LICENSE.txt")
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarPhoneQR.pyz", buffer.getvalue())
        ps = (HERE.parent / "mobile/install.ps1").read_text().replace("JezSolarMobile", "JezSolarPhoneQR")
        cmd = (HERE.parent / "camera-settings/01_CAMERA_SETTINGS.cmd").read_text()
        for name, content in (("01_INSTALL_PHONE_QR.cmd", cmd), ("install.ps1", ps)):
            bundle.writestr(name, content.replace("\n", "\r\n").encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
