"""Generate a publication-grade PDF of the Step-by-Step Production Planning Guide."""

from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
OUT_PDF = ROOT / "docs" / "ShopFloor_Planner_Step_by_Step_Guide.pdf"

NAVY = colors.HexColor("#1B3B5A")
BLUE = colors.HexColor("#2B6CB0")
GREEN = colors.HexColor("#1E8449")
INK = colors.HexColor("#142026")
MUTED = colors.HexColor("#52606D")
FORMULA_BG = colors.HexColor("#F1F5F9")
FORMULA_BORDER = colors.HexColor("#94A3B8")
SCEN_BG = colors.HexColor("#F0FDF4")
SCEN_BORDER = colors.HexColor("#1E8449")
GRID = colors.HexColor("#CBD5E1")

ss = getSampleStyleSheet()
TITLE = ParagraphStyle(
    "g_title", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=20, leading=24,
    textColor=colors.white, alignment=0, spaceAfter=4,
)
SUBTITLE = ParagraphStyle(
    "g_sub", parent=ss["Normal"], fontName="Helvetica", fontSize=10, leading=13.5,
    textColor=colors.HexColor("#D9E2EC"),
)
STEP_H = ParagraphStyle(
    "g_step", parent=ss["Heading1"], fontName="Helvetica-Bold", fontSize=13.5, leading=17,
    textColor=NAVY, spaceBefore=12, spaceAfter=4,
)
SEC_H = ParagraphStyle(
    "g_sec", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=9.5, leading=12,
    textColor=BLUE, spaceBefore=5, spaceAfter=2,
)
BODY = ParagraphStyle(
    "g_body", parent=ss["BodyText"], fontName="Helvetica", fontSize=9.2, leading=13,
    textColor=INK, spaceAfter=4,
)
FORMULA = ParagraphStyle(
    "g_formula", parent=BODY, fontName="Courier-Bold", fontSize=8.3, leading=11.8,
    textColor=NAVY, spaceAfter=0,
)
SCEN = ParagraphStyle(
    "g_scen", parent=BODY, fontName="Helvetica", fontSize=8.9, leading=12.5,
    textColor=INK, spaceAfter=2,
)
CELL = ParagraphStyle("g_cell", parent=BODY, fontName="Helvetica", fontSize=7.8, leading=10, spaceAfter=0)


def _banner() -> Table:
    content = [
        [
            Paragraph("ShopFloor Planner — Step-by-Step Production Planning Guide", TITLE),
        ],
        [
            Paragraph(
                "Concepts, Key Calculations & Hands-On Make-to-Order Scenarios  |  "
                "Sample Plant: Northstar Custom Signs &amp; Graphics (Snapshot: Mon 23 Nov 2026)",
                SUBTITLE,
            ),
        ],
    ]
    t = Table(content, colWidths=[7.1 * inch])
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), NAVY),
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                ("TOPPADDING", (0, 0), (0, 0), 12),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 12),
            ]
        )
    )
    return t


def _formula_box(lines: list[str]) -> Table:
    txt = "<br/>".join(lines)
    t = Table([[Paragraph(txt, FORMULA)]], colWidths=[7.1 * inch])
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), FORMULA_BG),
                ("LINEBEFORE", (0, 0), (0, -1), 3, BLUE),
                ("BOX", (0, 0), (-1, -1), 0.4, FORMULA_BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return t


def _scenario_box(title: str, bullets: list[str]) -> Table:
    rows = [[Paragraph(f"<b>{title}</b>", ParagraphStyle("st", parent=SCEN, textColor=GREEN, fontSize=9.3))]]
    for b in bullets:
        rows.append([Paragraph(f"&bull; {b}", SCEN)])
    t = Table(rows, colWidths=[7.1 * inch])
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), SCEN_BG),
                ("LINEBEFORE", (0, 0), (0, -1), 3.5, SCEN_BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (0, 0), 6),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 6),
                ("TOPPADDING", (0, 1), (-1, -1), 1.5),
                ("BOTTOMPADDING", (0, 0), (-1, -2), 1.5),
            ]
        )
    )
    return t


def _step_block(title: str, where: str, concept: str, formulas: list[str], scenarios: list[tuple[str, list[str]]]) -> list:
    items: list = [
        Paragraph(title, STEP_H),
        HRFlowable(width="100%", thickness=0.6, color=GRID, spaceAfter=4),
        Paragraph(f"<b>Where in the App:</b> {where}", BODY),
        Paragraph("Operational Concept", SEC_H),
        Paragraph(concept, BODY),
        Paragraph("Key Formulas &amp; Calculations", SEC_H),
        _formula_box(formulas),
        Spacer(1, 5),
    ]
    for s_title, s_bullets in scenarios:
        items.append(KeepTogether([_scenario_box(s_title, s_bullets), Spacer(1, 4)]))
    return items


def _footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(MUTED)
    canvas.drawString(0.7 * inch, 0.42 * inch, "ShopFloor Planner — Make-to-Order Production Planning Guide (MIT Open Source)")
    canvas.drawRightString(7.8 * inch, 0.42 * inch, f"Page {doc.page}")
    canvas.restoreState()


def build_pdf(target: Path = OUT_PDF) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(target),
        pagesize=letter,
        leftMargin=0.7 * inch,
        rightMargin=0.7 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.65 * inch,
        title="ShopFloor Planner - Step-by-Step Production Planning Guide",
        author="ShopFloor Planner",
        pageCompression=0,
    )
    story: list = [_banner(), Spacer(1, 8)]

    story.append(
        Paragraph(
            "This manual walks through <b>ShopFloor Planner</b> as a complete daily and weekly closed-loop "
            "planning workflow for <b>Production Managers</b>, <b>Production Supervisors</b>, and "
            "<b>Senior Production Schedulers</b>. All scenario numbers match the built-in fictional company, "
            "<b>Northstar Custom Signs &amp; Graphics</b>.",
            BODY,
        )
    )

    # Step 0
    story.extend(
        _step_block(
            "Step 0: Launch & Baseline Control Tower Triage",
            "Double-click <b>run_planner.bat</b> &rarr; Sidebar <b>1. Data Source = Sample company</b> &rarr; "
            "click <b>Base</b> under <b>2. Levelling &amp; Balancing</b> &rarr; inspect <b>Top 6 KPI Strip</b> &amp; <b>Overview</b> tab.",
            "Before altering job sequences or authorizing overtime, establish a frozen baseline snapshot. In make-to-order (MTO) "
            "plants, late orders carry two separate risks: <b>Revenue at Risk</b> (delayed shipment/billing) and "
            "<b>Liquidated-Damage Penalties</b> (crane re-booking, store-opening delay clauses, municipal transit fines). "
            "Separating material-gated delays from shop-capacity queues prevents paying overtime on jobs awaiting parts.",
            [
                "On-Time Delivery (OTD %) = (Active Orders with Scheduled_Finish <= Due_Date) / Active_Orders * 100",
                "Order Lateness (days)    = max(0, Scheduled_Finish - Due_Date)",
                "Penalty Exposure ($)     = SUM[ max(0, Scheduled_Finish_o - Due_Date_o) * Penalty_per_Day_o ]",
            ],
            [
                (
                    "Scenario 0A — Baseline Health Check",
                    [
                        "Click <b>Base</b> in the sidebar and read the six headline KPIs on <b>Overview</b>.",
                        "<b>Baseline metrics:</b> OTD = <b>50.0%</b> (8 of 16 active jobs on time; 8 late totaling <b>52 late order-days</b>), "
                        "Penalty exposure = <b>$31,650</b> across $277,400 of late revenue, Peak bottleneck load = <b>100%</b> at "
                        "<b>WC-03 Metal Forming &amp; Welding</b>, and <b>10 Critical alerts</b>.",
                        "The blue <b>Trade-Off Advisor</b> banner immediately highlights that $0 Lean levers can recover <b>$18,450</b> "
                        "in penalties and lift OTD to <b>68.8%</b> before spending any budget.",
                    ],
                )
            ],
        )
    )

    # Step 1
    story.extend(
        _step_block(
            "Step 1: Daily Tier 1 / Tier 2 Shop-Floor Execution (SQDCC)",
            "Open the <b>Daily Shop Floor (SQDCC)</b> tab.",
            "Morning Tier 1 (cell) and Tier 2 (plant) huddles track <b>SQDCC</b> (Safety, Quality, Delivery, Cost, Cash). "
            "Measuring <b>Intra-Shift Schedule Attainment</b> mid-shift (at 12:00, 75% through the 06:00-14:00 day shift) "
            "lets the Production Supervisor intervene immediately rather than discovering a missed handoff the next day.",
            [
                "Intra-Shift Attainment %     = (Earned_Std_Hours / Planned_Std_Hours_to_Now) * 100",
                "Direct Labour Productivity % = (Earned_Std_Hours / Actual_Clocked_Hours) * 100",
                "First-Pass Yield (FPY %)     = (Units_Passed_First_Time / Units_Inspected) * 100",
            ],
            [
                (
                    "Scenario 1A — Mid-Shift Welding Drag & Safety Tag-Out",
                    [
                        "<b>Safety (Amber):</b> 142 days recordable-free, but <b>1 open hazard today</b> (SF-04 at WC-04 Powder Booth: "
                        "worn overhead conveyor hook latch under heavy pylon cabinet load).",
                        "<b>Delivery (Amber — 94.8% vs 95.0% target):</b> <b>WC-03 Metal Forming &amp; Welding</b> is at <b>82.4% attainment</b> "
                        "(7.5h earned vs 9.1h planned) and <b>62.5% productivity</b> due to 35m argon manifold downtime plus running 1 welder short (2/3).",
                        "<b>Quality (Amber — 96.2% vs 97.0% target):</b> 4 open CAPAs (Espresso vinyl dE drift at WC-05; weld undercut at WC-03).",
                        "<b>Action:</b> Update countermeasure <b>CM-04</b> inline (replace 24 hooks before Afternoon shift) and export "
                        "<b>Tier 2 SQDCC Daily Board (.pdf)</b> from <b>Data &amp; Exports</b>.",
                    ],
                )
            ],
        )
    )

    # Step 2
    story.extend(
        _step_block(
            "Step 2: Job Release Gate & Multi-Level BOM / MRP Verification",
            "Open <b>BOM, MRP &amp; Long-Lead</b> and check the <b>Gate</b> column on <b>Master Schedule &amp; Gantt</b>.",
            "Releasing incomplete jobs onto the shop floor causes WIP congestion—aluminum gets cut and occupies racks only to "
            "stall at Electrical Assembly awaiting LED drivers or unapproved customer proofs. The <b>Job Release Gate</b> "
            "enforces two prerequisites: (1) <b>Design/artwork approval</b> and (2) <b>3-level BOM Clear-to-Build</b>, netting "
            "Make sub-assembly stock first and allocating <b>pegged customer POs</b> ahead of shared stock.",
            [
                "Net_Make_Qty     = max(0, Parent_Qty - SubAssembly_OnHand)",
                "Child_Gross_Qty  = Net_Make_Qty * Qty_Per * (1 + Scrap_Pct / 100)",
                "Effective_PO_Dt  = (AsOf + PastDue_Arrival_Days) if Promised < AsOf else (Promised + Supplier_Delay)",
                "Release_Gate_Dt  = max(AsOf, max_BOM(Component_Ready_Dt), Design_Ready_Dt_if_Unapproved)",
            ],
            [
                (
                    "Scenario 2A — Holding Unapproved Proof (CO-2411) vs. Long-Lead LCD Gate (CO-2405)",
                    [
                        "Select <b>CO-2405 (Silverline Regional Rail)</b>: needs 4 digital totems ($18,461 rolled material). Level 1 "
                        "SUB-TOT-CHASS nets 1 unit from stock and explodes 3 units to sheet metal, while <b>BUY-LCD-55HB</b> (35d LT) "
                        "is gated by pegged <b>PO-8804</b> arriving <b>2026-12-04</b> (<i>Material delay</i>).",
                        "Select <b>CO-2411 (Redwood Financial Plaza)</b>: flagged <b>Design hold</b> because <i>design_approved = False</i> "
                        "(proof expected Nov 28) plus LCD PO-8805 arriving Dec 5 — blocking premature laser cutting.",
                        "In <b>PO Exception Messages</b>, <b>PO-8806</b> (BUY-LED-MOD, promised Nov 20) is flagged <i>Past due — expedite immediately</i>, "
                        "while unneeded <b>PO-8817</b> ($8,325 extrusions) is flagged <i>Excess / push out or cancel</i>.",
                    ],
                )
            ],
        )
    )

    # Step 3
    story.extend(
        _step_block(
            "Step 3: Finite-Capacity Scheduling & Dispatch Sequencing",
            "Sidebar <b>2. Levelling &amp; Balancing &rarr; Dispatch sequence rule</b> &amp; <b>Master Schedule &amp; Gantt</b>.",
            "Finite-capacity scheduling loads each routing step (seq 10 &rarr; 80) into daily machine and shift-crew buckets "
            "across 40 working days (8 weeks). When a day's hours fill up, remaining work spills to the next working day, "
            "revealing true queue waits and identifying the exact bottleneck work centre per order.",
            [
                "Daily_Reg_Cap(w,d) = Machines * Shifts * Hrs_Shift * (Eff% / 100) * min(1, Crew / Min_Crew) * Cal(w,d)",
                "Step_Req_Hours     = Setup_Hours * Campaign_Multiplier + (Run_Hours_per_Unit * Order_Qty)",
                "Critical_Ratio(CR) = ((Due_Date - Earliest_Start) * 5/7) / Est_Routing_Workdays",
            ],
            [
                (
                    "Scenario 3A — Priority Dispatch vs. Colour Campaign Dispatch",
                    [
                        "On <b>Master Schedule &amp; Gantt</b>, switch to <b>By Work Centre (Campaign View)</b> and change "
                        "<b>Dispatch sequence rule</b> from <i>Priority then Due Date</i> to <i>Setup / Colour Campaign</i>.",
                        "Matching Midnight Navy, Forest Green, and Transit Slate bars cluster together at WC-04 Powder Booth &amp; WC-05 UV Print: "
                        "setup hours drop (176.3h &rarr; 171.3h), <b>OTD jumps from 50.0% to 62.5%</b>, late days drop from 52 to 25, "
                        "and penalty exposure falls by <b>$13,650</b> at <b>$0 extra cost</b>.",
                    ],
                )
            ],
        )
    )

    # Step 4
    story.extend(
        _step_block(
            "Step 4: Heijunka Load Levelling & Campaign Batching ($0 Planning Levers)",
            "Sidebar checkboxes <b>Level flexible slack jobs ($0)</b> + <b>Batch colour / setup campaigns ($0)</b>; "
            "<b>Levelling &amp; Trade-offs</b> sub-tabs 1 &amp; 2.",
            "<b>Heijunka Slack Levelling</b> holds back non-urgent Priority 3+ jobs that have >= 7 workdays of slack so they "
            "stop clogging Weeks 1-2 ahead of urgent Priority 1-2 jobs. <b>Campaign Batching</b> sequences same-colour / "
            "same-media runs consecutively to cut powder-booth wash and print-media changeover hours by <b>65%</b>.",
            [
                "Safe_Deferral_Workdays = min(8, floor(0.60 * (Raw_Slack_Workdays - 5)))   [keeps >= 5d safety buffer]",
                "Campaign_Setup_Saved   = Unbatched_Setup * ((N - 1) / N) * 0.65",
            ],
            [
                (
                    "Scenario 4A — Deferring 4 High-Slack Orders Out of Weeks 1-2",
                    [
                        "Inspect <b>1. Load Levelling Candidates</b>, then tick <b>Level flexible slack jobs ($0)</b>.",
                        "Four early-released Priority 3 orders shift cleanly into Weeks 3-4 while staying 100% On Time: "
                        "<b>CO-2408</b> (24d slack &rarr; +10d, 89.6h), <b>CO-2412</b> (20d slack &rarr; +9d, 108.5h), "
                        "<b>CO-2413</b> (19d slack &rarr; +8d, 110.2h), and <b>CO-2406</b> (17d slack &rarr; +7d, 138.4h).",
                        "Shifting <b>446.7 routing hours</b> out of peak slots cuts total late days from 52 to 41 (<b>+$7,350</b> saved at $0).",
                    ],
                )
            ],
        )
    )

    # Step 5
    story.extend(
        _step_block(
            "Step 5: Workforce Line Balancing & Cross-Training ($0 Shop-Floor Lever)",
            "<b>Workforce &amp; ERP Hygiene</b> tab + <b>Levelling &amp; Trade-offs &rarr; 3. Cross-Trained Crew Moves</b>; "
            "click sidebar <b>$0 Lean</b> button.",
            "Machine capacity is throttled when a shift lacks certified operators. Using the <b>0-4 Competency Matrix</b>, "
            "the planner (1) immediately transfers Level 3+ cross-trained operators on the same shift to short/bottleneck cells, "
            "and (2) prioritizes 12-hour certification checks for Level 2 (Assisted) trainees in short cells.",
            [
                "Line_Balance_Efficiency % = (Mean_4Wk_WC_Utilization % / Peak_Bottleneck_4Wk_Utilization %) * 100",
                "Shift_Transfer_Gain       = 8 h/shift * 5 days * 0.88 = 35.2 effective std hrs/week",
            ],
            [
                (
                    "Scenario 5A — Reassigning OP-05 to Afternoon Welding + Applying '$0 Lean' Preset",
                    [
                        "Afternoon <b>WC-03 Welding</b> has 2 of 3 required welders. Transferring certified welder <b>OP-05 Devon Brooks</b> "
                        "(Afternoon WC-02 CNC, Skill Level 3 in WC-03) adds <b>+35.2h/week</b> of welding capacity at $0 overtime cost.",
                        "Click the <b>$0 Lean</b> preset button (Slack Levelling + Campaign Batching + Crew Rebalance combined): "
                        "<b>OTD jumps +18.8%</b> (50.0% &rarr; <b>68.8%</b>, 11/16 on time), late days drop <b>63%</b> (52d &rarr; 19d), "
                        "Line Balance Efficiency rises (56.1% &rarr; <b>63.3%</b>), and penalty exposure drops by <b>$18,450</b> for <b>$0</b>!",
                        "For permanent 30-day bench strength, certify <b>OP-15 Lucas Peltier</b> (WC-03 Afternoon) and <b>OP-19 Gavin Fraser</b> "
                        "(WC-06 Afternoon) from Level 2 &rarr; Level 3 (12h training each).",
                    ],
                )
            ],
        )
    )

    story.append(PageBreak())

    # Step 6
    story.extend(
        _step_block(
            "Step 6: Paid Trade-Off Frontier & Supplier Risk What-Ifs",
            "<b>Levelling &amp; Trade-offs</b> (Trade-Off Frontier &amp; 7-Option Matrix) + Sidebar <b>3. Paid Trade-Off Levers</b> "
            "&amp; <b>4. Supply Risk What-If</b>.",
            "Once $0 Lean levers are applied, remaining late orders stem from hard physical capacity limits or long-lead PO dates. "
            "The <b>7-Option Trade-Off Matrix</b> evaluates Overtime (1.5x), Subcontracting, and Air-Freight PO Expediting "
            "directly against contractual penalties avoided so leadership can pick the optimal point on the Cost-vs-OTD frontier.",
            [
                "Incremental_Spend = Sum(OT_Hrs * OT_Rate) + Sum(Sub_Hrs * max(0, Sub_Rate - 0.5*Int_Rate)) + Sum(PO_Expedite_Fees)",
                "Net_Benefit ($)   = (Baseline_Penalty_Exposure - Scenario_Penalty_Exposure) - Incremental_Spend",
            ],
            [
                (
                    "Scenario 6A & 6B — Executive Trade-Off Choice & Supplier Slip Stress Test",
                    [
                        "Click <b>Recover</b> in the sidebar to activate Full Recovery (CR dispatch + Lean + 75% OT + Subcontract + Expedite POs): "
                        "<b>OTD reaches 93.8%</b> (15 of 16 orders on time; only 3 late days left), spending $28,760 to avoid $30,000 in "
                        "penalties (still <b>+$1,240 net positive</b> while protecting customer relationships!).",
                        "<b>Supplier Slip What-If:</b> Reset to <b>Base</b>, select <b>SUP-07 Solstice Outdoor Displays</b> under "
                        "<i>4. Supply Risk What-If</i>, and slide to <b>+10 days</b>: penalty exposure rises <b>+$3,750</b> ($31,650 &rarr; $35,400), "
                        "quantifying the exact business case for dual-sourcing outdoor LCD modules.",
                    ],
                )
            ],
        )
    )

    # Summary table of the 7 strategies
    strat_rows = [
        ["Strategy Option", "OTD %", "Late Jobs", "Late Days", "Extra Spend", "Penalties Saved", "Net Gain", "Tag"],
        ["0. Base Schedule (As-Is)", "50.0%", "8", "52", "$0", "$0", "$0", "Baseline"],
        ["1. Level Slack Jobs ($0)", "50.0%", "8", "41", "$0", "$7,350", "+$7,350", "Single lever"],
        ["2. Campaign Colour Batching ($0)", "62.5%", "6", "25", "$0", "$13,650", "+$13,650", "Single lever"],
        ["3. Rebalance Cross-Trained Crew ($0)", "50.0%", "8", "42", "$0", "$5,300", "+$5,300", "Single lever"],
        ["4. Combined Lean Levers ($0)", "68.8%", "5", "19", "$0", "$18,450", "+$18,450", "Best $0 & Best ROI"],
        ["5. Lean + Targeted Overtime", "81.2%", "3", "14", "$15,634", "$20,700", "+$5,066", "Net-positive OT"],
        ["6. Full Recovery (Lean+Exp+OT/Sub)", "93.8%", "1", "3", "$28,760", "$30,000", "+$1,240", "Max Customer OTD"],
    ]
    st_tbl = Table(
        strat_rows,
        colWidths=[2.05 * inch, 0.58 * inch, 0.62 * inch, 0.62 * inch, 0.78 * inch, 0.88 * inch, 0.75 * inch, 0.82 * inch],
        repeatRows=1,
    )
    st_tbl.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, -1), "Helvetica", 7.6),
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.6),
                ("LINEBELOW", (0, 0), (-1, -1), 0.35, GRID),
                ("BACKGROUND", (0, 5), (-1, 5), colors.HexColor("#D5F5E3")),
                ("BACKGROUND", (0, 7), (-1, 7), colors.HexColor("#E8F4FD")),
                ("FONT", (0, 5), (-1, 5), "Helvetica-Bold", 7.6),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ]
        )
    )
    story.extend([Spacer(1, 3), st_tbl, Spacer(1, 6)])

    # Step 7
    story.extend(
        _step_block(
            "Step 7: ERP Transaction Hygiene, Alerts & Weekly Action Pack",
            "<b>Workforce &amp; ERP Hygiene</b> (bottom table), <b>Alerts &amp; Action Log</b>, and <b>Data &amp; Exports</b>.",
            "Clean scheduling requires clean ERP transactions (SAP PP COGI / Epicor Kinetic Job Closing): unposted completions "
            "delay customer billing (Cash), while missing clock-outs and scrap backflush errors distort routing standards (Cost). "
            "Converting top alerts into owned, due-dated actions closes the weekly management loop.",
            [
                "ERP_Exception_Age_Days = AsOf_Date - Created_Date   |   Overdue iff Age_Days > ERP_Max_Age_Days (3d)",
                "Alert_Sort_Order       = (Severity_Rank [Critical -> Warning -> Info], Due_Date ASC, Impact DESC)",
            ],
            [
                (
                    "Scenario 7A — Month-End WIP Cleanup & Exporting Meeting Packs",
                    [
                        "On <b>Workforce &amp; ERP Hygiene</b>, clear the 3 overdue items (>3d): <b>ERP-401</b> (shipped order CO-2400A "
                        "has <b>$4,550</b> unposted completion aged 6d blocking invoicing) and <b>ERP-402</b> ($697 welding variance).",
                        "On <b>Alerts &amp; Action Log</b>, click <b>+ Promote top Critical/Warning alerts to Action Log</b> and update "
                        "owners inline during the weekly production meeting.",
                        "On <b>Data &amp; Exports</b>, download the <b>Formatted Excel Report (.xlsx)</b>, <b>Schedule &amp; Trade-Off Pack (.pdf)</b>, "
                        "<b>Tier 2 SQDCC Daily Board (.pdf)</b>, or <b>Power Query Workbook (.xlsx)</b>.",
                    ],
                )
            ],
        )
    )

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return target


if __name__ == "__main__":
    out = build_pdf()
    print(f"Wrote {out} ({out.stat().st_size:,} bytes)")
