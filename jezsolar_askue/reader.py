"""Fixed Observer XLSX for JezSolar. No execution, formula evaluation or external links."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import re
import zlib
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

LOCAL = ZoneInfo("Asia/Almaty")
REPORT_ZONE = timezone(timedelta(hours=1))
LIMIT = 2 * 1024 * 1024
COLS = list("FGHIJKLMNOPQRSTUVWXYZ") + ["AA", "AB", "AC"]
CHANNELS = {8:"Wакт. Отдача", 11:"Wреакт. Отдача", 14:"Wакт. Прием",
            17:"Wреакт. Прием", 20:"Wакт. Прием", 23:"Wреакт. Прием"}


class InvalidReport(ValueError):
    pass


def expect(ok, reason):
    if not ok:
        raise InvalidReport(reason)


def xml(book, path):
    raw = book.read(path)
    expect(b"\x00" not in raw and b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper(),
           "Недопустимый XML")
    return ET.fromstring(raw)


def string(node):
    return "".join(n.text or "" for n in node.findall(".//{*}t"))


def cells_of(body):
    expect(len(body) <= LIMIT and body.startswith(b'PK'), "Нужен отчёт XLSX до 2 МБ")
    with ZipFile(BytesIO(body)) as z:
        files = z.infolist()
        expect(len(files) <= 100 and len(set(z.namelist())) == len(files)
               and sum(i.file_size for i in files) <= 8 * 1024**2
               and not any(i.flag_bits & 1 or i.filename.endswith(".bin") and 'printerSettings' not in i.filename
                           or 'externalLinks/' in i.filename for i in files), "Неверная структура XLSX")
        tabs = [n for n in xml(z, 'xl/workbook.xml').findall('.//{*}sheet') if n.get('name') == 'Лист1']
        expect(len(tabs) == 1, "Нет листа отчёта «Лист1»")
        rid = tabs[0].get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
        rel = xml(z, 'xl/_rels/workbook.xml.rels')
        targets = [e.get('Target','').lstrip('/') for e in rel if e.get('Id') == rid and not e.get('TargetMode')]
        expect(len(targets) == 1 and re.fullmatch(r'(?:xl/)?worksheets/sheet[0-9]+\.xml',targets[0]), "Неверный лист")
        shared = [string(si) for si in xml(z, 'xl/sharedStrings.xml')] if 'xl/sharedStrings.xml' in z.namelist() else []
        sheet = xml(z, targets[0] if targets[0].startswith('xl/') else 'xl/'+targets[0])
        cells = {}
        for c in sheet.findall('.//{*}sheetData/{*}row/{*}c'):
            ref, kind, value = c.get('r'), c.get('t'), c.findtext('{*}v')
            expect(ref and ref not in cells, "Повтор ячейки")
            if kind == 's':
                expect(value and value.isdecimal() and int(value) < len(shared), 'Неверная строка')
                value = shared[int(value)]
            if kind == 'inlineStr':
                value = string(c)
            if kind in ('b','e'):
                value = None
            cells[ref] = (value or '').strip()
        return cells


def parse(body):
    try:
        cells = cells_of(body)
        return validate(cells)
    except InvalidReport:
        raise
    except (KeyError, IndexError, BadZipFile, ET.ParseError, ArithmeticError, ValueError, TypeError,
            OSError, RuntimeError, EOFError, LookupError, zlib.error) as exc:
        raise InvalidReport("Не удалось прочитать отчёт Жезказгана") from exc


def validate(c):
    def normalized(label):
        return re.sub(r'[^а-яa-z0-9]+','',label.lower().replace('ё','е'))

    def number(ref):
        raw = c.get(ref, '')
        expect(re.fullmatch(r'[0-9]{1,15}(?:\.[0-9]{1,15})?',raw), f"Нет числового значения в {ref}")
        return Decimal(raw)

    expect(normalized(c.get('A2','')) == 'сэсжезказгансолар', "Другая станция")
    expect('отпайка10кв' in normalized(c.get('A8','')) and normalized(c.get('A20',''))=='тсн04кв',
           "Изменились точки учёта")
    expect('utc+1)' in c.get('A6','').replace(' ','').lower() and
           'utc+5)' in c.get('A7','').replace(' ','').lower(), "Другие часовые пояса")
    try:
        datecell = c['C4']
        day = (datetime.strptime(datecell,'%d.%m.%Y') if '.' in datecell else
               datetime(1899,12,30)+timedelta(days=int(datecell))).date()
    except (KeyError, ValueError, OverflowError) as exc:
        raise InvalidReport("Неверная дата отчёта") from exc
    expect(2024 <= day.year < 2100, "Дата вне периода UTC+5")
    midnight = datetime.combine(day, datetime.min.time(), REPORT_ZONE)
    hours = []
    for i,col in enumerate(COLS):
        # Excel labels are interval ENDS. The same instant appears in both rows.
        left = (midnight + timedelta(hours=i)).astimezone(LOCAL)
        right = left + timedelta(hours=1)
        for row, h in ((6,i+1),(7,i+5)):
            value = number(f'{col}{row}')*24
            expect(abs(value-h)<Decimal('.000001') or (h>=24 and abs(value-h+24)<Decimal('.000001')),
                   f"Нарушена сетка времени {col}{row}")
        expect(right.hour == (i+5)%24 and right.utcoffset()==timedelta(hours=5), "Смещение часового пояса")
        hours.append((left, {}))
    for row, label in CHANNELS.items():
        expect(normalized(c.get(f'B{row}',''))==normalized(label), f"Неверный канал B{row}")
        expect('квтч' in normalized(c.get(f'C{row+2}','')) or
               (row in (11,17,23) and 'кварч' in normalized(c.get(f'C{row+2}',''))), 'Неизвестная единица энергии')
        previous, total = None, Decimal(0)
        for i,col in enumerate(COLS):
            start, end, used = (number(f'{col}{row+n}') for n in range(3))
            expect(previous is None or previous == start, f"Разрыв показаний {col}{row}")
            expect(abs(end-start-used) <= Decimal('0.000001'), f"Расхождение показаний {col}{row+2}")
            expect(row not in (8,14,20) or (used < 10**12 and used == used.quantize(Decimal("0.000001"))), f"Недопустимая точность {col}{row+2}")
            if row == 8:
                expect(used <= 1201, "Отдача превышает мощность станции")
            hours[i][1][str(row)] = [str(start),str(end),str(used)]
            total += used
            previous = end
        for n, v in enumerate((number(f'F{row}'), previous, total)):
            # The report generator or an email gateway may omit formula caches.
            key = 'E'+str(row+n)
            if c.get(key):
                expect(abs(number(key)-v)<=Decimal('0.000001'), f"Не сходится итог {key}")
    return day, hours
