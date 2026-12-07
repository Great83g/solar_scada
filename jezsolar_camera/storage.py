import json
import re
from datetime import date, timezone, timedelta
from pathlib import Path

ROOT = Path("/var/lib/jezsolar-camera")
STATION = timezone(timedelta(hours=5))
MANUAL_KEY = re.compile(r"\d{4}-\d{2}-\d{2}-manual-[a-f0-9]{32}")


def frame_dir(root, key):
    if MANUAL_KEY.fullmatch(key):
        day = date.fromisoformat(key[:10])
        return root / "manual" / day.strftime("%Y/%m/%d") / key[18:]
    slot = re.fullmatch(r"(\d{4}-\d{2}-\d{2})-slot-([01]\d|2[0-3])([0-5]\d)", key)
    if slot:
        day = date.fromisoformat(slot[1])
        return root / "scheduled" / day.strftime("%Y/%m/%d") / (slot[2] + slot[3])
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})-(morning|test-\d{12})", key)
    if not match:
        raise ValueError("Некорректный идентификатор снимка")
    day = date.fromisoformat(match[1])
    if match[2] == "morning":
        return root / "archive" / day.strftime("%Y/%m/%d")
    return root / "checks" / key


def latest(root, *, manual=False):
    try:
        return json.loads((root / ("latest-manual.json" if manual else "latest.json")).read_bytes())
    except FileNotFoundError:
        return None
