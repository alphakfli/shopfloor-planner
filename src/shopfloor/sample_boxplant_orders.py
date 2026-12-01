"""Sheet plant sample, part 2: orders, open work orders, sheet and tooling POs, job log, shift log, quality and crews."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from shopfloor.changeover import INK_ORDER, matrix_dict, matrix_frame, setup_minutes
from shopfloor.models import Dataset, normalize
from shopfloor.order_promise import add_workdays

N_REPEAT = 210   # SKUs 1-210 have run before (tooling on hand); 211-300 are new or changed (new die or plates needed)
HUMID = (date(2026, 9, 7), date(2026, 9, 25))   # warped sheets: FFG-2 feed jams spike
DOWNTIME = ["Mechanical", "Electrical", "Feed jam", "Glue", "Ink", "Waiting for sheets", "Waiting for operator"]
DOWNTIME_P = [0.22, 0.12, 0.2, 0.12, 0.12, 0.12, 0.10]
FIRST_NAMES = ["Avery", "Jordan", "Riley", "Morgan", "Casey", "Taylor", "Quinn", "Reese", "Rowan", "Skyler", "Emerson", "Finley",
               "Harper", "Kendall", "Logan", "Parker", "Sawyer", "Blake", "Dakota", "Hayden", "Jamie", "Peyton", "Remy", "Sage"]
LAST_NAMES = ["Arden", "Bellamy", "Calloway", "Dunmore", "Ellery", "Fairbanks", "Garland", "Hollis", "Ingram", "Jessup", "Kerrigan",
              "Langford", "Merrow", "Northcott", "Oakes", "Pembrook", "Quill", "Ravelle", "Sutter", "Thorne", "Underhill", "Vance",
              "Whitlock", "Yardley"]


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _ts(d: date, minutes: float) -> str:
    h, m = divmod(int(minutes), 60)
    return f"{d.isoformat()} {h:02d}:{m:02d}"


def _darkest(inks: str) -> int:
    v = [INK_ORDER.index(i.strip()) for i in str(inks).split(",") if i.strip() in INK_ORDER]
    return max(v) if v else -1


def orders_and_history(s, rng, suppliers, wcs, routings, calendar, customers, weight, items, specs, bom, cfg) -> Dataset:
    """``cfg``: dict with FAMILIES, WORK_CENTRES and BOARD_MILL from sample_boxplant."""
    families, work_centres, board_mill = cfg["FAMILIES"], cfg["WORK_CENTRES"], cfg["BOARD_MILL"]
    d0 = s.as_of_date
    start = d0 - timedelta(days=84)
    item_df = pd.DataFrame(items)
    fam_of = dict(zip(item_df["item_id"], item_df["product_family"], strict=False))
    price_of = dict(zip(item_df["item_id"], item_df["std_cost"], strict=False))
    route = {f: ws for f, (_, ws) in families.items()}
    speed = {w: spd for w, _, _, spd, _, _ in work_centres}
    crew = {w: c for w, _, _, _, c, _ in work_centres}
    std_setup = {w: su for w, _, _, _, _, su in work_centres}
    wc_ids = [w for w, *_ in work_centres]
    mx_df = matrix_frame()
    mx = matrix_dict(mx_df)
    spec_d = pd.DataFrame(specs).set_index("item_id").to_dict("index")
    by_cust: dict[str, list[str]] = {}
    for k, v in spec_d.items():
        by_cust.setdefault(v["customer_id"], []).append(k)
    repeat = [f"BX-{n:04d}" for n in range(1, N_REPEAT + 1)]
    new_skus = [f"BX-{n:04d}" for n in range(N_REPEAT + 1, 301)]
    cls_of = dict(zip(customers["customer_id"], customers["priority_class"], strict=False))
    cname = dict(zip(customers["customer_id"], customers["name"], strict=False))
    new_tools = {t for k in new_skus for t in (spec_d[k]["die_id"], spec_d[k]["plate_id"]) if t}
    for it in items:
        if it["item_id"] in new_tools:
            it["on_hand"] = 0.0
        if it["item_id"].startswith("SHT-"):
            it["on_hand"] = 30000.0
    sheet_of = {b["parent_item"]: b["component_item"] for b in bom if b["component_item"].startswith("SHT-")}

    heads, lines, plog, events, orders, pos, actuals = [], [], [], [], [], [], []
    wo_route: dict[str, tuple] = {}
    tool_lead: dict[str, tuple] = {}   # tooling item -> (ordered on, lead time in working days)
    counters = dict(so=70001, wo=30001, po=90001)
    new_iter = iter(new_skus)
    workdays = [start + timedelta(days=k) for k in range((d0 - start).days + 1) if (start + timedelta(days=k)).weekday() < 5]

    def pick_sku(cid: str, allow_new: bool) -> str:
        if allow_new and rng.rand() < 0.3:
            nxt = next(new_iter, None)
            if nxt:
                spec_d[nxt]["customer_id"] = cid
                return nxt
        own = [x for x in by_cust.get(cid, []) if x in repeat]
        return str(rng.choice(own)) if own and rng.rand() < 0.8 else str(rng.choice(repeat))

    def qty_for() -> float:
        q = float(np.clip(rng.lognormal(np.log(2000), 0.75), 250, 20000))
        return float(int(q // 25 * 25) or 250)

    def add_order(odate: date, cid: str, req: date, nl: int, rush: bool, allow_new: bool, forced=None) -> str:
        oid = f"SO-{counters['so']}"
        counters["so"] += 1
        errs = int(rng.choice([1, 2])) if rng.rand() < 0.04 else 0
        statuses = []
        for n in range(1, nl + 1):
            iid = forced[n - 1][0] if forced else pick_sku(cid, allow_new)
            qty = forced[n - 1][1] if forced else qty_for()
            prom = req if not rush or rng.rand() < 0.7 else add_workdays(req, 1)
            spc = spec_d[iid]
            tool_ready = None
            for tool, lt in ((spc["die_id"], 7 + int(rng.randint(0, 4))), (spc["plate_id"], 5)):
                if tool in new_tools:
                    tool_lead.setdefault(tool, (odate, lt))
                    t0, l0 = tool_lead[tool]
                    ready = add_workdays(t0, l0)
                    tool_ready = ready if tool_ready is None or ready > tool_ready else tool_ready
            if tool_ready is not None:   # new tooling drives the promise: tooling lead time + one day per operation + shipping
                prom = max(prom, add_workdays(tool_ready, len(route[fam_of[iid]]) + 1))
            wo = f"WO-{counters['wo']}"
            counters["wo"] += 1
            wo_route[wo] = (iid, fam_of[iid], qty)
            ops = route[fam_of[iid]]
            if prom <= d0:   # shipped history
                late = int(rng.randint(1, 4)) if rng.rand() < (0.09 if not rush else 0.2) else 0
                shipped = add_workdays(prom, late) if late else prom
                if shipped >= d0:
                    shipped = add_workdays(d0, -1)
                sq = qty if rng.rand() >= 0.05 else float(int(qty * rng.uniform(0.85, 0.97)))
                status = "Closed" if (d0 - shipped).days > 7 else "Shipped"
                lines.append(dict(order_id=oid, line_no=n, item_id=iid, qty=qty, uom="EA", requested_date=_iso(req),
                                  promise_date=_iso(prom), promise_method="CTP", work_order_id=wo, line_status=status,
                                  shipped_date=_iso(shipped), shipped_qty=sq))
                done = add_workdays(shipped, -1)
                rel = add_workdays(done, -int(rng.randint(1, 3)) - len(ops) + 1)
                actuals.append(dict(work_order_id=wo, release_date=_iso(rel), completed_date=_iso(done), qty_produced=sq,
                                    actual_hours=0.0, material_issued=0.0))
                statuses.append(status)
                continue
            due = add_workdays(prom, -1)
            need = add_workdays(due, -len(ops))
            status, from_seq = "Open", 10
            if need <= add_workdays(d0, -1):
                status, from_seq = "In progress", (10 * len(ops) if rng.rand() < 0.5 else 10)
            elif need <= add_workdays(d0, 1):
                status = "Released"
            stt = "Confirmed" if (rng.rand() < 0.85 or status != "Open") else "Promised"
            statuses.append(stt)
            lines.append(dict(order_id=oid, line_no=n, item_id=iid, qty=qty, uom="EA", requested_date=_iso(req),
                              promise_date=_iso(prom), promise_method="CTP", work_order_id=wo, line_status=stt))
            orders.append(dict(order_id=wo, customer=cname[cid], project_name=f"{oid} line {n}", item_id=iid, product_family=fam_of[iid],
                               colour_group=(spc["inks"].split(",")[0].strip() if spc["inks"] else "Unprinted"),
                               qty=qty, priority=1 if rush else (2 if cls_of[cid] == "A" else 3), order_date=_iso(odate),
                               design_ready_date=_iso(odate), design_approved=True, planned_release_date=_iso(max(need, odate)),
                               due_date=_iso(due), sell_price=round(qty * price_of[iid] * 1.35, 2),
                               penalty_per_day=150.0 if cls_of[cid] == "A" else 60.0, status=status, from_seq=from_seq))
            if status in ("Open", "Released"):   # sheets are ordered per job from the board mill: 3 working days
                sheets = qty / max(1, int(spc["ups"])) * 1.05
                lead = 1 if rush else 3   # rush sheets come on the mill's next-day service
                arrive = min(add_workdays(odate, lead), add_workdays(need, -1)) if need > odate else add_workdays(odate, lead)
                pos.append(dict(po_number=f"PO-{counters['po']}", po_line=1, supplier_id=board_mill[0], item_id=sheet_of[iid], order_id=wo,
                                qty_open=float(round(sheets)), unit_price=0.5, order_date=_iso(odate), promised_date=_iso(arrive),
                                expeditable=True, expedite_cost=150.0, days_saved_if_expedited=1))
                counters["po"] += 1
            for tool in (spc["die_id"], spc["plate_id"]):
                if tool in new_tools and not any(p_["item_id"] == tool for p_ in pos):
                    t0, lt = tool_lead[tool]
                    pos.append(dict(po_number=f"PO-{counters['po']}", po_line=1, supplier_id="TOOL-1", item_id=tool, order_id=wo,
                                    qty_open=1.0, unit_price=1800.0 if tool.startswith("DIE") else 650.0, order_date=_iso(t0),
                                    promised_date=_iso(add_workdays(t0, lt)), expeditable=True, expedite_cost=400.0,
                                    days_saved_if_expedited=2))
                    counters["po"] += 1
        for ln in lines[-nl:]:
            plog.append(dict(order_id=oid, line_no=ln["line_no"], timestamp=f"{odate.isoformat()} 10:00 UTC", new_date=ln["promise_date"],
                             reason_code="First promise", plan_version="History", user="Planner"))
        if all(x == "Closed" for x in statuses):
            hstat = "Closed"
        elif all(x in ("Closed", "Shipped") for x in statuses):
            hstat = "Shipped"
        else:
            hstat = "Promised" if "Promised" in statuses else "Confirmed"
        heads.append(dict(order_id=oid, customer_id=cid, po_number=f"P{cid[-2:]}-{counters['so'] % 10000:04d}", order_date=_iso(odate),
                          requested_date=_iso(req), ship_to=f"{cname[cid]} receiving", status=hstat, entered_by="Customer service"))
        events.append(dict(order_id=oid, line_no=0, event="Entered", timestamp=f"{odate.isoformat()} 09:00 UTC", user="Customer service",
                           note=f"{errs} error(s) on first entry", errors=errs))
        return oid

    # ---- 1. order intake day by day: about 20 orders a working day, 15% rush; the Monday rush from the largest customer
    rsc = [x for x in repeat if fam_of[x] == "RSC 1-2 colour"]
    for odate in workdays:
        for _ in range(int(rng.poisson(20))):
            cid = f"BC-{int(rng.choice(40, p=weight)) + 1:02d}"
            rush = rng.rand() < 0.15
            req = add_workdays(odate, int(rng.randint(1, 4)) if rush else int(rng.randint(5, 11)))
            add_order(odate, cid, req, int(rng.choice([1, 1, 1, 2])), rush, allow_new=req >= d0)
        if odate.weekday() == 0:   # planted: the largest customer sends 3-day orders every Monday (FFG-1, early in the week)
            for k in range(8 if odate < d0 else 18):
                add_order(odate, "BC-01", add_workdays(odate, 3), 1, True, False,
                          forced=[(rsc[(k * 5 + odate.day) % len(rsc)], 4000.0 if odate < d0 else 7000.0)])
    # ---- 2. call-offs already booked for the next weeks (the order book runs about 4 weeks ahead)
    for _ in range(70):
        odate = add_workdays(d0, -int(rng.randint(0, 10)))
        cid = f"BC-{int(rng.choice(40, p=weight)) + 1:02d}"
        add_order(odate, cid, add_workdays(d0, int(rng.randint(11, 21))), 1, False, True)

    # ---- 3. planted: two new dies arrive late, pushing their confirmed orders past promise (one of them 4 days late)
    late_dies = []
    line_of = {x["work_order_id"]: x for x in lines}
    for po in pos:
        if po["item_id"].startswith("DIE") and len(late_dies) < 2:
            ln = line_of[po["order_id"]]
            prom = pd.Timestamp(ln["promise_date"]).date()
            if ln["line_status"] == "Confirmed" and add_workdays(d0, 4) <= prom <= add_workdays(d0, 12):
                slip = 4 if not late_dies else 3
                po["promised_date"] = _iso(add_workdays(prom, slip - 1))   # it lands after the promise: the order ships ~slip days late
                late_dies.append((po["item_id"], po["order_id"], slip))

    # sheets and tooling due before today have arrived: they are stock now, not open purchase orders
    onhand_add: dict[str, float] = {}
    keep = []
    for po in pos:
        if pd.Timestamp(po["promised_date"]).date() < d0:
            onhand_add[po["item_id"]] = onhand_add.get(po["item_id"], 0.0) + float(po["qty_open"])
        else:
            keep.append(po)
    pos[:] = keep
    for it in items:
        if it["item_id"] in onhand_add:
            it["on_hand"] = float(it["on_hand"]) + onhand_add[it["item_id"]]

    # ---- 4. crews and skills (planted gap: no setup-qualified operator on SFG-1 on the afternoon shift)
    operators, skills = [], []
    for k in range(24):
        home = wc_ids[k % 7] if k % 12 != 11 else "BND-1"
        operators.append(dict(operator_id=f"OP-{k + 1:02d}", name=f"{FIRST_NAMES[k]} {LAST_NAMES[(k * 7) % 24]}",
                              shift="Day" if k < 12 else "Afternoon", home_wc_id=home, hourly_wage=float(28 + (k % 5) * 1.5), active=True))
        skills.append(dict(operator_id=f"OP-{k + 1:02d}", wc_id=home, skill_level=4 if k % 4 == 0 else 3))
        for other in rng.choice([w for w in wc_ids if w != home], size=2, replace=False):
            skills.append(dict(operator_id=f"OP-{k + 1:02d}", wc_id=str(other), skill_level=int(rng.choice([1, 2, 3], p=[0.4, 0.4, 0.2]))))
    aft = {o["operator_id"] for o in operators if o["shift"] == "Afternoon"}
    for sk in skills:
        if sk["wc_id"] == "SFG-1" and sk["operator_id"] in aft and sk["skill_level"] >= 3:
            sk["skill_level"] = 2
    shift_of = {o["operator_id"]: o["shift"] for o in operators}
    skilled: dict[str, list[str]] = {}
    for sk in skills:
        if sk["skill_level"] >= 3:
            skilled.setdefault(sk["wc_id"], []).append(sk["operator_id"])

    # ---- 5. job log: per machine and day; RDC-1 runs in due-date order (planted), the others by colour, flute and size
    by_day: dict[tuple[str, date], list] = {}
    for a in actuals:
        wo = a["work_order_id"]
        iid, fam, _ = wo_route[wo]
        ops = route[fam]
        done = pd.Timestamp(a["completed_date"]).date()
        due = line_of[wo]["promise_date"]
        for k, w in enumerate(ops):
            by_day.setdefault((w, add_workdays(done, -(len(ops) - 1 - k))), []).append((wo, iid, a["qty_produced"], due))
    jobs = []
    for (w, day), runs in sorted(by_day.items(), key=lambda x: (x[0][1], x[0][0])):
        if w == "RDC-1":
            runs = sorted(runs, key=lambda r: (r[3], r[0]))
        else:
            runs = sorted(runs, key=lambda r: (_darkest(spec_d[r[1]]["inks"]), spec_d[r[1]]["wall"], spec_d[r[1]]["flute"],
                                               spec_d[r[1]]["length_in"], r[0]))
        t, prev = 6 * 60.0, None
        humid = HUMID[0] <= day <= HUMID[1]
        for wo, iid, qty, _ in runs:
            nxt = dict(spec_d[iid], item_id=iid)
            su = setup_minutes(prev, nxt, w, mx) if w in mx else std_setup[w] * 60
            su = round(su * float(rng.uniform(0.92, 1.12)), 1)
            run = round(qty / (speed[w] * 0.82) * 60, 1)
            waste = round(qty * (float(rng.uniform(0.015, 0.04)) + (0.04 if (humid and w == "FFG-2") else 0.0)))
            shift = "Day" if t < 14 * 60 else "Afternoon"
            ok = [o for o in skilled.get(w, []) if shift_of[o] == shift] or skilled.get(w, ["OP-01"])
            jobs.append(dict(job_id=f"J-{len(jobs) + 1:05d}", work_order_id=wo, item_id=iid, wc_id=w, start=_ts(day, t),
                             end=_ts(day, min(t + su + run, 23 * 60 + 59)), shift=shift, setup_min=su, run_min=run, good_pcs=qty,
                             waste_pcs=float(waste), operator_id=str(rng.choice(ok))))
            t += su + run
            prev = nxt
    jdf = pd.DataFrame(jobs)
    for a in actuals:
        iid = wo_route[a["work_order_id"]][0]
        sheets = a["qty_produced"] / max(1, int(spec_d[iid]["ups"])) * float(rng.uniform(1.03, 1.08))
        std = sum(std_setup[w] + a["qty_produced"] / speed[w] for w in route[fam_of[iid]])   # routing hours
        a["actual_hours"] = round(std * (1.2 if rng.rand() < 0.05 else float(rng.normal(1.02, 0.03))), 2)
        a["material_issued"] = round(sheets * (0.42 if spec_d[iid]["flute"] != "BC" else 0.78), 2)

    # ---- 6. shift log: a row per shift and machine, plus a row per extra downtime event (each event counts in the Pareto)
    jdf["day"] = jdf["start"].str.slice(0, 10)
    slog = []
    hourly = [dict(date=_iso(d0), hour=h, wc_id=w, planned_hours=1.0, earned_hours=round(float(rng.uniform(0.7, 1.0)), 2))
              for w in wc_ids if w != "BND-1" for h in range(6, 12)]
    earned_today = pd.DataFrame(hourly).groupby("wc_id")["earned_hours"].sum().to_dict()
    for day in workdays:
        for shift in ("Day", "Afternoon"):
            if day == d0 and shift == "Afternoon":
                continue   # today: only the day shift so far (6:00 to 12:00)
            for w in wc_ids:
                if w == "BND-1":
                    continue
                if day == d0:
                    slog.append(dict(date=_iso(day), shift=shift, wc_id=w, order_id="", planned_hours=6.0,
                                     earned_hours=round(earned_today.get(w, 5.0), 2), actual_hours=6.0, overtime_hours=0.0,
                                     people_needed=crew[w], people_assigned=crew[w], downtime_min=0.0, downtime_reason=""))
                    continue
                sel = jdf[(jdf["day"] == day.isoformat()) & (jdf["wc_id"] == w) & (jdf["shift"] == shift)]
                std_h = float((sel["run_min"].sum() + len(sel) * std_setup[w] * 60) / 60.0)
                humid = HUMID[0] <= day <= HUMID[1]
                evs = []
                for _ in range(int(rng.poisson(3.0 if (humid and w == "FFG-2") else 0.85))):
                    cat = "Feed jam" if (humid and w == "FFG-2" and rng.rand() < 0.8) else str(rng.choice(DOWNTIME, p=DOWNTIME_P))
                    evs.append((cat, float(rng.choice([10, 20, 30, 45, 60, 90, 120]))))
                first = evs[0] if evs else ("", 0.0)
                slog.append(dict(date=_iso(day), shift=shift, wc_id=w, order_id=sel["work_order_id"].iloc[0] if len(sel) else "",
                                 planned_hours=8.0, earned_hours=round(min(std_h, 8.0), 2), actual_hours=8.0, overtime_hours=0.0,
                                 people_needed=crew[w], people_assigned=crew[w] - (1 if rng.rand() < 0.06 else 0),
                                 downtime_min=first[1], downtime_reason=first[0]))
                for cat, mins in evs[1:]:
                    slog.append(dict(date=_iso(day), shift=shift, wc_id=w, order_id="", planned_hours=0.0, earned_hours=0.0,
                                     actual_hours=0.0, overtime_hours=0.0, people_needed=0, people_assigned=0, downtime_min=mins,
                                     downtime_reason=cat))
        if day.weekday() == 0 and day < d0:   # the Monday rush is caught up with Saturday overtime on FFG-1
            slog.append(dict(date=_iso(day + timedelta(days=5)), shift="Day", wc_id="FFG-1", order_id="", planned_hours=0.0,
                             earned_hours=4.0, actual_hours=5.0, overtime_hours=5.0, people_needed=3, people_assigned=3,
                             downtime_min=0.0, downtime_reason=""))

    # ---- 7. quality, safety, countermeasures, ERP items, actions
    defects = ["Warp", "Crush", "Print register", "Glue failure", "Wrong count"]
    causes = {"Warp": "Sheets stored in the humid dock", "Crush": "Pallet pattern and strapping tension",
              "Print register": "Plate mounting", "Wrong count": "Counter-ejector setting"}
    qual = []
    for k in range(60):
        j = jobs[int(rng.randint(len(jobs)))]
        glue = k % 6 == 0
        dfx = "Glue failure" if glue else str(rng.choice(defects, p=[0.3, 0.25, 0.25, 0.05, 0.15]))
        insp = int(rng.randint(200, 1200))
        root = "Glue lot GL-2611 low tack (supplier lot)" if glue else causes.get(dfx, "")
        if not glue and rng.rand() < 0.25:
            root = "Customer complaint: " + root
        qual.append(dict(event_id=f"QE-{k + 1:03d}", date=j["start"][:10], wc_id="SFG-1" if glue else j["wc_id"], order_id=j["work_order_id"],
                         inspected=insp, passed=insp - int(rng.randint(5, 60)), defect_type=dfx, rework_hours=round(float(rng.uniform(0, 3)), 1),
                         scrap_cost=round(float(rng.uniform(40, 600)), 2), capa_status="Closed" if k < 50 else "Root cause",
                         capa_owner="Quality lead", root_cause=root))
    safety = [dict(event_id=f"SE-{k + 1:02d}", date=_iso(add_workdays(d0, -int(rng.randint(1, 50)))), wc_id=str(rng.choice(wc_ids)),
                   shift=str(rng.choice(["Day", "Afternoon"])), severity=str(rng.choice(["Near miss", "Hazard fixed", "First aid"], p=[0.6, 0.3, 0.1])),
                   description=desc, status="Closed" if k else "Open")
              for k, desc in enumerate(["Strapping band snapped near an operator", "Forklift reversing at dock door 2",
                                        "Ink spill at the FFG-2 wash station", "Unguarded nip point reported on SFG-1",
                                        "Pallet stacked over the height limit"])]
    cms = [dict(cm_id="CM-01", date=_iso(add_workdays(d0, -6)), tier="Quality", wc_id="SFG-1", issue="Glue failures on crash-lock trays",
                root_cause="Glue lot GL-2611 low tack", countermeasure="Quarantine the lot; test tack on each new lot", owner="Quality lead",
                due_date=_iso(add_workdays(d0, 2)), status="In progress"),
           dict(cm_id="CM-02", date=_iso(add_workdays(d0, -3)), tier="Delivery", wc_id="FFG-1", issue="Monday rush overloads FFG-1",
                root_cause="Largest customer orders on a 3-day lead every Monday", countermeasure="Agree a weekly forecast; pre-order sheets",
                owner="Customer service lead", due_date=_iso(add_workdays(d0, 5)), status="Open")]
    erp = [dict(tx_id=f"ERP-{k + 1:02d}", created_date=_iso(add_workdays(d0, -int(rng.randint(1, 6)))), order_id=jobs[-(k + 1)]["work_order_id"],
                wc_id=jobs[-(k + 1)]["wc_id"], kind=kind, hours_var=round(float(rng.uniform(-1, 2)), 1), cost_var=round(float(rng.uniform(50, 800)), 2),
                owner="Shift supervisor", status="Open") for k, kind in enumerate(["Unposted completion", "Missing clock-out", "Material scrap variance"])]
    actions = [dict(action_id="ACT-01", area="Materials", order_id=late_dies[0][1] if late_dies else "",
                    action=f"Chase {late_dies[0][0] if late_dies else 'the new die'} with Ridgeview Die & Plate", owner="Buyer",
                    due_date=_iso(add_workdays(d0, 1)), status="Open", impact_note="The die is late: its order goes past promise")]

    return Dataset(
        settings=s, orders=normalize("orders", pd.DataFrame(orders)), items=normalize("items", pd.DataFrame(items)),
        bom=normalize("bom", pd.DataFrame(bom)), suppliers=normalize("suppliers", suppliers),
        purchase_orders=normalize("purchase_orders", pd.DataFrame(pos)), work_centers=normalize("work_centers", wcs),
        routings=normalize("routings", routings), capacity_calendar=normalize("capacity_calendar", calendar),
        operators=normalize("operators", pd.DataFrame(operators)), skills=normalize("skills", pd.DataFrame(skills)),
        shift_log=normalize("shift_log", pd.DataFrame(slog)), hourly_output=normalize("hourly_output", pd.DataFrame(hourly)),
        quality_events=normalize("quality_events", pd.DataFrame(qual)), safety_events=normalize("safety_events", pd.DataFrame(safety)),
        erp_variances=normalize("erp_variances", pd.DataFrame(erp)), countermeasures=normalize("countermeasures", pd.DataFrame(cms)),
        actions=normalize("actions", pd.DataFrame(actions)), customers=normalize("customers", customers),
        sales_orders=normalize("sales_orders", pd.DataFrame(heads)), order_lines=normalize("order_lines", pd.DataFrame(lines)),
        promise_log=normalize("promise_log", pd.DataFrame(plog)), order_events=normalize("order_events", pd.DataFrame(events)),
        wo_actuals=normalize("wo_actuals", pd.DataFrame(actuals)),
        sku_specs=normalize("sku_specs", pd.DataFrame([dict(v, item_id=k) for k, v in spec_d.items()])),
        changeover_matrix=normalize("changeover_matrix", mx_df), job_log=normalize("job_log", jdf.drop(columns=["day"])),
    )
