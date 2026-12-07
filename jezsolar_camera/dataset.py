import csv
import io
import json
import tempfile
from datetime import date
from zipfile import ZipFile

from django.http import FileResponse, HttpResponseBadRequest, HttpResponseNotFound

from .storage import ROOT, frame_dir


def download_day(request):
    try:
        day = date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        return HttpResponseBadRequest("Выберите дату съёмки.")
    morning = frame_dir(ROOT, f"{day}-morning")
    folder = ROOT / "scheduled" / day.strftime("%Y/%m/%d")
    folders = [morning, *sorted(folder.glob("[0-2][0-9][0-5][0-9]"))]
    photos = [p for p in folders if (p / "meta.json").is_file() and (p / "original.jpg").is_file()]
    if not photos:
        return HttpResponseNotFound("За эту дату в архиве нет снимков по расписанию.")
    manifest = io.StringIO(newline="")
    rows = csv.writer(manifest)
    rows.writerow(["station", "image", "scheduled_at", "captured_at", "captured_utc", "sha256"])
    output = tempfile.TemporaryFile()
    try:
        with ZipFile(output, "w") as archive:
            for directory in photos:
                record = json.loads((directory / "meta.json").read_bytes())
                filename = f"{record['id']}.jpg"
                archive.write(directory / "original.jpg", filename)
                rows.writerow([record["station"], filename, record["scheduled_at"], record["captured_at"],
                               record["captured_utc"], record["sha256"]])
            archive.writestr("frames.csv", manifest.getvalue().encode("utf-8-sig"))
        output.seek(0)
        return FileResponse(output, as_attachment=True, filename=f"JezSolar-camera-{day}.zip")
    except BaseException:
        output.close()
        raise
