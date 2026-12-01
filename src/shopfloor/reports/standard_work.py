"""Standard work documents as PDFs: standard work sheet, work instruction and combination sheet (one page each)."""

from __future__ import annotations

import io

import pandas as pd
from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

NAVY = colors.HexColor("#1B3B5A")
GRID = colors.HexColor("#D9E2EC")
TYPE_COLOR = {"manual": colors.HexColor("#2B6CB0"), "machine": colors.HexColor("#718096"),
              "walk": colors.HexColor("#C9861A"), "wait": colors.HexColor("#C53030")}
_TS = [("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
       ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
       ("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP")]


def _header(c: dict, ss) -> list:
    rev = f"Rev {c['revision']}" if c["revision"] else "Draft (not approved)"
    when = f"{pd.Timestamp(c['revision_date']):%d %b %Y}" if pd.notna(c["revision_date"]) else ""
    info = [["Document", c["doc_id"], "Revision", rev],
            ["Routing step", c["title"], "Effective", when],
            ["Operation", c["operation"], "Approved by", c["approved_by"]],
            ["Time study", c["study_id"], "Takt", f"{c['takt_sec']:.1f} s" if c["takt_sec"] else "–"]]
    t = Table(info, colWidths=[1.0 * inch, 4.2 * inch, 0.95 * inch, 2.6 * inch])
    t.setStyle(TableStyle([("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"), ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                           ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return [Paragraph(c["company"], ss["Normal"]), Paragraph(c["doc_type"], ss["Title"]), t, Spacer(1, 8)]


def _doc(c: dict, story_fn) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(letter), leftMargin=0.5 * inch, rightMargin=0.5 * inch, topMargin=0.45 * inch,
                            bottomMargin=0.45 * inch, title=f"{c['doc_type']} {c['doc_id']} rev {c['revision']}")
    ss = getSampleStyleSheet()
    doc.build(_header(c, ss) + story_fn(ss))
    return buf.getvalue()


def standard_work_sheet_pdf(c: dict) -> bytes:
    def body(ss):
        rows = [["#", "Element", "Type", "Value", "Std time (s)", "Key quality / safety point", "Std WIP"]]
        for r in c["elements"].itertuples():
            rows.append([r.step_no, Paragraph(r.description, ss["BodyText"]), r.type, r.value_add, f"{r.standard_sec:.1f}",
                         Paragraph(r.key_point or "", ss["BodyText"]), f"{r.std_wip:g}"])
        rows.append(["", "Total work content", "", "", f"{c['total_sec']:.1f}", "", ""])
        t = Table(rows, colWidths=[0.3 * inch, 3.3 * inch, 0.75 * inch, 1.0 * inch, 0.9 * inch, 3.2 * inch, 0.6 * inch], repeatRows=1)
        t.setStyle(TableStyle([*_TS, ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold")]))
        note = (f"Takt {c['takt_sec']:.1f} s: work content {c['total_sec']:.1f} s needs at least "
                f"{-(-c['total_sec'] // c['takt_sec']):.0f} station(s)." if c["takt_sec"] else "No takt: this step is not a balanced line.")
        return [t, Spacer(1, 8), Paragraph(note, ss["Normal"])]
    return _doc(c, body)


def work_instruction_pdf(c: dict) -> bytes:
    def body(ss):
        rows = [["Step", "What to do", "Photo / sketch", "Tools and materials", "Check"]]
        for r in c["elements"].itertuples():
            rows.append([str(r.step_no), Paragraph(r.description, ss["BodyText"]), "[ photo ]",
                         Paragraph(r.tools or "", ss["BodyText"]), Paragraph(r.key_point or "", ss["BodyText"])])
        t = Table(rows, colWidths=[0.45 * inch, 3.3 * inch, 1.3 * inch, 2.0 * inch, 2.9 * inch], repeatRows=1,
                  rowHeights=[None] + [0.5 * inch] * len(c["elements"]))
        t.setStyle(TableStyle([*_TS, ("TEXTCOLOR", (2, 1), (2, -1), colors.HexColor("#A0AEC0")), ("ALIGN", (2, 1), (2, -1), "CENTER")]))
        last = c["elements"]["key_point"].replace("", pd.NA).dropna()
        check = last.iloc[-1] if len(last) else "First piece against the approved sample"
        return [t, Spacer(1, 8), Paragraph(f"<b>Inspection checkpoint:</b> {check}", ss["Normal"]),
                Paragraph(f"<b>Change in this revision:</b> {c['change_note'] or '–'}", ss["Normal"])]
    return _doc(c, body)


def combination_sheet_pdf(c: dict) -> bytes:
    def body(ss):
        el = c["elements"]
        total = max(float(el["end_sec"].max() if len(el) else 0.0), c["takt_sec"] or 0.0, 1.0)
        w, row_h, left = 9.6 * inch, 14, 2.6 * inch
        h = row_h * (len(el) + 2) + 20
        d = Drawing(w, h)
        scale = (w - left - 10) / total
        for i, r in enumerate(el.itertuples()):
            y = h - 20 - (i + 1) * row_h
            d.add(String(2, y + 3, f"{r.step_no}. {r.description[:42]}", fontSize=7))
            d.add(Rect(left + r.start_sec * scale, y, max(r.standard_sec * scale, 0.5), row_h - 4,
                       fillColor=TYPE_COLOR.get(r.type, colors.grey), strokeColor=None))
        if c["takt_sec"]:
            x = left + c["takt_sec"] * scale
            d.add(Line(x, 10, x, h - 10, strokeColor=colors.red, strokeWidth=1.5))
            d.add(String(x + 2, h - 12, f"Takt {c['takt_sec']:.1f} s", fontSize=7, fillColor=colors.red))
        legend_x = left
        for k, col in TYPE_COLOR.items():
            d.add(Rect(legend_x, 2, 8, 6, fillColor=col, strokeColor=None))
            d.add(String(legend_x + 11, 2, k, fontSize=7))
            legend_x += 60
        rows = [["#", "Element", "Manual (s)", "Machine (s)", "Walk (s)", "Wait (s)"]]
        for r in el.itertuples():
            v = [f"{r.standard_sec:.1f}" if r.type == t else "" for t in ("manual", "machine", "walk", "wait")]
            rows.append([r.step_no, Paragraph(r.description, ss["BodyText"]), *v])
        t = Table(rows, colWidths=[0.3 * inch, 4.4 * inch, 1.0 * inch, 1.0 * inch, 1.0 * inch, 1.0 * inch], repeatRows=1)
        t.setStyle(TableStyle(_TS))
        return [d, Spacer(1, 8), t]
    return _doc(c, body)


PDF_BUILDERS = {"Standard work sheet": standard_work_sheet_pdf, "Work instruction": work_instruction_pdf,
                "Combination sheet": combination_sheet_pdf}
