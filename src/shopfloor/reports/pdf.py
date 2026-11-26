"""Landscape PDF exports:
- Schedule & Trade-Off Review Pack (`pdf_schedule_pack`)
- Tier 2 SQDCC Daily Huddle Board (`tier_board_pdf`)
- Printable Per-Work-Centre & Shift Dispatch Sheets (`dispatch_list_pdf`)
"""

from __future__ import annotations

import io

import pandas as pd
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from shopfloor.engine import PlanResult, fmt_money
from shopfloor.models import COMPLETED_STATUS

INK = colors.HexColor("#142026")
MUTED = colors.HexColor("#52606D")
NAVY = colors.HexColor("#1B3B5A")
GRID = colors.HexColor("#D9E2EC")
BG_RED = colors.HexColor("#FADBD8")
BG_AMBER = colors.HexColor("#FCF3CF")
BG_GREEN = colors.HexColor("#D5F5E3")
BG_BLUE = colors.HexColor("#D6EAF8")

ss = getSampleStyleSheet()
H1 = ParagraphStyle("sf_h1", parent=ss["Heading1"], fontName="Helvetica-Bold", fontSize=17, textColor=INK, spaceAfter=3)
H2 = ParagraphStyle("sf_h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=12, textColor=NAVY, spaceBefore=8, spaceAfter=4)
BODY = ParagraphStyle("sf_body", parent=ss["BodyText"], fontName="Helvetica", fontSize=8.5, leading=11, textColor=INK)
SUB = ParagraphStyle("sf_sub", parent=BODY, fontSize=8, textColor=MUTED)
CELL = ParagraphStyle("sf_cell", parent=BODY, fontSize=7.4, leading=9.4)


def _fmt_d(v) -> str:
    if v is None or pd.isna(v):
        return "–"
    return pd.Timestamp(v).strftime("%d %b")


def _styled_table(rows: list[list], widths: list[float], bg_cells: dict[tuple[int, int], colors.Color] | None = None) -> Table:
    t = Table(rows, colWidths=[w * inch for w in widths], repeatRows=1)
    cmds = [
        ("FONT", (0, 0), (-1, -1), "Helvetica", 7.4),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.4),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.35, GRID),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for (r_i, c_i), col in (bg_cells or {}).items():
        cmds.append(("BACKGROUND", (c_i, r_i), (c_i, r_i), col))
    t.setStyle(TableStyle(cmds))
    return t


def _kpi_strip(items: list[tuple[str, str]]) -> Table:
    cells = [[Paragraph(f"<font size=7.5 color='#52606D'>{k}</font><br/><font size=13><b>{v}</b></font>", BODY) for k, v in items]]
    t = Table(cells, colWidths=[10.0 * inch / len(items)] * len(items))
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.6, GRID), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return t


def _wc_chart(r: PlanResult) -> Drawing:
    lb = r.levelling.line_balance
    d = Drawing(9.8 * inch, 2.0 * inch)
    if lb.empty:
        return d
    bc = VerticalBarChart()
    bc.x, bc.y, bc.width, bc.height = 42, 24, int(9.0 * inch), int(1.55 * inch)
    bc.data = [
        [float(x) for x in lb["inhouse_4wk"]],
        [float(x) for x in lb["cap_4wk"]],
    ]
    bc.categoryAxis.categoryNames = [str(x) for x in lb["wc_id"]]
    bc.categoryAxis.labels.fontSize = 7.5
    bc.valueAxis.valueMin = 0
    bc.valueAxis.labels.fontSize = 7.5
    bc.valueAxis.gridStrokeColor = GRID
    bc.valueAxis.visibleGrid = True
    bc.bars[0].fillColor = colors.HexColor("#2B6CB0")
    bc.bars[1].fillColor = colors.HexColor("#CBD5E0")
    d.add(bc)
    return d


def pdf_schedule_pack(r: PlanResult) -> bytes:
    """Multi-page landscape Production Schedule, Levelling & Trade-off Review Pack."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(letter),
        leftMargin=0.5 * inch,
        rightMargin=0.5 * inch,
        topMargin=0.45 * inch,
        bottomMargin=0.45 * inch,
        title=f"ShopFloor Planner - {r.settings.company}",
        author="ShopFloor Planner",
    )
    s, S, cur = r.settings, r.summary(), r.settings.currency
    story = []

    story.append(Paragraph(f"Production Schedule & Capacity Review — {s.company}", H1))
    story.append(Paragraph(f"As of {s.as_of_date:%d %b %Y} · Scenario: <b>{r.scenario.name}</b> · Dispatch: {r.scenario.dispatch_rule}", SUB))
    story.append(Spacer(1, 6))
    story.append(
        _kpi_strip(
            [
                ("On-Time Delivery", f"{S['otd_pct']:.1f}% ({S['orders_on_time']}/{S['active_orders']})"),
                ("Late / Overflow", f"{S['orders_late']} ({S['orders_beyond_horizon']} overflow)"),
                ("Penalty Exposure", fmt_money(S["penalty_exposure"], cur)),
                ("Peak Bottleneck Util", f"{S['peak_util_pct']:.0f}%"),
                ("Line Balance Eff.", f"{S['balance_efficiency_pct']:.0f}%"),
                ("Scenario Extra Cost", fmt_money(S["incremental_cost"], cur)),
            ]
        )
    )
    story.append(Paragraph("4-Week Scheduled Hours vs Effective Capacity by Work Centre (Blue = Scheduled, Grey = Capacity)", H2))
    story.append(_wc_chart(r))

    story.append(Paragraph("Interactive Levelling & Trade-Off Strategy Comparison", H2))
    tm = r.levelling.tradeoff_matrix
    if not tm.empty:
        t_rows = [["Strategy", "OTD %", "Late", "Peak Util", "Setup (h)", "OT (h)", f"Extra Cost ({cur})", f"Net Benefit ({cur})", "Tag"]]
        fills = {}
        for idx, tr in enumerate(tm.itertuples(), start=1):
            t_rows.append([
                Paragraph(tr.option, CELL),
                f"{tr.otd_pct:.1f}%",
                str(tr.late_orders),
                f"{tr.peak_util_pct:.0f}%",
                f"{tr.setup_hours:.1f}",
                f"{tr.overtime_hours:.1f}",
                f"{tr.incremental_cost:,.0f}",
                f"{tr.net_benefit:+,.0f}",
                Paragraph(tr.recommendation_tag, CELL),
            ])
            if "Best" in tr.recommendation_tag or "Highest" in tr.recommendation_tag:
                fills[(idx, 8)] = BG_GREEN
        story.append(_styled_table(t_rows, [2.3, 0.7, 0.65, 0.75, 0.75, 0.65, 0.95, 1.1, 1.9], fills))

    story.append(PageBreak())
    story.append(Paragraph("Master Make-to-Order Production Schedule", H2))
    act = r.schedule.orders[r.schedule.orders["status"] != COMPLETED_STATUS]
    o_rows = [["Order", "Customer", "Family / Colour", "Pri", "Gate", "Start", "Finish", "Due", "Slack", "Status", "Bottleneck / Gate"]]
    o_fills = {}
    for idx, o in enumerate(act.itertuples(), start=1):
        fin_txt = "Overflow" if o.schedule_status == "Beyond horizon" else _fmt_d(o.scheduled_finish)
        o_rows.append([
            o.order_id,
            Paragraph(o.customer[:24], CELL),
            Paragraph(f"{o.product_family} ({o.colour_group})", CELL),
            str(o.priority),
            o.ctb_status,
            _fmt_d(o.scheduled_start),
            fin_txt,
            _fmt_d(o.due_date),
            f"{o.slack_days:+d}d",
            o.schedule_status,
            Paragraph((o.bottleneck_wc if o.bottleneck_wc != "None" else o.gating_factor)[:32], CELL),
        ])
        if o.schedule_status in ("Late", "Beyond horizon"):
            o_fills[(idx, 9)] = BG_RED
        elif "risk" in o.schedule_status:
            o_fills[(idx, 9)] = BG_AMBER
        else:
            o_fills[(idx, 9)] = BG_GREEN
    story.append(_styled_table(o_rows, [0.7, 1.45, 1.65, 0.35, 0.95, 0.6, 0.6, 0.6, 0.55, 0.95, 1.55], o_fills))

    story.append(Spacer(1, 8))
    story.append(Paragraph("Top Priority Schedule & Shop-Floor Alerts", H2))
    al = r.alerts.head(10)
    if not al.empty:
        a_rows = [["Severity", "Area", "Ref", "Issue", "Recommended Action", "Owner"]]
        a_fills = {}
        for idx, a in enumerate(al.itertuples(), start=1):
            a_rows.append([
                a.severity,
                a.area,
                a.reference,
                Paragraph(a.message, CELL),
                Paragraph(a.suggested_action, CELL),
                Paragraph(a.owner, CELL),
            ])
            a_fills[(idx, 0)] = BG_RED if a.severity == "Critical" else (BG_AMBER if a.severity == "Warning" else BG_GREEN)
        story.append(_styled_table(a_rows, [0.7, 0.85, 0.8, 3.35, 3.1, 1.15], a_fills))

    doc.build(story)
    return buf.getvalue()


def tier_board_pdf(r: PlanResult) -> bytes:
    """Single-page landscape Tier 2 Daily SQDCC Shop-Floor Huddle Board PDF."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(letter),
        leftMargin=0.45 * inch,
        rightMargin=0.45 * inch,
        topMargin=0.4 * inch,
        bottomMargin=0.4 * inch,
        title=f"Tier 2 SQDCC Board - {r.settings.company}",
        author="ShopFloor Planner",
    )
    s = r.settings
    ops = r.shop_ops
    story = [
        Paragraph(f"Tier 2 Daily SQDCC Shop-Floor Board — {s.company}", H1),
        Paragraph(f"Date: {ops.today:%A %d %b %Y} · Intra-Shift Snapshot ({s.shop_now_hour:.0f}:00)", SUB),
        Spacer(1, 6),
    ]

    sq_rows = [["Pillar", "KPI Metric", "Actual", "Target", "Status", "Shift Highlight / Escalation"]]
    sq_fills = {}
    for idx, row in enumerate(ops.sqdcc_board.itertuples(), start=1):
        sq_rows.append([row.pillar, row.metric, row.actual, row.target, row.status, Paragraph(row.highlight, CELL)])
        sq_fills[(idx, 4)] = BG_GREEN if row.status == "Green" else (BG_AMBER if row.status == "Amber" else BG_RED)
    story.append(_styled_table(sq_rows, [1.05, 2.0, 1.45, 1.45, 0.7, 3.35], sq_fills))

    story.append(Paragraph("Today's Work Centre Execution & Staffing", H2))
    if not ops.today_wc.empty:
        w_rows = [["WC", "Work Centre", "Active Orders", "Planned (h)", "Earned (h)", "Attainment", "Crew (Here/Req)", "Downtime", "Primary Reason"]]
        w_fills = {}
        for idx, w in enumerate(ops.today_wc.itertuples(), start=1):
            w_rows.append([
                w.wc_id,
                Paragraph(w.work_center, CELL),
                Paragraph(w.orders_active, CELL),
                f"{w.planned_hours:.1f}",
                f"{w.earned_hours:.1f}",
                f"{w.attainment_pct:.0f}%",
                f"{int(w.people_assigned)}/{int(w.people_needed)}",
                f"{w.downtime_min:.0f}m",
                Paragraph(w.downtime_reason or "–", CELL),
            ])
            w_fills[(idx, 5)] = BG_GREEN if w.status == "Green" else (BG_AMBER if w.status == "Amber" else BG_RED)
        story.append(_styled_table(w_rows, [0.55, 1.75, 1.35, 0.75, 0.75, 0.75, 0.95, 0.65, 2.5], w_fills))

    story.append(Paragraph("Active Tier 1 / Tier 2 Countermeasures", H2))
    if not ops.countermeasures.empty:
        cm_rows = [["ID", "Pillar", "WC", "Issue", "Countermeasure", "Owner", "Due", "Status"]]
        for c in ops.countermeasures.itertuples():
            cm_rows.append([
                c.cm_id,
                c.tier,
                c.wc_id,
                Paragraph(c.issue, CELL),
                Paragraph(c.countermeasure, CELL),
                c.owner,
                _fmt_d(c.due_date),
                c.status,
            ])
        story.append(_styled_table(cm_rows, [0.55, 0.7, 0.55, 2.55, 2.95, 1.25, 0.65, 0.8]))

    doc.build(story)
    return buf.getvalue()


def dispatch_list_pdf(r: PlanResult) -> bytes:
    """Printable Work-Centre & Shift Dispatch Sheets (one page per Work Centre, in exact run sequence)."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(letter),
        leftMargin=0.45 * inch,
        rightMargin=0.45 * inch,
        topMargin=0.4 * inch,
        bottomMargin=0.4 * inch,
        title=f"Shop Dispatch Sheets - {r.settings.company}",
        author="ShopFloor Planner",
    )
    s = r.settings
    dl = r.dispatch_list
    story = []

    if dl is None or dl.empty:
        story.append(Paragraph(f"Shift Dispatch Sheets — {s.company}", H1))
        story.append(Paragraph("No operations scheduled in dispatch window.", BODY))
        doc.build(story)
        return buf.getvalue()

    wcs = list(dl["wc_id"].unique())
    for i, wc_id in enumerate(wcs):
        if i > 0:
            story.append(PageBreak())
        sub = dl[dl["wc_id"] == wc_id]
        wc_name = str(sub.iloc[0]["work_center"])
        story.append(Paragraph(f"Shop Dispatch List — {wc_id}: {wc_name}", H1))
        story.append(
            Paragraph(
                f"Issued: {s.as_of_date:%A %d %b %Y} · Scenario: <b>{r.scenario.name}</b> · "
                "Run jobs strictly in Shift &amp; Seq # order below.",
                SUB,
            )
        )
        story.append(Spacer(1, 6))

        rows = [["Date", "Shift", "Seq", "Order", "Item / Sub-Assy", "Customer", "Operation", "Colour / Setup", "Setup (h)", "Run (h)", "Lock", "Due"]]
        fills = {}
        for idx, d in enumerate(sub.itertuples(), start=1):
            rows.append([
                _fmt_d(d.date),
                d.shift,
                str(d.run_seq),
                d.order_id,
                Paragraph(str(d.work_item)[:18], CELL),
                Paragraph(str(d.customer)[:20], CELL),
                Paragraph(str(d.operation)[:34], CELL),
                Paragraph(str(d.colour_group)[:16], CELL),
                f"{d.setup_hours:.1f}",
                f"{d.run_hours:.1f}",
                d.lock_state,
                _fmt_d(d.due_date),
            ])
            if d.lock_state in ("Pinned", "Frozen"):
                fills[(idx, 10)] = BG_BLUE
        story.append(_styled_table(rows, [0.6, 0.72, 0.38, 0.68, 1.15, 1.35, 2.25, 1.0, 0.55, 0.52, 0.55, 0.55], fills))

    doc.build(story)
    return buf.getvalue()
