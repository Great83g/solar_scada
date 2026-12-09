"""Build a private, read-only SCADA history release from the verified station 2 export."""
import argparse
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import textwrap
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASELINE = "9c31cd3962fe549f7c77d4bbbb2787e33be17050"
MANIFEST = "6b001fa1822c3a5615fa39d5e7d6254dec1935845414181bfb23a41bf95f459b"
FIRST = datetime(2026, 11, 1, tzinfo=timezone(timedelta(hours=5)))


def require(test, message):
    if not test:
        raise ValueError(message)


def read_data(path):
    with ZipFile(path) as z:
        manifest = z.read("MANIFEST.json")
        require(sha256(manifest).hexdigest() == MANIFEST, "Unknown reconciliation batch")
        for name, info in json.loads(manifest).items():
            data = z.read(name)
            require(len(data) == info["bytes"] and sha256(data).hexdigest() == info["sha256"], name)
        meta = json.loads(z.read("meta.json"))
        require((meta["station_id"], meta["scope"]) == (2, "main"), "Wrong station")
        def table(name):
            return list(csv.DictReader(StringIO(z.read(name).decode("utf-8-sig"))))
        daily, hourly = table("daily.csv"), table("hourly.csv")
    require((len(daily), len(hourly)) == (39, 936), "Incomplete window")
    days = {}
    for n, d in enumerate(daily):
        key = (FIRST + timedelta(days=n)).date().isoformat()
        require(key == d["day"], key)
        group = hourly[n*24:n*24+24]
        for hour, row in enumerate(group):
            stamp = FIRST + timedelta(days=n, hours=hour)
            require(stamp.isoformat() == row["interval_start_local"] and
                    stamp == datetime.fromisoformat(row["interval_start_utc"]), key)
        shift = int(d["shift_hours"])
        require(shift in (-1, 0), key)
        a, b = [[r[name] or None for r in group] for name in ("original_intech_kw", "aligned_intech_kw")]
        for h in range(24):
            require(b[h] == (a[h-shift] if h-shift < 24 else None), key)
        for values in (a, b):
            numbers = [Decimal(v) for v in values if v is not None]
            require(len(numbers) == int(d["source_hours"]) and all(0 <= v <= 1200 for v in numbers), key)
            require(abs(sum(numbers) - Decimal(d["source_energy_kwh"])) < Decimal("0.000001"), key)
        # No meter readings, bid estimates or weather are imported into the web release.
        days[key] = dict(report=int(d["report_id"]), sha256=d["report_sha256"], shift=shift,
                         original=a, aligned=b)
    counts = [sum(v is not None for rec in days.values() if rec["shift"] == s for v in rec["aligned"])
              for s in (-1, 0)]
    require(counts == [242, 153] and sum(rec["shift"] for rec in days.values()) == -24, "Bad totals")
    return dict(schema=1, station=2, scope="main", timezone="Asia/Almaty",
                generated=meta["generated_at_utc"], days=days)


ENTRY = """import os, runpy, sys, tempfile, zipfile
from pathlib import Path
os.umask(0o022)
with tempfile.TemporaryDirectory(prefix='jezsolar-history-') as tmp:
    with zipfile.ZipFile(sys.argv[0]) as package:
        package.extractall(tmp)
    sys.path.insert(0, tmp)
    runpy.run_path(str(Path(tmp) / 'install.py'), run_name='__main__')
"""


def build(input_file, output):
    payload = BytesIO()
    data = json.dumps(read_data(input_file), separators=(",", ":")).encode()
    with ZipFile(payload, "w", ZIP_DEFLATED) as app:
        app.writestr("__main__.py", ENTRY)
        app.write(HERE / "install.py", "install.py")
        app.write(HERE.parent / "camera-settings/install.py", "station_release.py")
        app.write(ROOT / "dashboard/intech_history.py", "intech_history.py")
        app.writestr("intech_delivery.json", data)
        app.writestr("history.sha256", sha256(data).hexdigest())
        def baseline(name):
            return subprocess.check_output(["git", "show", BASELINE + ":" + name], cwd=ROOT).decode()

        # Earlier installations use the same release selection inline, with or without a
        # daylight filter. Keep their independent hourly_sheet and local coordinates.
        marker = '    choice = request.GET.get("series", "auto")'
        name = "dashboard/forecast.py"
        reader = baseline("dashboard/forecast_plan.py")
        inline = reader[reader.index("    available ="):reader.index("    return slots,")]
        function = "slots, label, source, excluded = day_plan(start, end, today, choice, release)\n"
        variants = []
        for embedded in (False, True):
            old, new = (text[text.index(marker):] for text in (baseline(name), (ROOT / name).read_text()))
            if embedded:
                old = old.replace("    " + function, inline)
                new = new.replace("        " + function, textwrap.indent(inline, "    "))
            variants.append([old, new])
        name = "dashboard/templates/dashboard/forecast.html"
        def controls(text):
            return text[text.index('<select name="series"'):text.index('<div class="kpi-grid facts">')]
        changes = dict(views=variants, controls=[controls(baseline(name)), controls((ROOT / name).read_text())])
        app.writestr("updates.json", json.dumps(changes, ensure_ascii=False))
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarHistory.pyz", payload.getvalue())
        bundle.writestr("01_REFRESH.cmd", (HERE / "01_REFRESH.cmd").read_text().replace("\n", "\r\n").encode("ascii"))
        script = (HERE / "refresh.ps1").read_text().replace("PACKAGE_DIGEST", sha256(payload.getvalue()).hexdigest())
        bundle.writestr("refresh.ps1", script.replace("\n", "\r\n").encode("ascii"))
        bundle.writestr("Инструкция.txt", (HERE / "readme.txt").read_bytes().decode().replace("\n","\r\n").encode("utf-8-sig"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.input, args.output)
