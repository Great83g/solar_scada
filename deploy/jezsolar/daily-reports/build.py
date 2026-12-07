"""Build the Windows update, using the camera installer's tested release overlay."""
import argparse
import difflib
import io
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = "f4ecd93a776eb7e8c675e7ed6ed25fc2bd59530b"
ENTRY = """import os, sys, tempfile, zipfile
from pathlib import Path
os.umask(0o022)
with tempfile.TemporaryDirectory(prefix="jezsolar-report-") as tmp:
    with zipfile.ZipFile(sys.argv[0]) as z:
        z.extractall(tmp)
    sys.path.insert(0, tmp)
    if sys.argv[1:] == ["smtp"]:
        from setup_smtp import configure
        configure()
    elif sys.argv[1:] == ["install"]:
        from install import install
        install()
    else:
        sys.exit("Use install or smtp.")
"""


def build(output):
    payload = io.BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as app:
        app.writestr("__main__.py", ENTRY)
        app.write(HERE.parent / "camera-settings/install.py", "station_release.py")
        for name in ("install.py", "setup_smtp.py", "jezsolar-daily-report.service", "jezsolar-daily-report.timer"):
            app.write(HERE / name, name)
        app.write(ROOT / "jezsolar_reports/transport.py", "transport.py")
        app.writestr("settings.inc", 'if "jezsolar_reports" not in INSTALLED_APPS:\n    INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_reports"]\n')
        rel = "dashboard/forecast.py"
        old = subprocess.check_output(["git", "show", BASE + ":" + rel], cwd=ROOT).decode()
        new = (ROOT / rel).read_text()
        app.writestr("patches/forecast.diff", "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), rel, rel)))
        additions = [ROOT / "dashboard/forecast_plan.py", *(ROOT / "jezsolar_reports").rglob("*.py"),
                     *(ROOT / "jezsolar_reports/templates").rglob("*.html")]
        for entry in sorted(additions):
            app.write(entry, "new/" + str(entry.relative_to(ROOT)))
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarDailyReports.pyz", payload.getvalue())
        for name, action in (("01_INSTALL_REPORTS.cmd", "install"), ("02_SMTP.cmd", "smtp")):
            lines = ["@echo off", "setlocal", f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0reports.ps1" {action}',
                     'set "rc=%errorlevel%"', "pause", "exit /b %rc%", ""]
            bundle.writestr(name, "\r\n".join(lines).encode("ascii"))
        bundle.writestr("reports.ps1", (HERE / "reports.ps1").read_text().replace("\n", "\r\n").encode("ascii"))
        bundle.write(HERE / "README.md", "README.md")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
