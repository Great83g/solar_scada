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
FIRST_SETTINGS = "f4ecd93a776eb7e8c675e7ed6ed25fc2bd59530b"
WINDOW_FILES = ["jezsolar_camera/" + name for name in (
    "admin.py", "models.py", "schedule.py", "capture.py", "templates/admin/jezsolar_camera/change_form.html")]
MIGRATION = "migrations/0002_hourly_window.py"
PATCHED = ["jezsolar_camera/" + name for name in ("views.py", "capture.py", "storage.py")]
PATCHED.append("dashboard/templates/dashboard/camera_card.html")
NEW = ["admin.py", "apps.py", "models.py", "schedule.py", "dataset.py", "migrations/__init__.py",
       "migrations/0001_initial.py", MIGRATION, "templates/admin/jezsolar_camera/change_form.html"]
ENTRY = """import runpy, sys, tempfile, zipfile
from pathlib import Path
with tempfile.TemporaryDirectory(prefix="jezsolar-camera-settings-") as directory:
    with zipfile.ZipFile(sys.argv[0]) as archive:
        archive.extractall(directory)
    runpy.run_path(str(Path(directory) / "install.py"), run_name="__main__")
"""


def write_patches(app, baseline, paths, prefix):
    for relative in paths:
        old = subprocess.check_output(["git", "show", baseline + ":" + relative], cwd=REPO).decode()
        new = (REPO / relative).read_text()
        delta = difflib.unified_diff(old.splitlines(True), new.splitlines(True), relative, relative)
        app.writestr(prefix + "patches/" + Path(relative).name + ".diff", "".join(delta))


def build(output):
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as app:
        app.writestr("__main__.py", ENTRY)
        for name in ("install.py", "service.conf", "timer.conf"):
            app.write(HERE / name, name)
        write_patches(app, BASE, PATCHED, "")
        write_patches(app, FIRST_SETTINGS, WINDOW_FILES, "window/")
        app.write(REPO / "jezsolar_camera" / MIGRATION, "window/new/jezsolar_camera/" + MIGRATION)
        for name in NEW:
            app.write(REPO / "jezsolar_camera" / name, "new/jezsolar_camera/" + name)
        settings = 'if "jezsolar_camera" not in INSTALLED_APPS:\n    INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_camera"]\n'
        app.writestr("settings.inc", settings)
        app.writestr("window/settings.inc", settings)
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarCameraSettings.pyz", buf.getvalue())
        for name in ("01_CAMERA_SETTINGS.cmd", "install.ps1"):
            bundle.writestr(name, (HERE / name).read_text().replace("\n", "\r\n").encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
