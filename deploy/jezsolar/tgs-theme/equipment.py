"""Apply small, idempotent edits to the installed equipment cards and their polling callbacks."""
INCLUDE = '{% include "dashboard/equipment_connection.html" %}'
EDITS = (
    ("</head>", INCLUDE + "\n</head>"),
    ('<span id="smartlogger-poll">—</span>', '<span id="smartlogger-poll">—</span>\n'
     '<span id="smartlogger-connection" class="connection warning">Нет свежих данных</span>'),
    ('<time id="ammonit-poll">—</time>', '<time id="ammonit-poll">—</time>\n'
     '<span id="ammonit-connection" class="connection warning">Нет свежих данных</span>'),
    ("function render(data) {", "function render(data, serverNow) {"),
    ("if(mine===revision) render(data);",
     'if(mine===revision) render(data, Date.parse(result.headers.get("Date")) || Date.now());'),
    ("updateEquipment(data.devices);", "updateEquipment(data.devices, serverNow);\n"
     '  showEquipmentConnection(el("smartlogger-connection"), data.count > 0 && data.stale === false ? data.latest : null, serverNow);'),
    ("updateEquipment([]);", 'updateEquipment([]);\n    showEquipmentConnection(el("smartlogger-connection"), null);'),
    ("function updateEquipment(devices) {", "function updateEquipment(devices, serverNow) {"),
    ('status.textContent=fresh?"На связи":"Нет свежих данных";\n'
     '    status.classList.toggle("good",fresh);\n    status.classList.toggle("warning",!fresh);',
     'showEquipmentConnection(status, fresh ? device.last_response : null, serverNow);'),
    ("async function refreshMeteoCard() {",
     "let meteoRevision = 0;\nasync function refreshMeteoCard() {\n  const mine = ++meteoRevision;"),
    ("const {channels}=await response.json();",
     "const {channels}=await response.json();\n    if (mine !== meteoRevision) return;"),
    ('el("ammonit-poll").textContent=stamp?', 'showEquipmentConnection(el("ammonit-connection"), stamp, '
     'Date.parse(response.headers.get("Date")) || Date.now());\n    el("ammonit-poll").textContent=stamp?'),
    ("} catch {\n    summary.replaceChildren();", "} catch {\n    if (mine !== meteoRevision) return;\n"
     '    showEquipmentConnection(el("ammonit-connection"), null);\n    summary.replaceChildren();'),
)


def update_equipment(text):
    newline = "\r\n" if "\r\n" in text else "\n"
    for original, replacement in EDITS:
        original = original.replace("\n", newline)
        replacement = replacement.replace("\n", newline)
        if text.count(replacement) == 1:
            continue
        if text.count(original) != 1:
            raise ValueError(f"Не найден однозначный участок карточек оборудования: {original.splitlines()[0]}")
        text = text.replace(original, replacement, 1)
    return text
