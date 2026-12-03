"""Plant P&L exports: a one-page monthly summary (PDF) and the variance table (Excel), for an operations review."""

from __future__ import annotations

import io

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from shopfloor.plant_pnl import PlantPnL, summary_line, worst_wc

NAVY = colors.HexColor("#1B3B5A")
GRID = colors.HexColor("#D9E2EC")
RED = colors.HexColor("#C53030")
GREEN = colors.HexColor("#1E8449")


def _money(v: float, cur: str) -> str:
    return f"-{cur}{abs(v):,.0f}" if v < 0 else f"{cur}{v:,.0f}"


def pnl_pdf(pp: PlantPnL, month, currency: str = "$") -> bytes:
    p = pp.month(month)
    d = pp.data
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=0.6 * inch, rightMargin=0.6 * inch, topMargin=0.6 * inch,
                            bottomMargin=0.6 * inch, title=f"Plant P&L {p.month:%b %Y}")
    ss = getSampleStyleSheet()
    small = ss["Normal"].clone("small", fontSize=8, textColor=colors.HexColor("#5B6770"))
    by = {v: w for v in ("Labour efficiency", "Material usage", "Labour rate", "Overtime") if (w := worst_wc(pp, p.month, v))}
    story = [Paragraph(f"{d.settings.company} · Plant P&L", ss["Normal"]), Paragraph(f"{p.month:%B %Y}", ss["Title"]),
             Paragraph(summary_line(p, by_wc=by, currency=currency), ss["Normal"]), Spacer(1, 10)]

    rows = [["Line", "Actual", "Flexed budget", "Original budget", "Variance vs flexed"]]
    for r in p.lines.itertuples():
        rows.append([r.label, _money(r.actual, currency), _money(r.flexed, currency), _money(r.budget, currency),
                     _money(r.var_flex, currency)])
    rows.append(["Margin %", f"{p.margin_pct:.1f}%", f"{p.flexed_margin / max(1e-9, float(p.lines.set_index('line').loc['revenue', 'flexed'])) * 100:.1f}%",
                 f"{p.budget_margin_pct:.1f}%", f"{p.margin_pct - p.budget_margin_pct:+.1f} pts"])
    rows.append(["Volume (units)", f"{p.units_actual:,.0f}", "", f"{p.units_budget:,.0f}", f"{p.units_actual - p.units_budget:+,.0f}"])
    t = Table(rows, colWidths=[1.8 * inch, 1.3 * inch, 1.3 * inch, 1.3 * inch, 1.4 * inch])
    style = [("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("BACKGROUND", (0, 0), (-1, 0), NAVY),
             ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
             ("ALIGN", (1, 0), (-1, -1), "RIGHT"), ("GRID", (0, 0), (-1, -1), 0.4, GRID),
             ("FONTNAME", (0, len(p.lines)), (-1, len(p.lines)), "Helvetica-Bold")]
    for i, r in enumerate(p.lines.itertuples(), start=1):
        style.append(("TEXTCOLOR", (4, i), (4, i), GREEN if r.var_flex >= 0 else RED))
    t.setStyle(TableStyle(style))
    story += [t, Spacer(1, 12), Paragraph("Bridge from budget margin to actual margin", ss["Heading4"])]

    vr = [["Variance", "Amount", "Usually caused by"], ["Budget margin", _money(p.budget_margin, currency), ""]]
    for r in p.variances.itertuples():
        if abs(r.amount) < 0.5:
            continue
        where = f" ({by[r.variance]})" if r.variance in by else ""
        vr.append([r.variance + where, _money(r.amount, currency), r.cause])
    vr.append(["Actual margin", _money(p.actual_margin, currency), ""])
    t2 = Table(vr, colWidths=[2.4 * inch, 1.3 * inch, 3.4 * inch])
    st2 = [("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("BACKGROUND", (0, 0), (-1, 0), NAVY),
           ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
           ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("GRID", (0, 0), (-1, -1), 0.4, GRID),
           ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"), ("FONTNAME", (0, len(vr) - 1), (-1, len(vr) - 1), "Helvetica-Bold")]
    for i in range(2, len(vr) - 1):
        amt = vr[i][1]
        st2.append(("TEXTCOLOR", (1, i), (1, i), RED if amt.startswith("-") else GREEN))
    t2.setStyle(TableStyle(st2))
    story += [t2, Spacer(1, 10),
              Paragraph("Flexed budget: variable lines x actual volume / budget volume; fixed lines at budget. Favourable "
                        "variances are positive. All figures are fictional sample data.", small)]
    doc.build(story)
    return buf.getvalue()


def variance_excel(pp: PlantPnL, month, currency: str = "$") -> bytes:
    p = pp.month(month)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        lines = p.lines.rename(columns={"label": "Line", "behaviour": "Behaviour", "actual": "Actual", "flexed": "Flexed budget",
                                        "budget": "Original budget", "var_flex": "Variance vs flexed",
                                        "var_budget": "Variance vs budget"}).drop(columns=["line"])
        lines.to_excel(xw, sheet_name="P&L", index=False)
        v = p.variances.rename(columns={"variance": "Variance", "amount": f"Amount ({currency})", "cost_line": "Cost line",
                                        "cause": "Usually caused by"})
        bridge = pd.concat([pd.DataFrame([{"Variance": "Budget margin", f"Amount ({currency})": p.budget_margin}]), v,
                            pd.DataFrame([{"Variance": "Actual margin", f"Amount ({currency})": p.actual_margin}])], ignore_index=True)
        bridge.to_excel(xw, sheet_name="Variances", index=False)
        rows = []
        for var in ("Labour efficiency", "Labour rate", "Material usage", "Overtime"):
            b = pp.variance_by(p.month, var, "wc_id")
            if len(b):
                rows.append(b.assign(variance=var)[["variance", "wc_id", "amount"]])
        if rows:
            pd.concat(rows, ignore_index=True).rename(columns={"wc_id": "Work centre", "amount": f"Amount ({currency})",
                                                               "variance": "Variance"}).to_excel(xw, sheet_name="By work centre", index=False)
        pp.trend().to_excel(xw, sheet_name="12-month trend", index=False)
        for ws in xw.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = max(12, min(40, max(len(str(c.value or "")) for c in col) + 2))
    return buf.getvalue()
