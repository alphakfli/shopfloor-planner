"""Customer order confirmation as a one-page PDF (requested and promised date per line, split shipments line by line)."""

from __future__ import annotations

import io

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from shopfloor.models import Dataset
from shopfloor.order_promise import _d, customer_row

NAVY = colors.HexColor("#1B3B5A")
GRID = colors.HexColor("#D9E2EC")


def _day(v) -> str:
    d = _d(v)
    return f"{d:%a %d %b %Y}" if d else ""


def confirmation_pdf(data: Dataset, header: dict, lines: pd.DataFrame, revised: bool = False, reasons: str = "") -> bytes:
    c = customer_row(data, str(header.get("customer_id", "")))
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=0.7 * inch, rightMargin=0.7 * inch, topMargin=0.7 * inch,
                            bottomMargin=0.7 * inch, title=f"Order confirmation {header['order_id']}")
    ss = getSampleStyleSheet()
    title = "Revised order confirmation" if revised else "Order confirmation"
    story = [Paragraph(data.settings.company, ss["Normal"]), Spacer(1, 6), Paragraph(title, ss["Title"]), Spacer(1, 6)]
    info = [["Order", header["order_id"], "Customer", c["name"]],
            ["Your PO", str(header.get("po_number", "")), "Ship to", str(header.get("ship_to", "") or c["default_ship_to"])],
            ["Order date", _day(header.get("order_date")), "Issued", _day(data.settings.as_of_date)]]
    t = Table(info, colWidths=[0.9 * inch, 2.1 * inch, 0.9 * inch, 3.1 * inch])
    t.setStyle(TableStyle([("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"), ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                           ("FONTSIZE", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story += [t, Spacer(1, 12)]
    if revised:
        story += [Paragraph("The delivery date of one or more lines has changed" + (f" ({reasons.lower()})." if reasons else ".")
                            + " The dates below replace the earlier confirmation.", ss["Normal"]), Spacer(1, 8)]
    rows = [["Line", "Item", "Description", "Qty", "Requested", "Promised", "Note"]]
    for r in lines.itertuples():
        rows.append([str(int(r.line_no)), r.item_id, Paragraph(str(r.description), ss["BodyText"]), f"{r.qty:g} {r.uom}",
                     _day(r.requested_date or header.get("requested_date")), _day(r.promise_date),
                     Paragraph(str(r.notes) if str(r.notes).startswith("Split") else "", ss["BodyText"])])
    lt = Table(rows, colWidths=[0.4 * inch, 1.15 * inch, 2.0 * inch, 0.65 * inch, 1.0 * inch, 1.0 * inch, 0.9 * inch], repeatRows=1)
    lt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                            ("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [lt, Spacer(1, 14), Paragraph("Please tell us within two working days if anything does not match your order.", ss["Normal"])]
    doc.build(story)
    return buf.getvalue()
