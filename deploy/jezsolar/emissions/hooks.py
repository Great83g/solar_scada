"""Small insertions shared by both the archived and current station layouts."""
from pathlib import Path

API = Path("dashboard/live.py")
PAGE = Path("dashboard/templates/dashboard/live.html")
POWER = '<div class="kpi featured"><p class="kpi-label">Активная мощность</p><div class="kpi-number"><span id="power" class="value">—</span><span class="unit">кВт</span></div></div>'
HOOKS = {
    API: [
        ("from django.contrib.auth.decorators import login_required", "from django.apps import apps\n", ""),
        ("    return JsonResponse(result)", '    if apps.is_installed("jezsolar_emissions"):\n'
         '        from jezsolar_emissions.history import summary\n'
         '        result["co2"] = summary(start, end, now)\n', ""),
    ],
    PAGE: [
        ("</head>", '{% include "dashboard/emissions_display.html" %}\n', ""),
        (POWER, "", '\n{% include "dashboard/emissions_card.html" %}'),
        ('  el("energy-label").classList.toggle("warning",!complete);', "", "\n  renderEmissions(data);"),
        ('    status("Нет обновления","warning");', "", '\n    renderEmissions(null, "История CO₂ временно недоступна");'),
        ("function changeSelection() {", "", '\n  renderEmissions(null, "Загрузка истории…");'),
    ],
}


def apply_hooks(path, hooks):
    before = path.read_text(encoding="utf-8")
    after = before
    for anchor, prefix, suffix in hooks:
        insertion = prefix + anchor + suffix
        if after.count(insertion) == 1:
            continue
        if after.count(anchor) != 1:
            raise RuntimeError(f"Требуется сверка с установленным файлом {path.name}: {anchor}")
        after = after.replace(anchor, insertion)
    if after != before:
        path.write_text(after, encoding="utf-8")
