"""Order Promise sample data for Northstar Custom Signs & Graphics (fictional): customers, a season of sales orders.

``add_order_promise_sample`` extends the core sample without changing its schedule:

* items gain their routing family, make-to (Stock / Order), pack size and obsolete flag; two finished items are made to
  stock (a sidewalk A-frame and a 10-pack of room ID signs) and one item is obsolete;
* 20 customers (4 A, 8 B, 8 C);
* about 600 order lines from 1 Sep 2026: shipped and closed history, the 16 open work orders as order lines, open stock
  allocations, and new orders waiting at intake, including demo scenarios 1-3 and a few deliberate entry errors;
* one free acrylic PO (PO-8820) landing on 1 Dec: it is the material wait in demo scenario 2. It arrives the same day
  the unordered acrylic would, so no existing order moves.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from shopfloor.models import Dataset, normalize
from shopfloor.order_promise import add_workdays

CUSTOMERS = [  # id, name, default ship-to, standard lead days, class, pack & ship days
    ("CU-01", "Maplecrest Retail Group", "Maplecrest DC, 400 Commerce Way", 15, "A", 1),
    ("CU-02", "Cedarview Transit Authority", "Cedarview Transit Yard, Gate 3", 21, "A", 2),
    ("CU-03", "Pinehurst Grocery Co", "Pinehurst Grocery HQ, Receiving", 12, "A", 1),
    ("CU-04", "Silverline Regional Rail", "Silverline Central Depot", 28, "A", 2),
    ("CU-05", "Vanguard Coffee Roasters", "Vanguard Roastery, Dock B", 10, "B", 1),
    ("CU-06", "Harbourfront Health Network", "Harbourfront Facilities, Bay 2", 21, "B", 1),
    ("CU-07", "Cobalt EV Charging", "Cobalt Field Ops Yard", 15, "B", 1),
    ("CU-08", "Summit Trail Hospitality", "Summit Trail Resort, Service Road", 18, "B", 2),
    ("CU-09", "Kestrel Sports Arena", "Kestrel Arena, Loading Dock", 14, "B", 1),
    ("CU-10", "Redwood Financial Plaza", "Redwood Plaza Property Office", 21, "B", 1),
    ("CU-11", "Clearwater Municipal Parks", "Clearwater Parks Works Depot", 18, "B", 1),
    ("CU-12", "Lakeshore Dental Group", "Lakeshore Dental Admin Office", 10, "B", 1),
    ("CU-13", "Bluewater Mall Properties", "Bluewater Mall, Service Corridor", 21, "C", 1),
    ("CU-14", "Boreal Home Improvement", "Boreal DC, Door 14", 21, "C", 1),
    ("CU-15", "Aurora Civic Centre", "Aurora Civic Centre, Facilities", 28, "C", 1),
    ("CU-16", "Fernhill Community College", "Fernhill Campus Receiving", 21, "C", 1),
    ("CU-17", "Granite Peak Fitness", "Granite Peak Fitness, Unit 4", 14, "C", 1),
    ("CU-18", "Willowbrook Pet Clinics", "Willowbrook Clinics Head Office", 14, "C", 1),
    ("CU-19", "Ironbridge Auto Group", "Ironbridge Auto, Parts Counter", 21, "C", 1),
    ("CU-20", "Starling Bakery Cafes", "Starling Bakery Commissary", 10, "C", 1),
]

NEW_ITEMS = [  # item_id, description, uom, lead, std_cost, on_hand, family, make_to, pack, obsolete
    ("FG-AFRAME-STD", "Standard Double-Sided Sidewalk A-Frame Sign", "EA", 3, 118.0, 46.0, "Retail Rollout", "Stock", 1, False),
    ("FG-ROOMID-STD", "Standard Tactile Room ID Sign, pack of 10", "EA", 3, 21.0, 240.0, "Wayfinding", "Stock", 10, False),
    ("FG-LIGHTBOX-OLD", "Fluorescent Single-Face Lightbox Cabinet (discontinued)", "EA", 5, 1350.0, 0.0, "Pylon Sign", "Order", 1, True),
]
NEW_BOM = [
    ("FG-AFRAME-STD", "BUY-SNAP-FRM", 1.0, 0.0, 10, "A-frame poster frame"),
    ("FG-AFRAME-STD", "BUY-ALU-3MM", 0.25, 2.0, 10, "Hinged aluminum legs"),
    ("FG-AFRAME-STD", "BUY-MEDIA-3M", 0.06, 3.0, 10, "Printed insert graphics"),
    ("FG-ROOMID-STD", "BUY-ACR-CLR", 0.05, 2.0, 10, "Tactile acrylic plates"),
    ("FG-ROOMID-STD", "BUY-MEDIA-3M", 0.01, 2.0, 10, "Raster braille & vinyl"),
    ("FG-LIGHTBOX-OLD", "SUB-CAB-ALU", 1.0, 0.0, 10, "Lightbox cabinet"),
    ("FG-LIGHTBOX-OLD", "BUY-PC-UV", 1.0, 3.0, 10, "Face sheet"),
    ("FG-LIGHTBOX-OLD", "BUY-CRATE-HD", 1.0, 0.0, 10, "Crate"),
]
MTO_ITEMS = {  # history quantity range per made-to-order item
    "FG-PYLON-8M": (1, 3), "FG-CHAN-SET": (2, 8), "FG-TOTEM-55": (1, 4), "FG-ROLL-KIT": (8, 32), "FG-WAY-PKG": (3, 9),
}
STOCK_ITEMS = {"FG-AFRAME-STD": (2, 10), "FG-ROOMID-STD": (1, 6)}   # A-frames each, room ID in packs of 10


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def add_order_promise_sample(data: Dataset) -> Dataset:
    s = data.settings
    d0 = s.as_of_date
    rng = np.random.RandomState(2026)
    cust = pd.DataFrame(CUSTOMERS, columns=["customer_id", "name", "default_ship_to", "standard_lead_days",
                                            "priority_class", "pack_ship_days"])
    cid_of = dict(zip(cust["name"], cust["customer_id"], strict=False))
    pack_of = dict(zip(cust["customer_id"], cust["pack_ship_days"], strict=False))
    lead_of = dict(zip(cust["customer_id"], cust["standard_lead_days"], strict=False))
    ship_of = dict(zip(cust["customer_id"], cust["default_ship_to"], strict=False))

    # ---- items: Order Promise columns and the new finished items
    items = data.items.copy()
    fam = data.orders.groupby("item_id")["product_family"].first().to_dict()
    items["product_family"] = items["item_id"].map(fam).fillna("")
    items["make_to"] = np.where(items["item_id"].str.startswith("FG-"), "Order", "")
    new = pd.DataFrame([dict(item_id=i, description=de, item_type="Make", uom=u, lead_time_days=lt, std_cost=c, on_hand=oh,
                             safety_stock=0.0, long_lead=False, primary_supplier_id="", expedite_fee=0.0, expedite_save_days=0,
                             product_family=f, make_to=m, pack_size=p, obsolete=ob)
                        for i, de, u, lt, c, oh, f, m, p, ob in NEW_ITEMS])
    items = normalize("items", pd.concat([items, new], ignore_index=True))
    bom = normalize("bom", pd.concat([data.bom, pd.DataFrame(NEW_BOM, columns=["parent_item", "component_item", "qty_per",
                                                                              "scrap_pct", "consume_at_seq", "notes"])],
                                     ignore_index=True))
    po = normalize("purchase_orders", pd.concat([data.purchase_orders, pd.DataFrame([dict(
        po_number="PO-8820", po_line=1, supplier_id="SUP-04", item_id="BUY-ACR-CLR", order_id="", qty_open=60.0,
        unit_price=166.0, order_date=_iso(d0 - timedelta(days=3)), promised_date=_iso(d0 + timedelta(days=8)),
        expeditable=True, expedite_cost=280.0, days_saved_if_expedited=2)])], ignore_index=True))

    heads: list[dict] = []
    lines: list[dict] = []
    events: list[dict] = []

    def head(oid, cid, po_no, odate, req, status, by="Order desk", ship_to=None):
        heads.append(dict(order_id=oid, customer_id=cid, po_number=po_no, order_date=_iso(odate), requested_date=_iso(req),
                          ship_to=ship_to if ship_to is not None else ship_of.get(cid, ""), status=status, entered_by=by))

    def line(oid, n, item, qty, req, prom=None, method="", wo="", status="Entered", shipped=None, notes="", uom="EA"):
        lines.append(dict(order_id=oid, line_no=n, item_id=item, qty=float(qty), uom=uom, requested_date=_iso(req),
                          promise_date=_iso(prom), promise_method=method, work_order_id=wo, line_status=status,
                          shipped_date=_iso(shipped), notes=notes))

    # ---- 1. history: shipped and closed orders, 1 Sep to the week before the plan date
    so_no = 4001
    wo_no = 2100
    names = list(cust["customer_id"])
    weights = np.array([3 if c in ("A",) else 2 if c == "B" else 1 for c in cust["priority_class"]], dtype=float)
    weights /= weights.sum()
    start = date(2026, 9, 1)
    n_lines = 0
    while n_lines < 560:
        odate = start + timedelta(days=int(rng.randint(0, (d0 - timedelta(days=12) - start).days)))
        if odate.weekday() >= 5:
            odate -= timedelta(days=odate.weekday() - 4)
        cid = str(rng.choice(names, p=weights))
        oid = f"SO-{so_no}"
        so_no += 1
        req = odate + timedelta(days=int(lead_of[cid]) + int(rng.randint(0, 6)))
        nl = int(rng.choice([1, 1, 2, 2, 3]))
        any_open = False
        for n in range(1, nl + 1):
            if rng.rand() < 0.55:
                item = str(rng.choice(list(STOCK_ITEMS)))
                lo, hi = STOCK_ITEMS[item]
                qty = int(rng.randint(lo, hi + 1)) * (10 if item == "FG-ROOMID-STD" else 1)
                method, wo = "ATP", ""
            else:
                item = str(rng.choice(list(MTO_ITEMS)))
                lo, hi = MTO_ITEMS[item]
                qty = int(rng.randint(lo, hi + 1))
                method, wo = "CTP", f"CO-{wo_no}"
                wo_no += 1
            prom = req if rng.rand() < 0.8 else add_workdays(req, int(rng.randint(2, 8)))
            late = int(rng.randint(1, 7)) if rng.rand() < 0.14 else 0
            shipped = add_workdays(prom, late) if late else prom - timedelta(days=int(rng.randint(0, 2)))
            if shipped >= d0:   # not shipped yet would be an open line; keep history in the past
                shipped = d0 - timedelta(days=1)
            status = "Closed" if (d0 - shipped).days > 14 else "Shipped"
            any_open |= status == "Shipped"
            line(oid, n, item, qty, req, prom, method, wo, status, shipped)
            n_lines += 1
        head(oid, cid, f"PO-{cid[-2:]}{so_no % 1000:03d}", odate, req, "Shipped" if any_open else "Closed")

    # ---- 2. the open work orders of the core sample as order lines
    status_map = {"In progress": "In production", "Released": "Released", "Open": "Confirmed", "Completed": "Shipped"}
    unconfirmed = {"CO-2408", "CO-2412", "CO-2413"}   # C customers, released early: confirmation not sent yet
    so_no = 5101
    for o in data.orders.sort_values("order_id").itertuples():
        cid = cid_of[o.customer]
        oid = f"SO-{so_no}"
        so_no += 1
        due = pd.Timestamp(o.due_date).date()
        prom = add_workdays(due, int(pack_of[cid]))
        st_ = "Promised" if o.order_id in unconfirmed else status_map.get(o.status, "Confirmed")
        shipped = None
        if o.status == "Completed":
            fin = pd.Timestamp(o.actual_finish_date).date() if pd.notna(o.actual_finish_date) else due
            shipped = add_workdays(fin, int(pack_of[cid]))
            st_ = "Closed" if o.order_id == "CO-2400A" else "Shipped"
        head(oid, cid, f"PO-{cid[-2:]}{so_no % 1000:03d}", pd.Timestamp(o.order_date).date(), prom,
             {"In production": "In production", "Released": "Released", "Promised": "Promised"}.get(st_, st_))
        line(oid, 1, o.item_id, o.qty, prom, prom, "CTP", o.order_id, st_, shipped, notes=str(o.project_name))

    # ---- 3. open stock lines promised from stock (allocations against projected stock)
    alloc = [("CU-05", "FG-AFRAME-STD", 8, 2), ("CU-12", "FG-AFRAME-STD", 6, 4), ("CU-17", "FG-AFRAME-STD", 10, 7),
             ("CU-20", "FG-AFRAME-STD", 6, 10), ("CU-06", "FG-ROOMID-STD", 40, 3), ("CU-15", "FG-ROOMID-STD", 60, 8),
             ("CU-16", "FG-ROOMID-STD", 50, 12), ("CU-10", "FG-ROOMID-STD", 30, 15)]
    for cid, item, qty, k in alloc:
        oid = f"SO-{so_no}"
        so_no += 1
        req = add_workdays(d0, k)
        stt = "Confirmed" if k <= 8 else "Promised"
        head(oid, cid, f"PO-{cid[-2:]}{so_no % 1000:03d}", d0 - timedelta(days=int(lead_of[cid]) - k), req, stt)
        line(oid, 1, item, qty, req, req, "ATP", "", stt)

    # ---- 4. new orders at intake: demo scenarios 1-3 and deliberate entry errors
    entered = d0 - timedelta(days=1)
    demo = [
        # order, customer, PO, requested (working days from today), lines [(item, qty)], status, note
        ("SO-5201", "CU-12", "LD-7731", 8, [("FG-AFRAME-STD", 12)], "Validated", "Scenario 1: ATP hit"),
        ("SO-5202", "CU-20", "SBC-2290", 7, [("FG-ROLL-KIT", 14)], "Validated", "Scenario 2: CTP with material wait"),
        ("SO-5203", "CU-03", "PG-RUSH-118", 8, [("FG-ROLL-KIT", 10)], "Validated", "Scenario 3: rush order, capacity clash"),
        ("SO-5204", "CU-19", "IB-5512", 15, [("FG-NEON-XL", 2), ("FG-AFRAME-STD", 4)], "Entered", "Error: unknown item"),
        ("SO-5205", "CU-07", None, 15, [("FG-CHAN-SET", 3)], "Entered", "Error: duplicate PO"),
        ("SO-5206", "CU-18", "WB-0907", 12, [("FG-ROOMID-STD", -20)], "Entered", "Error: negative quantity"),
        ("SO-5207", "CU-19", "IB-5520", 20, [("FG-LIGHTBOX-OLD", 1), ("FG-ROOMID-STD", 25)], "Entered",
         "Warning: obsolete item; error: room ID signs come in packs of 10"),
        ("SO-5208", "CU-13", "BMP-4410", 18, [("FG-AFRAME-STD", 6), ("FG-ROLL-KIT", 20)], "Entered", "Clean order"),
    ]
    dup_po = next(h for h in heads if h["customer_id"] == "CU-07")["po_number"]
    for oid, cid, po_no, k, lns, stt, note in demo:
        req = add_workdays(d0, k)
        head(oid, cid, po_no or dup_po, entered, req, stt)
        for n, (item, qty) in enumerate(lns, start=1):
            line(oid, n, item, qty, req, status=stt, notes=note if n == 1 else "")
        events.append(dict(order_id=oid, line_no=0, event="Entered", timestamp=f"{entered.isoformat()} 15:00 UTC",
                           user="Order desk", note=note))

    return Dataset(**{**vars(data), "items": items, "bom": bom, "purchase_orders": po,
                      "customers": normalize("customers", cust),
                      "sales_orders": normalize("sales_orders", pd.DataFrame(heads)),
                      "order_lines": normalize("order_lines", pd.DataFrame(lines)),
                      "order_events": normalize("order_events", pd.DataFrame(events))})
