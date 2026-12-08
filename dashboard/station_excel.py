"""Station history export for the operator dashboard, using the selected station dates."""
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from xlsxwriter import Workbook


def solar_intervals(cursor, start, end, minutes):
    from operator_plan.irradiance import measured_sun

    result = {}
    day = start
    while day < end:
        next_day = day + timedelta(days=1)
        samples = measured_sun(cursor, day, next_day)
        width = minutes // 10
        for pos in range(0, len(samples), width):
            values = samples[pos:pos + width]
            if len(values) == width and None not in values:
                result[day + timedelta(minutes=10 * pos)] = sum(values) / width
        day = next_day
    return result


def day_chart(book, summary, detail, labels, powers, sun):
    chart = book.add_chart({"type": "line"})
    for name, column, values, colour, secondary in (
        ("Мощность станции", 2, powers, "#3567A5", False),
        ("Солнечная иррадиация", 10, sun, "#CE8000", True),
    ):
        chart.add_series({
            "name": name,
            "categories": [detail.name, 1, 12, len(labels), 12], "categories_data": labels,
            "values": [detail.name, 1, column, len(labels), column], "values_data": values,
            "line": {"color": colour, "width": 2.25}, "y2_axis": secondary,
        })
    chart.set_title({"name": "Мощность и солнечная иррадиация"})
    chart.show_hidden_data()
    chart.set_x_axis({"name": "Время станции (UTC+5)", "interval_unit": 1,
                      "label_position": "low", "position_axis": "on_tick"})
    chart.set_y_axis({"name": "Мощность, кВт", "major_gridlines": {"visible": True, "line": {"color": "#E2EAF2"}}})
    chart.set_y2_axis({"name": "Иррадиация, Вт/м²", "major_gridlines": {"visible": False}})
    chart.set_legend({"position": "bottom"})
    chart.show_blanks_as("gap")
    chart.set_size({"width": 820, "height": 350})
    summary.insert_chart("B11", chart)


def history_workbook(rows, first, last, minutes):
    stream = BytesIO()
    # The longest supported export has 13,392 detail rows. Stream them in order.
    with Workbook(stream, {"constant_memory": True, "strings_to_formulas": False,
                           "strings_to_urls": False}) as book:
        summary = book.add_worksheet("Сводка")
        detail = book.add_worksheet("История мощности")
        header = book.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": "#355B8E",
                                  "valign": "vcenter"})
        body = book.add_format({"num_format": "#,##0.00#"})
        headline = book.add_format({"bold": True, "font_size": 20, "font_color": "#244C7F",
                                    "num_format": '#,##0.00" кВт·ч"'})
        title = book.add_format({"bold": True, "font_size": 16, "font_color": "#244C7F"})
        note = book.add_format({"font_color": "#506174"})
        detail.freeze_panes(1, 2)
        detail.set_column("A:B", 17)
        detail.set_column("C:I", 19, body)
        detail.set_column("J:J", 21)
        detail.set_column("K:L", 26, body)
        detail.set_row(0, 25)
        rows = iter(rows)
        detail.write_row(0, 0, next(rows), header)
        total = Decimal(0)
        counted = 0
        labels, powers, irradiance = [], [], []
        if first == last:
            detail.set_column("M:M", 12, None, {"hidden": True})
            detail.write("M1", "Метки времени графика")
        for row_num, row in enumerate(rows, 1):
            detail.write_row(row_num, 0, row)
            if row[11] is not None:
                counted += 1
                total += Decimal(str(row[11]))
            if first == last:
                label = row[1] if (row_num - 1) % (120 // minutes) == 0 else " "
                labels.append(label)
                detail.write_string(row_num, 12, label)
                powers.append(float(row[2]) if row[2] is not None else None)
                irradiance.append(row[10])
        detail.autofilter(0, 0, row_num, 11)
        detail.set_landscape()
        detail.fit_to_pages(1, 0)
        detail.repeat_rows(0)

        expected = ((last - first).days + 1) * 24
        period = first.strftime("%d.%m.%Y")
        if first != last:
            period += " – " + last.strftime("%d.%m.%Y")
        summary.hide_gridlines(2)
        summary.set_column("A:A", 2)
        summary.set_column("B:B", 39)
        summary.set_column("C:C", 29)
        summary.set_column("D:H", 12)
        summary.write("B2", "JezSolar · Отчёт о выработке", title)
        summary.write("B3", f"{period}  ·  шаг {minutes} мин  ·  UTC+5", note)
        summary.set_row(4, 30)
        summary.write("B5", "Общая выработка за период")
        energy_range = f"'История мощности'!L2:L{row_num + 1}"
        summary.write_formula("C5", f'=IF(COUNT({energy_range}),SUM({energy_range}),"Нет данных")',
                              headline, float(total) if counted else "Нет данных")
        summary.write("B6", "Часов с подтверждённой выработкой")
        coverage = f"{counted} из {expected}" + (" · неполный период" if counted < expected else "")
        summary.write_formula("C6", f'=COUNT({energy_range})&" из {expected}"&'
                              f'IF(COUNT({energy_range})<{expected}," · неполный период","")', None, coverage)
        summary.write("B8", "Выработка рассчитана по завершённым часам с показаниями всех шести инверторов.", note)
        summary.write("B9", "Иррадиация — по метеостанции Ammonit. Для среднего за час нужны все 6 измерений. Пропуски оставлены пустыми.", note)
        if first == last:
            day_chart(book, summary, detail, labels, powers, irradiance)
        summary.set_landscape()
        summary.fit_to_pages(1, 1)
    return stream.getvalue()
