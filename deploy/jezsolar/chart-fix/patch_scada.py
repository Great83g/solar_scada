
def change(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"Неизвестная версия графика SCADA ({before[:34]})")
    return text.replace(before, after)


def scada_view(source, lat, lon, zone):
    marker = '"daylightHours": window(day, '
    if marker in source:
        if marker + f'{lat!r}, {lon!r}, {zone!r})' not in source:
            raise ValueError("В установленной версии графика другие координаты")
        return source
    source = change(source, 'from . import live', 'from . import live\nfrom .jezsolar_daylight import window')
    return change(source, '"chart": {"plan":', '"chart": {' + marker + f'{lat!r}, {lon!r}, {zone!r}), "plan":')


def scada_chart(source):
    if "daylightHours" in source:
        return source
    source = change(source, "const {plan, actual,", "const {daylightHours: [startHour, endHour], plan, actual,")
    source = change(source, "left + slot / 144", "left + (slot / 6 - startHour) / (endHour - startHour)")
    source = source.replace("x(144)", "x(endHour*6)")
    source = change(source, "let i = 0; i < values.length;", "let i = startHour*6/stride; i < Math.min(values.length, endHour*6/stride);")
    source = change(source, "while (++i < values.length &&", "while (++i < Math.min(values.length, endHour*6/stride) &&")
    source = change(source, "if (!Number.isFinite(v)) return;", "if (hr < startHour || hr >= endHour || !Number.isFinite(v)) return;")
    source = change(source, "if (hr === 0 ||", "if (hr === startHour ||")
    source = change(source, "let hr=0; hr<=24;", "let hr=startHour; hr<=endHour;")
    source = change(source, "left)/(x(endHour*6)-left)*144", "left)/(x(endHour*6)-left)*(endHour-startHour)*6 + startHour*6")
    source = change(source, "Math.min(23,Math.max(0,Math.floor(slot/6)))", "Math.min(endHour-1,Math.max(startHour,Math.floor(slot/6)))")
    source = change(source, "Math.min(143,Math.max(0,Math.round(slot)))", "Math.min(endHour*6-1,Math.max(startHour*6,Math.round(slot)))")
    source = change(source, "selected === null ? 72 : Math.max(0, Math.min(144-stride,", "selected === null ? startHour*6 : Math.max(startHour*6, Math.min(endHour*6-stride,")
    source = change(source, "scale([...plan, ...measuredPower])", "scale([...plan.slice(startHour,endHour), ...measuredPower.slice(startHour*6/stride,endHour*6/stride)])")
    source = change(source, "showPlan.checked ? sunPlan : []", "showPlan.checked ? sunPlan.slice(startHour,endHour) : []")
    source = change(source, "showActual.checked ? measuredSun : []", "showActual.checked ? measuredSun.slice(startHour*6/stride,endHour*6/stride) : []")
    return source
