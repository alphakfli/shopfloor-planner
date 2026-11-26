"""Formatted Excel report and Power Query / Power BI named-table workbook."""

from __future__ import annotations

import io

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from shopfloor.engine import PlanResult
from shopfloor.reports.tables import output_tables

HEAD_FILL = PatternFill("solid", fgColor="1B3B5A")
WHITE_BOLD = Font(bold=True, color="FFFFFF")
SECTION_FILL = PatternFill("solid", fgColor="EAEFF2")
STATUS_FILL = {
    "Critical": PatternFill("solid", fgColor="FADBD8"),
    "Beyond horizon": PatternFill("solid", fgColor="F5B7B1"),
    "Late": PatternFill("solid", fgColor="FADBD8"),
    "Red": PatternFill("solid", fgColor="FADBD8"),
    "Material delay": PatternFill("solid", fgColor="FADBD8"),
    "Design hold": PatternFill("solid", fgColor="FCF3CF"),
    "Warning": PatternFill("solid", fgColor="FCF3CF"),
    "At risk (<=2d buffer)": PatternFill("solid", fgColor="FCF3CF"),
    "Amber": PatternFill("solid", fgColor="FCF3CF"),
    "Info": PatternFill("solid", fgColor="D6EAF8"),
    "On time": PatternFill("solid", fgColor="D5F5E3"),
    "Ready now": PatternFill("solid", fgColor="D5F5E3"),
    "Ready by release": PatternFill("solid", fgColor="E8F8F5"),
    "Green": PatternFill("solid", fgColor="D5F5E3"),
}


def _val(v):
    if v is None:
        return None
    if isinstance(v, float) and (np.isnan(v) or np.isinf(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.to_pydatetime()
    if v is pd.NaT:
        return None
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return None if np.isnan(v) else float(v)
    return v


def _write_df(ws, df: pd.DataFrame) -> None:
    ws.append(list(df.columns))
    for row in df.itertuples(index=False):
        ws.append([_val(v) for v in row])
    for j, col in enumerate(df.columns, start=1):
        ltr = get_column_letter(j)
        sample_lens = [len(str(x)) for x in df[col].head(120)] if len(df) else [0]
        ws.column_dimensions[ltr].width = min(60, max(11, len(str(col)) + 3, int(np.percentile(sample_lens, 90)) + 3))
        if pd.api.types.is_datetime64_any_dtype(df[col].dtype):
            for cell in ws[ltr][1:]:
                cell.number_format = "yyyy-mm-dd"
        elif pd.api.types.is_float_dtype(df[col].dtype):
            fmt = "0.0" if col.endswith(("_pct", "_hours", "_hrs")) else "#,##0"
            for cell in ws[ltr][1:]:
                cell.number_format = fmt


def excel_report(r: PlanResult) -> bytes:
    wb = Workbook()
    wb.properties.creator = "openpyxl"
    wb.properties.lastModifiedBy = "openpyxl"
    s, S, cur = r.settings, r.summary(), r.settings.currency

    ws = wb.active
    ws.title = "Executive Summary"
    ws["A1"] = f"ShopFloor Planner — {s.company}"
    ws["A1"].font = Font(bold=True, size=15)
    ws["A2"] = f"Snapshot: {s.as_of_date.isoformat()}  |  Scenario: {r.scenario.name}  |  Dispatch: {r.scenario.dispatch_rule}"
    ws.append([])

    summary_rows = [
        ("Schedule & Delivery", None),
        ("Active make-to-order jobs", S["active_orders"]),
        ("Clear to release (design + material)", S["orders_ready"]),
        ("Orders finishing on time", S["orders_on_time"]),
        ("Orders finishing late", S["orders_late"]),
        ("On-time delivery (OTD %)", f"{S['otd_pct']:.1f}%"),
        ("Total late order-days", S["total_late_days"]),
        (f"Revenue at risk ({cur})", S["revenue_at_risk"]),
        (f"Contract late-penalty exposure ({cur})", S["penalty_exposure"]),
        ("Capacity, Levelling & Trade-offs", None),
        ("4-week peak bottleneck utilization (%)", f"{S['peak_util_pct']:.1f}%"),
        ("Primary bottleneck work centre", S["peak_bottleneck"]),
        ("Line balance efficiency (%)", f"{S['balance_efficiency_pct']:.1f}%"),
        ("Total setup / changeover hours", S["total_setup_hours"]),
        ("Total overtime hours scheduled", S["total_overtime_hours"]),
        (f"Incremental scenario cost ({cur})", S["incremental_cost"]),
        ("Best $0 Lean option", r.levelling.best_zero_cost_option),
        ("Highest net-ROI option", r.levelling.best_roi_option),
        ("Daily SQDCC Shop Floor", None),
        ("Today's intra-shift attainment (%)", f"{S['attainment_today_pct']:.1f}%"),
        ("Today's first-pass yield (%)", f"{S['fpy_today_pct']:.1f}%"),
        ("Critical alerts requiring action", S["alerts_critical"]),
    ]
    for label, val in summary_rows:
        ws.append([label, val])
        if val is None:
            row_idx = ws.max_row
            ws.cell(row=row_idx, column=1).font = Font(bold=True)
            ws.cell(row=row_idx, column=1).fill = SECTION_FILL
            ws.cell(row=row_idx, column=2).fill = SECTION_FILL
    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 36

    for name, df in output_tables(r).items():
        if df is None or df.empty:
            continue
        sh = wb.create_sheet(name[:31])
        _write_df(sh, df)
        for c in sh[1]:
            c.fill = HEAD_FILL
            c.font = WHITE_BOLD
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        sh.freeze_panes = "A2"
        sh.auto_filter.ref = sh.dimensions

        # Highlight status / severity cells
        for status_col in ("severity", "schedule_status", "ctb_status", "status"):
            if status_col in df.columns:
                c_idx = list(df.columns).index(status_col) + 1
                for r_idx in range(2, len(df) + 2):
                    cell = sh.cell(row=r_idx, column=c_idx)
                    fill = STATUS_FILL.get(str(cell.value))
                    if fill is not None:
                        cell.fill = fill

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def powerquery_workbook(r: PlanResult) -> bytes:
    """Plain Excel Tables (tbl_*) one per sheet for direct Power Query / Power BI ingestion."""
    wb = Workbook()
    wb.properties.creator = "openpyxl"
    wb.properties.lastModifiedBy = "openpyxl"
    wb.remove(wb.active)

    for name, df in output_tables(r).items():
        if df is None or df.empty:
            continue
        ws = wb.create_sheet(name[:31])
        _write_df(ws, df)
        ref = f"A1:{get_column_letter(len(df.columns))}{len(df) + 1}"
        tbl = Table(displayName=f"tbl_{name[:24]}", ref=ref)
        tbl.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        ws.add_table(tbl)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
