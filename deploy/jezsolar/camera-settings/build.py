"""Build the incremental Windows installer from this feature's source and its Git baseline."""
import argparse
import difflib
import io
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BASE = "91268558b984b26e5951123fc1fc8d764a8443f5"
PATCHED = ["jezsolar_camera/" + name for name in ("views.py", "capture.py", "storage.py")]
PATCHED.append("dashboard/templates/dashboard/camera_card.html")
NEW = ["admin.py", "apps.py", "models.py", "schedule.py", "dataset.py", "migrations/__init__.py",
       "migrations/0001_initial.py", "templates/admin/jezsolar_camera/change_form.html"]
ENTRY = """import runpy, sys, tempfile, zipfile
from pathlib import Path
with tempfile.TemporaryDirectory(prefix="jezsolar-camera-settings-") as directory:
    with zipfile.ZipFile(sys.argv[0]) as archive:
        archive.extractall(directory)
    runpy.run_path(str(Path(directory) / "install.py"), run_name="__main__")
"""


def build(output):
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as app:
        app.writestr("__main__.py", ENTRY)
        for name in ("install.py", "service.conf", "timer.conf"):
            app.write(HERE / name, name)
        for relative in PATCHED:
            old = subprocess.check_output(["git", "show", BASE + ":" + relative], cwd=REPO).decode()
            new = (REPO / relative).read_text()
            delta = difflib.unified_diff(old.splitlines(True), new.splitlines(True), relative, relative)
            app.writestr("patches/" + Path(relative).name + ".diff", "".join(delta))
        for name in NEW:
            app.write(REPO / "jezsolar_camera" / name, "new/jezsolar_camera/" + name)
        settings = (REPO / "deploy/jezsolar/site_settings.py").read_text()
        marker = 'if "jezsolar_camera" not in INSTALLED_APPS:'
        app.writestr("settings.inc", settings[settings.index(marker):])
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarCameraSettings.pyz", buf.getvalue())
        for name in ("01_CAMERA_SETTINGS.cmd", "install.ps1"):
            bundle.writestr(name, (HERE / name).read_text().replace("\n", "\r\n").encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
