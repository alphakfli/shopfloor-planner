"""Generate a self-documented blank Excel input template."""

from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from shopfloor.models import SCHEMA, Settings, settings_to_df

HEAD_FILL = PatternFill("solid", fgColor="1B3B5A")
SUB_FILL = PatternFill("solid", fgColor="EAEFF2")
HEAD_FONT = Font(bold=True, color="FFFFFF")
DESC_FONT = Font(italic=True, size=9, color="334E68")


def template_bytes() -> bytes:
    wb = Workbook()
    wb.properties.creator = "openpyxl"
    wb.properties.lastModifiedBy = "openpyxl"

    readme = wb.active
    readme.title = "README"
    readme["A1"] = "ShopFloor Planner — Input Workbook Guide"
    readme["A1"].font = Font(bold=True, size=14)
    readme["A3"] = "Fill in each sheet starting on row 2 (keep column names in row 1 unchanged), then upload in the sidebar."
    readme.append([])
    readme.append(["Sheet", "Column", "Type", "Default", "Description"])
    for c in readme[5]:
        c.fill = HEAD_FILL
        c.font = HEAD_FONT
    for tname, cols in SCHEMA.items():
        for col, kind, default, desc in cols:
            readme.append([tname, col, kind, "" if default is None else str(default), desc])
    for i, w in enumerate((20, 26, 10, 16, 72), start=1):
        readme.column_dimensions[get_column_letter(i)].width = w

    ws_set = wb.create_sheet("settings")
    sdf = settings_to_df(Settings())
    ws_set.append(list(sdf.columns))
    for r in sdf.itertuples(index=False):
        ws_set.append(list(r))
    for c in ws_set[1]:
        c.fill = HEAD_FILL
        c.font = HEAD_FONT
    ws_set.column_dimensions["A"].width = 26
    ws_set.column_dimensions["B"].width = 34
    ws_set.column_dimensions["C"].width = 60

    for tname, cols in SCHEMA.items():
        ws = wb.create_sheet(tname[:31])
        ws.append([c for c, _, _, _ in cols])
        for j, (col, _, _, desc) in enumerate(cols, start=1):
            c1 = ws.cell(row=1, column=j)
            c1.fill = HEAD_FILL
            c1.font = HEAD_FONT
            c1.alignment = Alignment(horizontal="center")
            ws.column_dimensions[get_column_letter(j)].width = min(40, max(14, len(col) + 4))
            c1.comment = None
            _ = desc
        ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
