"""Create the Excel report using the station's existing Python environment."""
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile


SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def workbook(rows):
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml", """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
          <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
          <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
          <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
        </Types>""")
        book.writestr("_rels/.rels", f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" Type="{OFFICE_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr("xl/workbook.xml", f'<workbook xmlns="{SHEET}" xmlns:r="{OFFICE_REL}"><sheets><sheet name="История мощности" sheetId="1" r:id="rId1"/></sheets></workbook>')
        book.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" Type="{OFFICE_REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        with book.open("xl/worksheets/sheet1.xml", "w") as sheet:
            sheet.write(f'<worksheet xmlns="{SHEET}"><cols><col min="1" max="2" width="16" customWidth="1"/><col min="3" max="10" width="21" customWidth="1"/></cols><sheetData>'.encode())
            for index, row in enumerate(rows, 1):
                cells = []
                for column, value in enumerate(row):
                    address = f"{chr(65 + column)}{index}"
                    if isinstance(value, str):
                        cells.append(f'<c r="{address}" t="inlineStr"><is><t>{escape(value)}</t></is></c>')
                    elif value is not None:
                        cells.append(f'<c r="{address}"><v>{value}</v></c>')
                sheet.write((f'<row r="{index}">' + "".join(cells) + "</row>").encode())
            sheet.write(b"</sheetData></worksheet>")
    return output.getvalue()
