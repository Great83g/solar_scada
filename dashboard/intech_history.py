"""Read a verified, release-local InTech delivery history. Never shift a time at request time."""
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path

FILE = Path(__file__).with_name("intech_delivery.json")


@lru_cache(maxsize=1)
def history():
    if not FILE.exists():
        return {}
    document = json.loads(FILE.read_bytes())
    if (document["schema"], document["station"], document["scope"], document["timezone"]) != (
            1, 2, "main", "Asia/Almaty"):
        raise ValueError("Неверная станция или часовой пояс InTech")
    return document["days"]


def profile(day, choice, explicit_issue):
    if explicit_issue or choice not in ("auto", "original"):
        return None
    record = history().get(day.isoformat())
    if record is None:
        return None
    original = choice == "original"
    label = "Исходный прогноз InTech" if original else "Общий прогноз InTech"
    detail = "Исходное время выпуска" if original else (
        "На 1 час раньше исходного выпуска" if record["shift"] == -1 else "Время выпуска сохранено")
    values = record["original" if original else "aligned"]
    return [Decimal(v) if v is not None else None for v in values], label, detail, record


def chart_window(bounds, slots):
    """Keep boundary hours visible, including the corrected early morning point."""
    hours = [h for h, v in enumerate(slots) if v is not None]
    if not hours:
        return bounds
    return min(bounds[0], min(hours)), max(bounds[1], max(hours) + 1)
