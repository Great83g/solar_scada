"""Create the Excel report using the station's existing Python environment."""
from io import BytesIO
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZIP_DEFLATED, ZipFile


SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


FORECAST_STYLES = f'''<styleSheet xmlns="{SHEET}">
<numFmts count="2"><numFmt numFmtId="164" formatCode="#,##0.000"/><numFmt numFmtId="165" formatCode="0.000000"/></numFmts>
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF285641"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>
<cellXfs count="4"><xf/><xf fontId="1" fillId="2" applyFont="1" applyFill="1"/><xf numFmtId="164" applyNumberFormat="1"/><xf numFmtId="165" applyNumberFormat="1"/></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''


def workbook(rows, sheet_name="История мощности", forecast=False):
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as book:
        styles_type = '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>' if forecast else ""
        styles_rel = f'<Relationship Id="rId2" Type="{OFFICE_REL}/styles" Target="styles.xml"/>' if forecast else ""
        if forecast:
            book.writestr("xl/styles.xml", FORECAST_STYLES)
        book.writestr("[Content_Types].xml", f"""<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
          <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
          <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
          <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
        {styles_type}</Types>""")
        book.writestr("_rels/.rels", f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" Type="{OFFICE_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr("xl/workbook.xml", f'<workbook xmlns="{SHEET}" xmlns:r="{OFFICE_REL}"><sheets><sheet name={quoteattr(sheet_name)} sheetId="1" r:id="rId1"/></sheets></workbook>')
        book.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" Type="{OFFICE_REL}/worksheet" Target="worksheets/sheet1.xml"/>{styles_rel}</Relationships>')
        with book.open("xl/worksheets/sheet1.xml", "w") as sheet:
            sheet.write(f'<worksheet xmlns="{SHEET}">'.encode())
            if forecast:
                sheet.write(b'<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>')
                widths = [18, 23, 24, 23, 24, 18, 19, 30]
                cols = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths, 1))
            else:
                cols = '<col min="1" max="2" width="16" customWidth="1"/><col min="3" max="10" width="21" customWidth="1"/>'
            sheet.write(f"<cols>{cols}</cols><sheetData>".encode())
            for index, row in enumerate(rows, 1):
                cells = []
                for column, value in enumerate(row):
                    address = f"{chr(65 + column)}{index}"
                    style = ""
                    if forecast:
                        if index == 1:
                            style = ' s="1"'
                        elif column in (2, 3, 4):
                            style = ' s="2"' if column == 3 else ' s="3"'
                    if isinstance(value, str):
                        cells.append(f'<c r="{address}"{style} t="inlineStr"><is><t>{escape(value)}</t></is></c>')
                    elif forecast and isinstance(value, tuple):
                        formula, cached = value
                        cells.append(f'<c r="{address}"{style}><f>{escape(formula)}</f><v>{cached}</v></c>')
                    elif value is not None:
                        cells.append(f'<c r="{address}"{style}><v>{value}</v></c>')
                sheet.write((f'<row r="{index}">' + "".join(cells) + "</row>").encode())
            sheet.write(b"</sheetData></worksheet>")
    return output.getvalue()
