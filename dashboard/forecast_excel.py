"""Hourly forecast export. The first sheet is also the operator's RFC input table."""
from datetime import datetime, time, timezone
from io import BytesIO

from xlsxwriter import Workbook


def interval(hour):
    return f"{hour:02}:00–{hour + 1:02}:00"


def forecast_workbook(day, slots, source, local, actual):
    if len(slots) != 24 or len(actual) != 24:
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
        table.set_column("I:K", 26)
        table.set_row(0, 24)
        table.write_row(0, 0, ("Дата станции", "Интервал (UTC+5)", "План, МВт (сред.)",
                               "Энергия, кВт·ч", "Энергия, МВт·ч", "Дата UTC", "Интервал UTC", "Источник",
                               "Факт SmartLogger, МВт", "Факт, кВт·ч", "Факт − план, кВт·ч"), header)
        powers, actual_powers, differences = [], [], []

        for h, kwh in enumerate(slots):
            utc = datetime.combine(day, time(h), local).astimezone(timezone.utc)
            power = float(kwh / 1000) if kwh is not None else None
            fact = actual[h]
            actual_power = float(fact / 1000) if fact is not None else None
            powers.append(power)
            actual_powers.append(actual_power)
            row = h + 1
            table.write_row(row, 0, (day.isoformat(), interval(h)))
            table.write(row, 2, power, mw)
            table.write(row, 3, kwh, energy)
            table.write(row, 4, power, mw)
            table.write_row(row, 5, (utc.date().isoformat(), interval(utc.hour), source))
            table.write(row, 8, actual_power, mw)
            table.write(row, 9, fact, energy)
            diff = None
            if kwh is not None and fact is not None:
                diff = fact - kwh
                differences.append(diff)
            n = row + 1
            table.write_formula(row, 10, f'=IF(COUNT(D{n},J{n})=2,J{n}-D{n},"")',
                                energy, float(diff) if diff is not None else "")
        known = [v for v in slots if v is not None]
        total = float(sum(known))
        table.write("A26", f"Итого за {len(known)} ч")
        table.write_formula("D26", "=SUM(D2:D25)", energy, total)
        table.write_formula("E26", "=SUM(E2:E25)", mw, total / 1000)
        facts = [v for v in actual if v is not None]
        actual_total = float(sum(facts)) if facts else ""
        difference = float(sum(differences)) if differences else ""
        for column, result in (("J", actual_total), ("K", difference)):
            cells = f"{column}2:{column}25"
            table.write_formula(f"{column}26", f'=IF(COUNT({cells}),SUM({cells}),"")', energy, result)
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
        summary.write("B2", "JezSolar · План и факт", title)
        summary.write("B3", f"{day:%d.%m.%Y}   ·   {source}", muted)
        summary.set_column("D:D", 3)
        summary.set_column("E:E", 24)
        summary.set_column("F:F", 16)
        table_ref = "'Почасовой прогноз'!"
        for row, label, col, result, count, count_label in (
            (5, "Плановая выработка", "D", total, len(known), "Часов с планом"),
            (6, "Факт SmartLogger", "J", actual_total, len(facts), "Часов с фактом"),
            (7, "Факт − план за общие часы", "K", difference, len(differences), "Сопоставимых часов"),
        ):
            count_range = table_ref + f"{col}2:{col}25"
            summary.set_row(row - 1, 28)
            summary.write(f"B{row}", label)
            summary.write_formula(f"C{row}", f'=IF(COUNT({count_range}),{table_ref}{col}26,"Нет данных")',
                                  highlight, result if count else "Нет данных")
            summary.write(f"E{row}", count_label, muted)
            summary.write_formula(f"F{row}", f'=COUNT({count_range})&" из 24"', None, f"{count} из 24")

        chart = book.add_chart({"type": "line"})
        for name, col, values, color, dash, marker in (
            ("План InTech", 2, powers, "#3866A1", "dash", "circle"),
            ("Факт SmartLogger", 8, actual_powers, "#BF443B", "solid", "diamond"),
        ):
            chart.add_series({
                "name": name,
                "categories": [table.name, 1, 1, 24, 1], "categories_data": [interval(h) for h in range(24)],
                "values": [table.name, 1, col, 24, col], "values_data": values,
                "line": {"color": color, "width": 2.25, "dash_type": dash},
                "marker": {"type": marker, "size": 4, "border": {"color": color}, "fill": {"color": color}},
            })
        chart.show_blanks_as("gap")
        chart.set_title({"name": "План и факт мощности по часам"})
        chart.set_x_axis({"name": "Интервал станции (UTC+5)", "num_font": {"rotation": -45, "size": 9}})
        chart.set_y_axis({"name": "Средняя мощность, МВт", "min": 0, "num_format": "0.##",
                          "major_gridlines": {"visible": True, "line": {"color": "#E2EAF2"}}})
        chart.set_legend({"position": "bottom"})
        chart.set_size({"width": 860, "height": 365})
        summary.insert_chart("B9", chart)
        summary.set_landscape()
        summary.fit_to_pages(1, 1)
        summary.print_area("A1:J29")
    return stream.getvalue()
