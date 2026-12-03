"""Second sample company: a fictional corrugated sheet plant (high-mix, short runs).

Built from the sheet plant spec: 7 work centres, two 8-hour shifts Monday to Friday plus an optional Saturday, about
300 SKUs for 40 customers, sheets bought from a board mill, dies and print plates as tooling. All names, speeds and
figures are fictional and illustrative.

Mapping onto the app's tables:
* sheets, dies and print plates are purchased items; a die or plate set "ordered with a due date" is a purchase
  order, so a late die gates its order exactly like a late part;
* each SKU's style, flute, board grade, inks, die and plate set are in ``sku_specs``;
* work orders are rows in ``orders``; the customer side is in ``sales_orders`` / ``order_lines`` (Order Promise).
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from shopfloor.models import Dataset, Settings
from shopfloor.sample_boxplant_orders import orders_and_history
from shopfloor.sample_kaizen import add_kaizen
from shopfloor.sample_pnl import add_pnl

COMPANY = "Cedarline Box Co."
BOARD_MILL = ("MILL-1", "Northgate Board Mills")

# work centre, name, department, rated speed (pieces or sheets per hour), crew, setup hours (average from the matrix)
WORK_CENTRES = [
    ("FFG-1", "Flexo folder-gluer 2-colour 66in", "Converting", 12000, 3, 0.55),
    ("FFG-2", "Flexo folder-gluer 4-colour 50in", "Converting", 10000, 3, 0.65),
    ("RDC-1", "Rotary die cutter 3-colour", "Die cutting", 8000, 3, 0.85),
    ("FDC-1", "Flatbed die cutter", "Die cutting", 4000, 2, 0.70),
    ("SFG-1", "Specialty folder-gluer", "Finishing", 6000, 2, 0.45),
    ("PRT-1", "Partition assembler", "Finishing", 3000, 2, 0.25),
    ("BND-1", "Bundling, strapping and palletizing", "Shipping", 15000, 1, 0.10),
]
# routing family: (style, ordered work centres)
FAMILIES = {
    "RSC 1-2 colour": ("RSC", ["FFG-1", "BND-1"]),
    "RSC 3-4 colour": ("RSC", ["FFG-2", "BND-1"]),
    "HSC": ("HSC", ["FFG-1", "BND-1"]),
    "Die-cut tray": ("Die-cut tray", ["RDC-1", "BND-1"]),
    "Die-cut mailer": ("Die-cut mailer", ["RDC-1", "SFG-1", "BND-1"]),
    "Display": ("Display", ["FDC-1", "SFG-1", "BND-1"]),
    "Partition set": ("Partition set", ["FDC-1", "PRT-1", "BND-1"]),
}
FAMILY_MIX = {"RSC 1-2 colour": 0.34, "RSC 3-4 colour": 0.20, "HSC": 0.06, "Die-cut tray": 0.17, "Die-cut mailer": 0.09,
              "Display": 0.06, "Partition set": 0.08}
FLUTES = ["B", "C", "E", "BC"]
GRADES = ["32 ECT", "44 ECT", "48 ECT DW", "200# test"]
INKS = ["Black", "Process blue", "Reflex blue", "Sky blue", "Warm red", "Rubine red", "Green", "Yellow", "Orange", "Brown",
        "White", "PMS custom"]
INK_LIGHTNESS = {"White": 0, "Yellow": 1, "Sky blue": 2, "Orange": 3, "Green": 4, "PMS custom": 5, "Warm red": 6,
                 "Process blue": 7, "Rubine red": 8, "Brown": 9, "Reflex blue": 10, "Black": 11}
CUSTOMER_WORDS = ["Harbor", "Summit", "Pine", "Granite", "Willow", "Copper", "Riverbend", "Oakridge", "Bluestone", "Fairfield",
                  "Lakeview", "Northfield", "Silvercreek", "Brightwater", "Maple Hollow", "Stonebridge", "Elmwood", "Redfern",
                  "Highland", "Clearbrook"]
CUSTOMER_KINDS = ["Foods", "Brewing", "Hardware", "Logistics", "Cosmetics", "Electronics", "Bakery", "Produce", "Pet Supply",
                  "Housewares"]


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def build_box_sample() -> Dataset:  # noqa: C901 - one linear recipe
    s = Settings(company=COMPANY, as_of_date=date(2026, 11, 23), currency="$", horizon_weeks=6, ot_multiplier=1.5,
                 subcontract_markup=1.35, target_otd_pct=95.0, target_fpy_pct=96.0, target_attainment_pct=92.0,
                 target_productivity_pct=90.0, max_util_pct=90.0, past_due_arrival_days=2, frozen_days=2,
                 order_release_buffer_days=1, default_pack_ship_days=1)
    d0 = s.as_of_date
    rng = np.random.RandomState(42)

    # ---- suppliers, work centres, routings, calendar
    suppliers = pd.DataFrame([
        dict(supplier_id=BOARD_MILL[0], name=BOARD_MILL[1], category="Combined board sheets", country="CA", lead_time_days=3,
             otd_pct=95.0, quality_ppm=900.0, expedite_capable=True, payment_terms="Net 30"),
        dict(supplier_id="TOOL-1", name="Ridgeview Die & Plate", category="Dies and print plates", country="CA",
             lead_time_days=8, otd_pct=88.0, quality_ppm=500.0, expedite_capable=True, payment_terms="Net 30"),
        dict(supplier_id="SUP-PK", name="Eastbay Packaging Supplies", category="Glue, wire, strapping, pallets", country="CA",
             lead_time_days=5, otd_pct=97.0, quality_ppm=300.0, expedite_capable=False, payment_terms="Net 45"),
        dict(supplier_id="SUP-INK", name="Clearwater Ink Works", category="Water-based inks", country="CA", lead_time_days=4,
             otd_pct=96.0, quality_ppm=200.0, expedite_capable=True, payment_terms="Net 30"),
    ])
    wcs = pd.DataFrame([dict(wc_id=w, name=n, department=dep, machines=2 if w == "BND-1" else 1, shifts_per_day=2, hours_per_shift=8.0,
                             days_per_week=5, efficiency_pct=82.0 if w != "BND-1" else 90.0, hourly_rate=95.0 if crew >= 3 else 70.0,
                             ot_hourly_rate=135.0 if crew >= 3 else 100.0, max_ot_hours_week=8.0,
                             campaign_mode="colour" if w in ("FFG-1", "FFG-2", "RDC-1") else "none",
                             campaign_setup_factor=0.6 if w in ("FFG-1", "FFG-2", "RDC-1") else 1.0,
                             subcontract_capable=False, min_operators_shift=crew,
                             max_colours={"FFG-1": 2, "FFG-2": 4, "RDC-1": 3}.get(w, 0),
                             max_blank_in={"FFG-1": 66.0, "FFG-2": 50.0}.get(w, 0.0))
                        for w, n, dep, _, crew, _ in WORK_CENTRES])
    speed = {w: sp for w, _, _, sp, _, _ in WORK_CENTRES}
    setup = {w: su for w, _, _, _, _, su in WORK_CENTRES}
    crew_of = {w: c for w, _, _, _, c, _ in WORK_CENTRES}
    op_name = {"FFG-1": "Print, slot, fold and glue", "FFG-2": "Print, slot, fold and glue", "RDC-1": "Print and rotary die-cut",
               "FDC-1": "Flatbed die-cut", "SFG-1": "Fold and glue (special)", "PRT-1": "Assemble partitions",
               "BND-1": "Bundle, strap and palletize"}
    routings = pd.DataFrame([dict(product_family=fam, seq=10 * (i + 1), wc_id=w, operation=op_name[w], setup_hours=setup[w],
                                  run_hours_per_unit=round(1.0 / speed[w], 7), labour_hours_per_unit=round(crew_of[w] / speed[w], 7),
                                  max_parallel=1, transfer_batch_days=0)
                             for fam, (_, ws) in FAMILIES.items() for i, w in enumerate(ws)])
    cal = []
    for k in range(-84, 7 * s.horizon_weeks + 1):
        d = d0 + timedelta(days=k)
        if d.weekday() == 4:   # planned maintenance: 2 h per machine on Friday's second shift
            for w, *_ in WORK_CENTRES:
                if w != "BND-1":
                    cal.append(dict(date=_iso(d), wc_id=w, day_type="Maintenance", available_pct=87.5, overtime_hours=0.0,
                                    reason="Planned maintenance, 2 h on second shift"))
    for hol in (date(2026, 12, 25), date(2026, 12, 28)):
        cal.append(dict(date=_iso(hol), wc_id="ALL", day_type="Holiday", available_pct=0.0, overtime_hours=0.0, reason="Holiday"))
    calendar = pd.DataFrame(cal)

    # ---- customers: 6 A, 14 B, 20 C; 5 large accounts take about 40% of volume
    cust_rows = []
    for i in range(40):
        name = f"{CUSTOMER_WORDS[i % 20]} {CUSTOMER_KINDS[(i * 7 + i // 20) % 10]}"
        cls = "A" if i < 6 else ("B" if i < 20 else "C")
        cust_rows.append(dict(customer_id=f"BC-{i + 1:02d}", name=name, default_ship_to=f"{name} receiving",
                              standard_lead_days=7 if cls != "C" else 10, priority_class=cls, pack_ship_days=1))
    customers = pd.DataFrame(cust_rows)
    weight = np.array([8.0 if i < 5 else (1.6 if i < 20 else 0.9) for i in range(40)])
    weight /= weight.sum()

    # ---- SKUs, specs, sheets, tooling, BOM
    items, specs, bom, sheet_items = [], [], [], {}
    for fl in FLUTES:
        for gr in GRADES:
            if (fl == "BC") != gr.endswith("DW"):
                continue
            sid = f"SHT-{fl}-{gr.split()[0].replace('#', '')}"
            sheet_items[(fl, gr)] = sid
            items.append(dict(item_id=sid, description=f"Combined board sheet, {fl} flute, {gr}", item_type="Buy", uom="SHEET",
                              lead_time_days=3, std_cost=0.42 if fl != "BC" else 0.78, on_hand=4000.0, safety_stock=2000.0,
                              primary_supplier_id=BOARD_MILL[0], expedite_fee=150.0, expedite_save_days=1))
    for sid, desc, cost in (("PK-GLUE", "PVA carton glue (kg)", 2.1), ("PK-STRAP", "Polyester strapping (m)", 0.03),
                            ("PK-PALLET", "48x40 pallet", 9.0)):
        items.append(dict(item_id=sid, description=desc, item_type="Buy", uom="EA", lead_time_days=5, std_cost=cost,
                          on_hand=1e6 if sid != "PK-PALLET" else 900.0, primary_supplier_id="SUP-PK"))
    shared_dies: list[str] = []
    fam_names = list(FAMILY_MIX)
    fam_p = np.array(list(FAMILY_MIX.values()))
    fam_p /= fam_p.sum()
    for n in range(300):
        fam = str(rng.choice(fam_names, p=fam_p))
        style, ws = FAMILIES[fam]
        cid = f"BC-{int(rng.choice(40, p=weight)) + 1:02d}"
        flute = "BC" if (style in ("RSC", "HSC") and rng.rand() < 0.15) else str(rng.choice(["B", "C", "E"], p=[0.35, 0.45, 0.2]))
        grade = "48 ECT DW" if flute == "BC" else str(rng.choice(["32 ECT", "44 ECT", "200# test"], p=[0.55, 0.3, 0.15]))
        ncol = 0 if style == "Partition set" else int(rng.choice([0, 1, 2, 3, 4] if fam == "RSC 3-4 colour" or ws[0] == "FFG-2"
                                                                else [0, 1, 2], p=[0.0, 0.0, 0.0, 0.6, 0.4] if fam == "RSC 3-4 colour"
                                                                else [0.3, 0.45, 0.25]))
        if fam == "RSC 3-4 colour":
            ncol = int(rng.choice([3, 4], p=[0.6, 0.4]))
        if ws[0] == "RDC-1":
            ncol = min(ncol, 3)
        inks = list(rng.choice(INKS, size=ncol, replace=False)) if ncol else []
        inks.sort(key=lambda x: INK_LIGHTNESS[x])
        die_id = ""
        if ws[0] in ("RDC-1", "FDC-1"):
            if shared_dies and rng.rand() < 0.05:
                die_id = str(rng.choice(shared_dies))
            else:
                die_id = f"DIE-{n + 1:04d}"
                shared_dies.append(die_id)
        plate_id = f"PLT-{n + 1:04d}" if ncol else ""
        if style in ("RSC", "HSC"):   # blank length 2(L+W)+1.5 must fit the folder-gluer (66in FFG-1, 50in FFG-2)
            L, W = int(rng.randint(8, 19)), int(rng.randint(6, 12))
            if fam == "RSC 3-4 colour":
                L, W = min(L, 14), min(W, 9)
            Dp = int(rng.randint(4, 14))
        else:
            L, W, Dp = int(rng.randint(8, 24)), int(rng.randint(6, 16)), int(rng.randint(2, 8))
        iid = f"BX-{n + 1:04d}"
        price = round((0.45 + 0.18 * ncol + (0.6 if flute == "BC" else 0) + (0.5 if die_id else 0)) * (L * W) / 200, 3)
        items.append(dict(item_id=iid, description=f"{style} {L}x{W}x{Dp} {flute} {grade}" + (f", {ncol} col" if ncol else ""),
                          item_type="Make", uom="EA", lead_time_days=2, std_cost=price, product_family=fam, make_to="Order",
                          pack_size=25 if style != "Display" else 1))
        specs.append(dict(item_id=iid, customer_id=cid, style=style, flute=flute, wall="Double" if flute == "BC" else "Single",
                          board_grade=grade, liner="White" if ncol >= 3 or rng.rand() < 0.2 else "Kraft", colours=ncol,
                          inks=", ".join(inks), die_id=die_id, plate_id=plate_id, length_in=L, width_in=W, depth_in=Dp,
                          ups=1 if style in ("RSC", "HSC", "Display") else int(rng.choice([1, 2, 4]))))
        ups = specs[-1]["ups"]
        bom.append(dict(parent_item=iid, component_item=sheet_items[(flute, grade)], qty_per=round(1.0 / ups, 4), scrap_pct=5.0,
                        consume_at_seq=10, notes="Combined board sheet (5% overs)"))
        bom.append(dict(parent_item=iid, component_item="PK-STRAP", qty_per=0.02, scrap_pct=0.0, consume_at_seq=10 * len(ws)))
        if ws[0] in ("FFG-1", "FFG-2") or "SFG-1" in ws:
            bom.append(dict(parent_item=iid, component_item="PK-GLUE", qty_per=0.002, scrap_pct=0.0, consume_at_seq=10))
        for tool in (die_id, plate_id):
            if tool:
                bom.append(dict(parent_item=iid, component_item=tool, qty_per=1e-6, scrap_pct=0.0, consume_at_seq=10,
                                notes="Tooling must be on hand (qty per piece is nominal)"))
    for sp in specs:
        for tool, kind in ((sp["die_id"], "Die"), (sp["plate_id"], "Print plate set")):
            if tool and not any(i["item_id"] == tool for i in items):
                items.append(dict(item_id=tool, description=f"{kind} for {sp['item_id']}", item_type="Buy", uom="EA",
                                  lead_time_days=8 if kind == "Die" else 5, std_cost=1800.0 if kind == "Die" else 650.0,
                                  on_hand=1.0, primary_supplier_id="TOOL-1", expedite_fee=400.0, expedite_save_days=2))

    return add_pnl(add_kaizen(orders_and_history(s, rng, suppliers, wcs, routings, calendar, customers, weight, items, specs, bom,
                                         dict(FAMILIES=FAMILIES, WORK_CENTRES=WORK_CENTRES, BOARD_MILL=BOARD_MILL)), "sheet"), "sheet")
