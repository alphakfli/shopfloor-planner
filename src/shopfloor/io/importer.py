"""Load Dataset from an .xlsx workbook or a collection/folder of CSV files, and serialize Dataset to .xlsx."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from shopfloor.models import (
    SCHEMA,
    Dataset,
    ValidationIssue,
    empty_table,
    normalize,
    parse_settings,
    settings_to_df,
    validate_dataset,
)

HEAD_FILL = PatternFill("solid", fgColor="1B3B5A")
HEAD_FONT = Font(bold=True, color="FFFFFF")


def _clean_cell(v):
    if v is None:
        return None
    if isinstance(v, float) and (np.isnan(v) or np.isinf(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.strftime("%Y-%m-%d")
    if v is pd.NaT:
        return None
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return None if np.isnan(v) else float(v)
    return v


def load_files(files: dict[str, bytes]) -> tuple[Dataset, list[ValidationIssue]]:
    """Load Dataset from uploaded file dict {filename: raw_bytes}."""
    raw_tables: dict[str, pd.DataFrame] = {}
    for fname, content in files.items():
        low = fname.lower()
        if low.endswith((".xlsx", ".xlsm")):
            xl = pd.ExcelFile(io.BytesIO(content))
            for sh in xl.sheet_names:
                key = sh.strip().lower()
                if key == "readme":
                    continue
                raw_tables[key] = pd.read_excel(xl, sheet_name=sh)
        elif low.endswith(".csv"):
            stem = Path(fname).stem.strip().lower()
            raw_tables[stem] = pd.read_csv(io.BytesIO(content))

    settings = parse_settings(raw_tables.get("settings"))
    tables: dict[str, pd.DataFrame] = {}
    for tname in SCHEMA:
        tables[tname] = normalize(tname, raw_tables.get(tname)) if tname in raw_tables else empty_table(tname)

    ds = Dataset(settings=settings, **tables)
    return ds, validate_dataset(ds)


def load_path(path: str | Path) -> tuple[Dataset, list[ValidationIssue]]:
    p = Path(path)
    if p.is_dir():
        files = {f.name: f.read_bytes() for f in sorted(p.glob("*.csv"))}
        return load_files(files)
    return load_files({p.name: p.read_bytes()})


def workbook_bytes(data: Dataset) -> bytes:
    """Export the full input Dataset to a clean multi-sheet .xlsx workbook."""
    wb = Workbook()
    wb.properties.creator = "openpyxl"
    wb.properties.lastModifiedBy = "openpyxl"
    ws0 = wb.active
    ws0.title = "settings"
    sdf = settings_to_df(data.settings)
    ws0.append(list(sdf.columns))
    for r in sdf.itertuples(index=False):
        ws0.append([_clean_cell(x) for x in r])
    for c in ws0[1]:
        c.fill = HEAD_FILL
        c.font = HEAD_FONT
    ws0.column_dimensions["A"].width = 26
    ws0.column_dimensions["B"].width = 34
    ws0.column_dimensions["C"].width = 58

    for tname in SCHEMA:
        df: pd.DataFrame = getattr(data, tname)
        ws = wb.create_sheet(tname[:31])
        ws.append(list(df.columns))
        for r in df.itertuples(index=False):
            ws.append([_clean_cell(x) for x in r])
        for j, col in enumerate(df.columns, start=1):
            cell = ws.cell(row=1, column=j)
            cell.fill = HEAD_FILL
            cell.font = HEAD_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center")
            ltr = get_column_letter(j)
            max_len = max([len(str(col))] + [len(str(x)) for x in df[col].head(100)]) if len(df) else len(str(col))
            ws.column_dimensions[ltr].width = min(48, max(11, max_len + 3))
        ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
