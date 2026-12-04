"""Strict hourly values from the two station 2 reports. Discard upstream actuals."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Almaty")
SCALE = Decimal("0.000001")
# A plan is bounded by the registered AC capacity of JezSolar.
CAPACITY_KW = Decimal("1200")


def quantity(value, scale=1):
    try:
        n = Decimal(str(value)) * scale
        if not n.is_finite() or not 0 <= n <= CAPACITY_KW + Decimal("0.01"):
            raise ValueError(f"Значение за час вне диапазона JezSolar: {n}")
        return n.quantize(SCALE)
    except InvalidOperation as exc:
        raise ValueError("Некорректное числовое значение плана") from exc


def read_report(stream, source, excluded_days=None):
    from openpyxl import load_workbook

    book = load_workbook(stream, read_only=True, data_only=True)
    try:
        sheet, column = {"final": ("forecast", "pred_final_mw"), "plan": ("plan_fact", "plan_kw")}[source]
        rows = iter(book[sheet].values)
        headers = next(rows)
        ix, vx = headers.index("timestamp"), headers.index(column)
        ex = headers.index("plan_kwh") if source == "plan" and "plan_kwh" in headers else None
        result = {}
        for row in rows:
            stamp, value = row[ix], row[vx]
            if value is None:
                if ex is not None and row[ex] is not None:
                    raise ValueError(f"{stamp}: есть энергия без почасовой мощности")
                continue
            if not isinstance(stamp, datetime) or stamp.minute or stamp.second or stamp.microsecond:
                raise ValueError(f"Ожидалось начало часа, получено {stamp!r}")
            stamp = stamp.replace(tzinfo=TZ) if stamp.tzinfo is None else stamp.astimezone(TZ)
            try:
                kw = quantity(value, 1000 if source == "final" else 1)
                kwh = quantity(row[ex]) if ex is not None and row[ex] is not None else kw
            except ValueError as exc:
                if source == "plan" and excluded_days is not None:
                    excluded_days.add(stamp.date())
                    continue
                raise ValueError(f"{stamp}: {exc}") from exc
            if abs(kw - kwh) > Decimal("0.02"):
                raise ValueError(f"{stamp}: единицы мощности и энергии за час не согласуются")
            if stamp in result:
                raise ValueError(f"Повтор метки часа: {stamp}")
            result[stamp] = (kw, kwh)
        if excluded_days:
            return {h: pair for h, pair in result.items() if h.date() not in excluded_days}
        return result
    finally:
        book.close()
