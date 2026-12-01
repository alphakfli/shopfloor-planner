"""Planning workbench: try actions on a draft of the plan, compare it with the published plan, check an urgent order.

A draft is a list of actions. Each action changes the inputs of one schedule run, never the data file:

* ``rank``          run an order first (rank 1 = first among ranked orders)
* ``pin``           pin an order (or one of its work centres) to a start date
* ``hold``          hold an order until a date (it starts no earlier)
* ``allow_ot``      let an order use overtime up to the work centre's weekly overtime limit
* ``overtime``      authorise extra overtime hours on a work centre for a date range (outside the OT policy)
* ``subcontract``   send one operation of an order to the vendor (weekly vendor limit and turnaround apply)
* ``urgent_order``  add a new order (its product family must already have a routing)
* ``downtime``      a work centre is down (breakdown or maintenance) for a date range: capacity drops to a % of normal
* ``move_wc``       run an order's operation on another work centre of the same department (one that can run the item)
* ``standard``      an approved labour standard (Kaizen & standard work): new run hours, or setup hours scaled
* ``crew``          an approved line rebalance: the crew size of a routing step

``evaluate`` runs MRP and the scheduler only (no levelling analysis), so one evaluation takes about a second.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta

import pandas as pd

from shopfloor.bom_mrp import MRPResult, run_mrp
from shopfloor.exchange import apply_material_status
from shopfloor.models import COMPLETED_STATUS, Dataset, Settings, normalize
from shopfloor.scheduler import ScheduleConfig, ScheduleResult, run_schedule

ACTION_LABELS = {
    "rank": "Run an order first",
    "pin": "Pin an order to a start date",
    "hold": "Hold an order until a date",
    "allow_ot": "Allow overtime for an order",
    "overtime": "Authorise overtime on a work centre",
    "subcontract": "Subcontract an operation",
    "urgent_order": "Add an urgent order",
    "downtime": "Work centre down (breakdown)",
    "move_wc": "Move an operation to another work centre",
    "standard": "Approve a labour standard",
    "crew": "Change the crew of a routing step",
}


@dataclass
class Action:
    kind: str
    params: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        p = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in self.params.items()}
        return {"kind": self.kind, "params": p}

    @staticmethod
    def from_dict(d: dict) -> Action:
        return Action(str(d["kind"]), dict(d.get("params", {})))


@dataclass
class Evaluation:
    data: Dataset
    mrp: MRPResult
    schedule: ScheduleResult
    kpis: dict
    warnings: list[str] = field(default_factory=list)


def _add_row(name: str, df: pd.DataFrame, row: dict) -> pd.DataFrame:
    """Append one row and normalise (no concat with an empty frame, which pandas warns about)."""
    new = pd.DataFrame([row])
    if df.empty:
        return normalize(name, new)
    return normalize(name, pd.concat([df, new.dropna(axis=1, how="all")], ignore_index=True))


def _d(v) -> date | None:
    if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "":
        return None
    t = pd.to_datetime(v, errors="coerce")
    return None if pd.isna(t) else t.date()


def family_item(data: Dataset, family: str) -> str:
    """Finished item used for a new order of a family: the item most often ordered for it."""
    o = data.orders[data.orders["product_family"] == family]
    return str(o["item_id"].mode().iloc[0]) if len(o) else ""


def describe(a: Action) -> str:
    p = a.params
    k = a.kind
    if k == "rank":
        return f"Run {p.get('order_id')} first (rank {int(p.get('rank', 1))})"
    if k == "pin":
        where = f" on {p['wc_id']}" if p.get("wc_id") else ""
        return f"Pin {p.get('order_id')}{where} to start {_d(p.get('date'))}"
    if k == "hold":
        return f"Hold {p.get('order_id')} until {_d(p.get('date'))}"
    if k == "allow_ot":
        return f"Allow overtime for {p.get('order_id')}"
    if k == "overtime":
        days = "weekdays" if p.get("weekdays_only", True) else "every day"
        return (f"{float(p.get('hours_per_day', 0)):g} h overtime a day on {p.get('wc_id')}, "
                f"{_d(p.get('date_from'))} to {_d(p.get('date_to'))} ({days})")
    if k == "subcontract":
        return f"Subcontract {p.get('order_id')} operation {int(p.get('seq', 0))}"
    if k == "move_wc":
        return f"Run {p.get('order_id')} on {p.get('to_wc')} instead of {p.get('from_wc')}"
    if k == "downtime":
        pct = float(p.get("available_pct", 0))
        what = "down" if pct <= 0 else f"at {pct:g}% capacity"
        return (f"{p.get('wc_id')} {what} {_d(p.get('date_from'))} to {_d(p.get('date_to'))}"
                + (f" ({p['reason']})" if p.get("reason") else ""))
    if k == "standard":
        from shopfloor.standard_work import step_label
        what = step_label(p.get("product_family", ""), int(p.get("seq", 0)), p.get("wc_id", ""), p.get("standard_kind", "run"))
        if p.get("standard_kind") == "setup":
            return f"Standard {p.get('standard_id')}: {what}, setup x {float(p.get('setup_factor', 1)):.2f}"
        return (f"Standard {p.get('standard_id')}: {what}, {float(p.get('run_hours_per_unit', 0)) * 3600:.2f} s per unit, "
                f"crew {int(p.get('crew_size', 0))}")
    if k == "crew":
        return f"Crew of {p.get('product_family')} op {int(p.get('seq', 0))}: {int(p.get('crew_size', 0))} people"
    if k == "urgent_order":
        return (f"Urgent order {p.get('order_id')}: {float(p.get('qty', 0)):g} x {p.get('product_family')} "
                f"for {p.get('customer')}, due {_d(p.get('due_date'))}, priority {int(p.get('priority', 1))}")
    return k


def validate(a: Action, data: Dataset) -> str | None:
    """A message when the action cannot apply to this data, else None."""
    p = a.params
    known = set(data.orders["order_id"])
    if a.kind in ("rank", "pin", "hold", "allow_ot", "subcontract") and p.get("order_id") not in known:
        return f"Order {p.get('order_id')} is not in the plan."
    if a.kind in ("pin", "hold") and _d(p.get("date")) is None:
        return "A date is needed."
    if a.kind == "overtime":
        if p.get("wc_id") not in set(data.work_centers["wc_id"]):
            return f"Work centre {p.get('wc_id')} is not in the plan."
        if _d(p.get("date_from")) is None or _d(p.get("date_to")) is None or float(p.get("hours_per_day", 0)) <= 0:
            return "Overtime needs a date range and hours per day above 0."
    if a.kind == "move_wc":
        if p.get("order_id") not in known:
            return f"Order {p.get('order_id')} is not in the plan."
        o = data.orders.set_index("order_id").loc[p["order_id"]]
        wcs = data.work_centers.set_index("wc_id")
        ops = data.routings[data.routings["product_family"] == o["product_family"]]
        if p.get("from_wc") not in set(ops["wc_id"]):
            return f"{p['order_id']} has no operation on {p.get('from_wc')}."
        if p.get("to_wc") not in wcs.index:
            return f"Work centre {p.get('to_wc')} is not in the plan."
        if wcs.loc[p["to_wc"], "department"] != wcs.loc[p["from_wc"], "department"]:
            return f"{p['to_wc']} is not in the same department as {p['from_wc']}."
        from shopfloor.sequencing import can_run  # local: sequencing imports this module's neighbours
        ok, why = can_run(data, str(o["item_id"]), p["to_wc"])
        if not ok:
            return why
    if a.kind == "downtime":
        if p.get("wc_id") not in set(data.work_centers["wc_id"]):
            return f"Work centre {p.get('wc_id')} is not in the plan."
        d0, d1 = _d(p.get("date_from")), _d(p.get("date_to"))
        if d0 is None or d1 is None or d1 < d0:
            return "Downtime needs a date range (from on or before to)."
        if not 0 <= float(p.get("available_pct", 0)) < 100:
            return "Capacity left must be from 0 to 99%."
    if a.kind == "subcontract":
        o = data.orders.set_index("order_id").loc[p["order_id"]]
        rt = data.routings[(data.routings["product_family"] == o["product_family"]) & (data.routings["seq"] == int(p.get("seq", 0)))]
        if rt.empty:
            return f"{p['order_id']} has no operation {p.get('seq')}."
        wc = data.work_centers.set_index("wc_id").loc[rt.iloc[0]["wc_id"]]
        if not bool(wc["subcontract_capable"]):
            return f"{rt.iloc[0]['wc_id']} cannot subcontract (subcontract_capable is off)."
    if a.kind in ("standard", "crew"):
        fam, wc = str(p.get("product_family", "")), str(p.get("wc_id", ""))
        rt = data.routings
        if fam:
            if ((rt["product_family"] == fam) & (rt["seq"] == int(p.get("seq", 0)))).sum() == 0:
                return f"{fam} has no operation {p.get('seq')}."
        elif wc not in set(rt["wc_id"]):
            return f"No routing step runs on {wc}."
        if a.kind == "crew" and int(p.get("crew_size", 0)) < 1:
            return "The crew must be at least 1."
        if a.kind == "standard" and p.get("standard_kind") != "setup" and float(p.get("run_hours_per_unit", 0)) <= 0:
            return "The standard needs run hours above 0."
    if a.kind == "urgent_order":
        if not str(p.get("order_id", "")).strip():
            return "The urgent order needs an order number."
        if p.get("order_id") in known:
            return f"Order {p.get('order_id')} already exists."
        if p.get("product_family") not in set(data.routings["product_family"]):
            return f"Product family {p.get('product_family')} has no routing."
        if float(p.get("qty", 0)) <= 0 or _d(p.get("due_date")) is None:
            return "The urgent order needs a quantity above 0 and a due date."
    return None


def apply_actions(data: Dataset, actions: list[Action]) -> tuple[Dataset, dict, list[str]]:
    """The draft's inputs: a copy of the data plus ScheduleConfig fields. Invalid actions are skipped with a warning."""
    warnings: list[str] = []
    orders = data.orders.copy()
    ovr = data.overrides.copy()
    ms = data.material_status.copy()
    cal = data.capacity_calendar.copy()
    rts = data.routings.copy()
    mx = data.changeover_matrix.copy()
    hold: dict[str, date] = {}
    extra: dict[tuple[str, date], float] = {}
    subs: set[tuple[str, int]] = set()
    as_of = data.settings.as_of_date
    n = 0
    # urgent orders first (later actions can refer to them), then standards and crews (they change the routings)
    for a in sorted(actions, key=lambda x: {"urgent_order": 0, "standard": 1, "crew": 1}.get(x.kind, 2)):
        cur = replace(data, orders=orders, routings=rts)
        msg = validate(a, cur)
        if msg:
            warnings.append(f"Skipped: {describe(a)}. {msg}")
            continue
        p = a.params
        if a.kind == "urgent_order":
            fam = p["product_family"]
            row = {
                "order_id": p["order_id"], "customer": p.get("customer", ""), "project_name": p.get("project_name", "Urgent order"),
                "item_id": p.get("item_id") or family_item(data, fam), "product_family": fam,
                "colour_group": p.get("colour_group", "Standard White"), "qty": float(p["qty"]),
                "priority": int(p.get("priority", 1)), "order_date": as_of, "design_ready_date": as_of,
                "design_approved": True, "planned_release_date": as_of, "due_date": _d(p["due_date"]),
                "sell_price": float(p.get("sell_price", 0)), "penalty_per_day": float(p.get("penalty_per_day", 0)),
                "status": "Open", "from_seq": int(data.routings.loc[data.routings["product_family"] == fam, "seq"].min()),
                "notes": "Urgent order (planning workbench)",
            }
            orders = _add_row("orders", orders, row)
            mat = _d(p.get("material_ready"))
            if mat is not None:
                ms = _add_row("material_status", ms, {
                    "order_id": p["order_id"], "ctb_status": "Clear to build" if mat <= as_of else "Late",
                    "material_ready_date": mat, "gating_part": "" if mat <= as_of else "Entered with the urgent order",
                    "kit_lines_short": 0, "as_of_date": as_of})
        elif a.kind in ("rank", "pin", "allow_ot"):
            oid = p["order_id"]
            n += 1
            if a.kind == "rank" or (a.kind == "pin" and not p.get("wc_id")):
                ovr = ovr[~((ovr["order_id"] == oid) & (ovr["wc_id"] == ""))]       # the draft's rank or pin wins
            prev = ovr[(ovr["order_id"] == oid) & ovr["active"]]
            ovr = _add_row("overrides", ovr, {
                "override_id": f"WB-{n}", "order_id": oid,
                "wc_id": p.get("wc_id", "") if a.kind == "pin" else "",
                "pinned_date": _d(p.get("date")) if a.kind == "pin" else None,
                "priority_rank": int(p.get("rank", 1)) if a.kind == "rank" else (int(prev["priority_rank"].min()) if len(prev) else 50),
                "allow_overtime": a.kind == "allow_ot" or (len(prev) > 0 and bool(prev["allow_overtime"].any())),
                "note": describe(a), "active": True})
        elif a.kind == "hold":
            hold[p["order_id"]] = _d(p["date"])
        elif a.kind == "overtime":
            d0, d1 = _d(p["date_from"]), _d(p["date_to"])
            d = d0
            while d <= d1:
                if d.weekday() < 5 or not p.get("weekdays_only", True):
                    extra[(p["wc_id"], d)] = extra.get((p["wc_id"], d), 0.0) + float(p["hours_per_day"])
                d += timedelta(days=1)
        elif a.kind == "subcontract":
            subs.add((p["order_id"], int(p["seq"])))
        elif a.kind == "move_wc":
            m = orders["order_id"] == p["order_id"]
            fam = str(orders.loc[m, "product_family"].iloc[0])
            new_fam = f"{fam} @ {p['to_wc']}"
            if new_fam not in set(rts["product_family"]):
                clone = rts[rts["product_family"] == fam].copy()
                clone["product_family"] = new_fam
                moved = clone["wc_id"] == p["from_wc"]
                clone.loc[moved, "wc_id"] = p["to_wc"]
                peer = rts[rts["wc_id"] == p["to_wc"]]
                if len(peer):   # run at the target machine's own rates
                    for col in ("setup_hours", "run_hours_per_unit", "labour_hours_per_unit"):
                        clone.loc[moved, col] = float(peer[col].median())
                rts = pd.concat([rts, clone], ignore_index=True)
            orders.loc[m, "product_family"] = new_fam
        elif a.kind == "standard":
            from shopfloor.standard_work import apply_standard
            rts, mx = apply_standard(rts, mx, p)
        elif a.kind == "crew":
            from shopfloor.standard_work import apply_crew
            rts = apply_crew(rts, data.work_centers, p)
        elif a.kind == "downtime":
            d = _d(p["date_from"])
            while d <= _d(p["date_to"]):
                cal = _add_row("capacity_calendar", cal, {
                    "date": d, "wc_id": p["wc_id"], "day_type": "Maintenance", "available_pct": float(p.get("available_pct", 0)),
                    "overtime_hours": 0.0, "reason": p.get("reason") or "Breakdown (planning workbench)"})
                d += timedelta(days=1)
    out = replace(data, orders=orders, overrides=ovr, material_status=ms, capacity_calendar=cal, routings=rts,
                  changeover_matrix=mx)
    cfg_kw = dict(hold_until=hold or None, extra_ot=extra or None, force_subcontract=subs or None)
    return out, cfg_kw, warnings


def evaluate(data: Dataset, scenario=None, actions: list[Action] | None = None, frozen_ops: pd.DataFrame | None = None,
             respect_frozen_zone: bool = True) -> Evaluation:
    """Schedule the data with the draft's actions; KPIs comparable across drafts."""
    s = Settings(**vars(data.settings))
    d2, cfg_kw, warnings = apply_actions(data, actions or [])
    mrp, _ = apply_material_status(run_mrp(d2, s, supplier_delay=getattr(scenario, "supplier_delay", {}) or {},
                                           expedite_pos=bool(getattr(scenario, "expedite_pos", False))), d2, s)
    cfg = ScheduleConfig(
        dispatch_rule=getattr(scenario, "dispatch_rule", "Priority then Due Date"),
        level_load=bool(getattr(scenario, "level_load", False)),
        batch_setups=bool(getattr(scenario, "batch_setups", False)),
        rebalance_operators=bool(getattr(scenario, "rebalance_operators", False)),
        overtime_cap_pct=float(getattr(scenario, "overtime_cap_pct", 0.0)),
        overtime_trigger=getattr(scenario, "overtime_trigger", None) or s.overtime_trigger,
        subcontract_overflow=bool(getattr(scenario, "subcontract_overflow", False)),
        respect_frozen_zone=respect_frozen_zone,
        frozen_plan_ops=frozen_ops,
        **cfg_kw,
    )
    sched = run_schedule(d2, mrp, s, cfg)
    sk = sched.kpis
    extra_cost = float(sk.get("overtime_cost", 0.0)) + float(sk.get("subcontract_cost", 0.0)) + float(mrp.expedite_cost_used)
    kpis = dict(
        otd_pct=float(sk.get("otd_pct", 100.0)), orders_late=int(sk.get("orders_late", 0)),
        orders_beyond_horizon=int(sk.get("orders_beyond_horizon", 0)), total_late_days=int(sk.get("total_late_days", 0)),
        penalty_exposure=float(sk.get("penalty_exposure", 0.0)), overtime_hours=float(sk.get("total_overtime_hours", 0.0)),
        subcontract_hours=float(sk.get("total_subcontract_hours", 0.0)), extra_cost=round(extra_cost, 2),
        peak_util_pct=float(sk.get("peak_util_pct", 0.0)), active_orders=int(sk.get("active_orders", 0)),
    )
    kpis["total_cost"] = round(kpis["penalty_exposure"] + kpis["extra_cost"], 2)
    return Evaluation(d2, mrp, sched, kpis, warnings)


KPI_ROWS = [  # key, label, better when
    ("otd_pct", "On-time delivery (%)", "higher"),
    ("orders_late", "Late orders", "lower"),
    ("total_late_days", "Late days in total", "lower"),
    ("orders_beyond_horizon", "Beyond horizon", "lower"),
    ("penalty_exposure", "Penalty exposure", "lower"),
    ("extra_cost", "Extra spend (overtime, subcontract, expedite)", "lower"),
    ("total_cost", "Penalty + extra spend", "lower"),
    ("overtime_hours", "Overtime hours", "lower"),
    ("subcontract_hours", "Subcontract hours", "lower"),
]


def compare(base: Evaluation, others: dict[str, Evaluation]) -> pd.DataFrame:
    """One row per KPI: the base and each draft side by side."""
    rows = []
    for key, label, better in KPI_ROWS:
        r = {"kpi": label, "better": better, "Published": base.kpis[key]}
        for name, ev in others.items():
            r[name] = ev.kpis[key]
        rows.append(r)
    return pd.DataFrame(rows)


def movers(base: Evaluation, draft: Evaluation) -> pd.DataFrame:
    """Orders whose finish or status changes in the draft, biggest change first. Negative shift = earlier."""
    cols = ["order_id", "customer", "due_date", "scheduled_finish", "schedule_status"]
    b = base.schedule.orders
    d = draft.schedule.orders
    b = b[b["status"] != COMPLETED_STATUS][cols]
    d = d[d["status"] != COMPLETED_STATUS][cols]
    m = d.merge(b[["order_id", "scheduled_finish", "schedule_status"]], on="order_id", how="left", suffixes=("", "_published"))
    fin, pub = pd.to_datetime(m["scheduled_finish"]), pd.to_datetime(m["scheduled_finish_published"])
    m["shift_days"] = (fin - pub).dt.days
    new = m["scheduled_finish_published"].isna() & m["schedule_status_published"].isna()
    changed = new | (m["schedule_status"] != m["schedule_status_published"]) | (m["shift_days"].fillna(0) != 0) | (fin.isna() != pub.isna())
    m = m[changed].copy()
    m["change"] = [
        "New order" if nw else ("Earlier" if (s_ or 0) < 0 else ("Later" if (s_ or 0) > 0 else "Status"))
        for nw, s_ in zip(new[changed], m["shift_days"], strict=False)
    ]
    m = m.rename(columns={"scheduled_finish": "finish_draft", "scheduled_finish_published": "finish_published",
                          "schedule_status": "status_draft", "schedule_status_published": "status_published"})
    out = m[["order_id", "customer", "due_date", "finish_published", "finish_draft", "shift_days", "status_published",
             "status_draft", "change"]]
    return out.reindex(out["shift_days"].abs().sort_values(ascending=False, na_position="first").index).reset_index(drop=True)


def frozen_moves(draft: Evaluation, frozen_ops: pd.DataFrame | None, data: Dataset) -> pd.DataFrame:
    """Frozen operations of the published plan that the draft would move."""
    if frozen_ops is None or frozen_ops.empty:
        return pd.DataFrame(columns=["order_id", "seq", "wc_id", "published_start", "draft_start"])
    cut = pd.Timestamp(data.settings.as_of_date + timedelta(days=int(data.settings.frozen_days)))
    # a sub-assembly operation can share an order, seq and work centre with a top-level one: key on work_item too
    key = ["order_id", "work_item", "seq", "wc_id"] if "work_item" in frozen_ops.columns else ["order_id", "seq", "wc_id"]
    f = frozen_ops[pd.to_datetime(frozen_ops["start_date"]) <= cut][key + ["start_date"]]
    d = draft.schedule.operations[key + ["start_date"]]
    m = f.merge(d, on=key, how="left", suffixes=("_pub", "_draft"))
    m = m[pd.to_datetime(m["start_date_pub"]) != pd.to_datetime(m["start_date_draft"])]
    return m.rename(columns={"start_date_pub": "published_start", "start_date_draft": "draft_start"}).reset_index(drop=True)


def _order_result(ev: Evaluation, oid: str) -> dict:
    o = ev.schedule.orders.set_index("order_id").loc[oid]
    fin = o["scheduled_finish"]
    return dict(finish=None if pd.isna(fin) else pd.Timestamp(fin).date(), status=str(o["schedule_status"]),
                start=None if pd.isna(o["scheduled_start"]) else pd.Timestamp(o["scheduled_start"]).date())


def urgent_order_check(data: Dataset, scenario, order: dict, base_actions: list[Action] | None = None,
                       frozen_ops: pd.DataFrame | None = None) -> dict:
    """Can we take this order, and by when? Three options, each with the actions that produce it.

    1. Fit in free capacity: lowest priority, nobody else moves.
    2. Top priority: run it first; others may slip.
    3. Requested date at least cost: top priority plus overtime for it, then subcontracting its subcontract-capable
       operations, stopping at the first combination that meets the requested date.
    """
    base_actions = list(base_actions or [])
    oid = order["order_id"]
    due = _d(order["due_date"])
    err = validate(Action("urgent_order", order), replace(data, orders=apply_actions(data, base_actions)[0].orders))
    if err:
        return {"error": err}
    base = evaluate(data, scenario, base_actions, frozen_ops)

    def option(name: str, acts: list[Action], note: str) -> dict:
        ev = evaluate(data, scenario, base_actions + acts, frozen_ops)
        r = _order_result(ev, oid)
        mv = movers(base, ev)
        mv = mv[mv["order_id"] != oid]
        hurt = mv[mv["shift_days"].fillna(0) > 0]
        return dict(name=name, note=note, actions=acts, eval=ev, finish=r["finish"], start=r["start"], status=r["status"],
                    meets_due=r["finish"] is not None and r["finish"] <= due,
                    others_later=int(len(hurt)), others_late_days=int(hurt["shift_days"].sum()) if len(hurt) else 0,
                    extra_cost=round(ev.kpis["extra_cost"] - base.kpis["extra_cost"], 2),
                    penalty_change=round(ev.kpis["penalty_exposure"] - base.kpis["penalty_exposure"], 2), movers=mv)

    low = dict(order, priority=4)
    top = dict(order, priority=1)
    opts = [option("Fit in free capacity", [Action("urgent_order", low)], "Lowest priority: uses capacity nobody else needs."),
            option("Top priority", [Action("urgent_order", top), Action("rank", {"order_id": oid, "rank": 1})],
                   "Runs first at every work centre; other orders may slip.")]
    best = next((o for o in opts if o["meets_due"]), None)
    if best is None:
        acts = [Action("urgent_order", top), Action("rank", {"order_id": oid, "rank": 1}), Action("allow_ot", {"order_id": oid})]
        trial = option("Requested date at least cost", acts, "Top priority with overtime for this order.")
        if not trial["meets_due"]:
            rt = data.routings[data.routings["product_family"] == order["product_family"]].merge(
                data.work_centers[["wc_id", "subcontract_capable"]], on="wc_id")
            for seq in rt.loc[rt["subcontract_capable"], "seq"].astype(int).tolist():
                acts = acts + [Action("subcontract", {"order_id": oid, "seq": seq})]
                trial = option("Requested date at least cost", acts,
                               "Top priority, overtime for this order and subcontracting " +
                               ", ".join(f"op {a.params['seq']}" for a in acts if a.kind == "subcontract") + ".")
                if trial["meets_due"]:
                    break
        opts.append(trial)
        best = trial if trial["meets_due"] else None
    if best is not None:
        quote, basis = due, f"The requested date holds with '{best['name']}'."
    else:
        fins = [o["finish"] for o in opts if o["finish"] is not None]
        if fins:
            quote = min(fins) + timedelta(days=1)
            basis = "No option meets the requested date: quote the earliest finish plus one day of buffer."
        else:
            quote, basis = None, "The order does not fit in the planning horizon: add capacity or quote after the horizon."
    return {"options": opts, "quote_date": quote, "basis": basis, "base": base}
