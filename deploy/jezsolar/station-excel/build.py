"""Package the dashboard export and its offline Python writer for the station."""
import argparse
import ast
import json
from importlib.metadata import distribution
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ENTRY = """import os, runpy, sys, tempfile, zipfile
from pathlib import Path
os.umask(0o022)
with tempfile.TemporaryDirectory(prefix='jezsolar-excel-') as tmp:
    with zipfile.ZipFile(sys.argv[0]) as package:
        package.extractall(tmp)
    sys.path.insert(0, tmp)
    runpy.run_path(str(Path(tmp) / 'install.py'), run_name='__main__')
"""


def build(output, forecast=False):
    if forecast:
        module, function, writer_file = "forecast.py", "hourly_sheet", "forecast_excel.py"
        original = "a547789eb72086df86682d71a3d2b7e56eaa27fdd8d38f3f98a19c962647f868"
        package, launcher = "JezSolarForecastPlanFact", "01_INSTALL_PLAN_FACT.cmd"
    else:
        module, function, writer_file = "live.py", "export_history", "station_excel.py"
        original = "2f068ecba174998ff179077544e8352892a60305584261ed738c8c542c454efd"
        package, launcher = "JezSolarStationExcel", "01_INSTALL_EXCEL.cmd"
    writer = distribution("XlsxWriter")
    if writer.version != "3.2.9":
        raise RuntimeError("Build with XlsxWriter 3.2.9 from requirements.txt.")
    source = (ROOT / "dashboard" / module).read_text()
    export = next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)
                  and node.name == function)
    config = {"module": module, "function": function, "writer": writer_file, "original": original}
    if forecast:
        # Previously distributed chart-only release. Preserve unknown local edits.
        config["previous_function"] = "b3661b8eec4546503b428edfbf7a475613babbbd745e638a5a8d2cbaa09d79bc"
        config["previous_writer"] = "ce08642a0ce855e87e7d44a0afbd8f753622ce2a0ed1b00da8c5e24a83aff5b8"
    payload = BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as app:
        app.writestr("__main__.py", ENTRY)
        app.writestr("export.json", json.dumps(config))
        app.writestr("export.txt", ast.get_source_segment(source, export) + "\n")
        app.write(HERE / "install.py", "install.py")
        app.write(HERE.parent / "camera-settings/install.py", "station_release.py")
        app.write(ROOT / "dashboard" / writer_file, writer_file)
        for file in writer.files:
            if file.parts[0] == "xlsxwriter" and file.suffix == ".py":
                app.write(writer.locate_file(file), file.as_posix())
        app.writestr("xlsxwriter/LICENSE.txt", writer.read_text("LICENSE.txt"))
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr(package + ".pyz", payload.getvalue())
        cmd = HERE.parent / "camera-settings/01_CAMERA_SETTINGS.cmd"
        script = (HERE.parent / "mobile/install.ps1").read_text().replace("JezSolarMobile", package)
        for name, content in ((launcher, cmd.read_text()), ("install.ps1", script)):
            bundle.writestr(name, content.replace("\n", "\r\n").encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--forecast", action="store_true", help="Package the hourly forecast export")
    args = parser.parse_args()
    build(args.output, args.forecast)
