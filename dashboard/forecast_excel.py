"""Hourly forecast export. The first sheet is also the operator's RFC input table."""
from datetime import datetime, time, timezone
from io import BytesIO

from xlsxwriter import Workbook


def interval(hour):
    return f"{hour:02}:00–{hour + 1:02}:00"


def forecast_workbook(day, slots, source, local):
    if len(slots) != 24:
        raise ValueError("Почасовой прогноз должен содержать 24 интервала.")
    stream = BytesIO()
    with Workbook(stream, {"strings_to_urls": False, "strings_to_formulas": False}) as book:
        table = book.add_worksheet("Почасовой прогноз")
        summary = book.add_worksheet("График")
        summary.activate()
        header = book.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": "#355B8E",
                                  "valign": "vcenter"})
        energy = book.add_format({"num_format": "#,##0.000"})
        mw = book.add_format({"num_format": "0.000000"})
        table.freeze_panes(1, 0)
        table.set_column("A:B", 20)
        table.set_column("C:E", 21)
        table.set_column("F:G", 18)
        table.set_column("H:H", 30)
        table.set_row(0, 24)
        table.write_row(0, 0, ("Дата станции", "Интервал (UTC+5)", "План, МВт (сред.)",
                               "Энергия, кВт·ч", "Энергия, МВт·ч", "Дата UTC", "Интервал UTC", "Источник"), header)
        powers = []
        for h, kwh in enumerate(slots):
            utc = datetime.combine(day, time(h), local).astimezone(timezone.utc)
            power = float(kwh / 1000) if kwh is not None else None
            powers.append(power)
            row = h + 1
            table.write_row(row, 0, (day.isoformat(), interval(h)))
            table.write(row, 2, power, mw)
            table.write(row, 3, kwh, energy)
            table.write(row, 4, power, mw)
            table.write_row(row, 5, (utc.date().isoformat(), interval(utc.hour), source))
        known = [v for v in slots if v is not None]
        total = float(sum(known))
        table.write("A26", f"Итого за {len(known)} ч")
        table.write_formula("D26", "=SUM(D2:D25)", energy, total)
        table.write_formula("E26", "=SUM(E2:E25)", mw, total / 1000)
        table.set_landscape()
        table.fit_to_pages(1, 1)

        summary.hide_gridlines(2)
        summary.set_column("A:A", 2)
        summary.set_column("B:B", 32)
        summary.set_column("C:C", 28)
        summary.set_column("D:J", 10)
        title = book.add_format({"bold": True, "font_size": 18, "font_color": "#244C7F"})
        highlight = book.add_format({"bold": True, "font_size": 18, "font_color": "#244C7F",
                                     "num_format": '#,##0.000" кВт·ч"'})
        muted = book.add_format({"font_color": "#53677C"})
        summary.write("B2", "JezSolar · Почасовой прогноз", title)
        summary.write("B3", f"{day:%d.%m.%Y}   ·   {source}", muted)
        summary.set_row(4, 30)
        summary.write("B5", "Плановая выработка")
        summary.write_formula("C5", "='Почасовой прогноз'!D26", highlight, total)
        summary.write("B6", "Часов с прогнозом")
        summary.write_formula("C6", '=COUNT(\'Почасовой прогноз\'!C2:C25)&" из 24"', None, f"{len(known)} из 24")
        chart = book.add_chart({"type": "line"})
        chart.add_series({
            "name": [table.name, 0, 2],
            "categories": [table.name, 1, 1, 24, 1], "categories_data": [interval(h) for h in range(24)],
            "values": [table.name, 1, 2, 24, 2], "values_data": powers,
            "line": {"color": "#3866A1", "width": 2.5},
            "marker": {"type": "circle", "size": 5, "border": {"color": "#3866A1"}, "fill": {"color": "#3866A1"}},
        })
        chart.show_blanks_as("gap")
        chart.set_title({"name": "Плановая мощность по часам"})
        chart.set_x_axis({"name": "Интервал станции (UTC+5)", "num_font": {"rotation": -45, "size": 9}})
        chart.set_y_axis({"name": "Средняя мощность, МВт", "min": 0, "num_format": "0.##",
                          "major_gridlines": {"visible": True, "line": {"color": "#E2EAF2"}}})
        chart.set_legend({"none": True})
        chart.set_size({"width": 860, "height": 365})
        summary.insert_chart("B8", chart)
        summary.set_landscape()
        summary.fit_to_pages(1, 1)
        summary.print_area("A1:J28")
    return stream.getvalue()
