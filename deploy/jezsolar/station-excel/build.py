"""Package the dashboard export and its offline Python writer for the station."""
import argparse
import ast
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


def build(output):
    writer = distribution("XlsxWriter")
    if writer.version != "3.2.9":
        raise RuntimeError("Build with XlsxWriter 3.2.9 from requirements.txt.")
    source = (ROOT / "dashboard/live.py").read_text()
    export = next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)
                  and node.name == "export_history")
    payload = BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as app:
        app.writestr("__main__.py", ENTRY)
        app.writestr("export.txt", ast.get_source_segment(source, export) + "\n")
        app.write(HERE / "install.py", "install.py")
        app.write(HERE.parent / "camera-settings/install.py", "station_release.py")
        app.write(ROOT / "dashboard/station_excel.py", "station_excel.py")
        for file in writer.files:
            if file.parts[0] == "xlsxwriter" and file.suffix == ".py":
                app.write(writer.locate_file(file), file.as_posix())
        app.writestr("xlsxwriter/LICENSE.txt", writer.read_text("LICENSE.txt"))
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("JezSolarStationExcel.pyz", payload.getvalue())
        cmd = HERE.parent / "camera-settings/01_CAMERA_SETTINGS.cmd"
        script = (HERE.parent / "mobile/install.ps1").read_text().replace("JezSolarMobile", "JezSolarStationExcel")
        for name, content in (("01_INSTALL_EXCEL.cmd", cmd.read_text()), ("install.ps1", script)):
            bundle.writestr(name, content.replace("\n", "\r\n").encode("ascii"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
