"""Order Promise: order intake checks, ATP and CTP promise dates with levers, booking and the order book.

The customer side lives in ``sales_orders`` and ``order_lines``. A line made to order becomes a work order (a row in
``orders``) only when its promise is approved: Accept books it as a Planning workbench draft (an ``urgent_order`` action
plus any lever actions), proposed by the planner and approved by someone else. A line filled from stock never becomes a
work order; it is an allocation against projected stock (ATP). The scheduler itself is not changed: CTP asks it what-if
questions through ``workbench.evaluate``.

Dates: a promise date is the delivery (ship) date given to the customer. A work order must finish ``pack_ship_days``
working days before it, so the work order's ``due_date`` is the latest finish that keeps the promise.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from shopfloor.models import ACTIVE_ORDER_STATUSES, Dataset
from shopfloor.workbench import Action, Evaluation, apply_actions, evaluate, movers

LINE_STATUSES = ("Entered", "Validated", "Promised", "Confirmed", "Released", "In production", "Completed", "Shipped",
                 "Closed", "On hold", "Cancelled")
CLOSED_STATUSES = ("Shipped", "Closed", "Cancelled")
# lines whose promise holds stock or capacity
COMMITTED_STATUSES = ("Promised", "Confirmed", "Released", "In production", "Completed")
CONFIRMED_STATUSES = ("Confirmed", "Released", "In production", "Completed")
REASON_CODES = ("Capacity", "Material shortage", "Customer change", "Quality hold", "Engineering change", "Other")
CLASS_ORDER = {"A": 1, "B": 2, "C": 3}
ORDER_ENTRY_COLUMNS = ["order_id", "customer_id", "po_number", "order_date", "requested_date", "ship_to", "line_no",
                       "item_id", "qty", "uom"]


# --------------------------------------------------------------------------- small helpers
def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _d(v) -> date | None:
    if v is None or (isinstance(v, float) and pd.isna(v)) or (isinstance(v, str) and not v.strip()):
        return None
    t = pd.to_datetime(v, errors="coerce")
    return None if pd.isna(t) else t.date()


def add_workdays(d: date, n: int) -> date:
    """``d`` plus ``n`` working days (Mon-Fri); a weekend start moves to Monday first when n > 0."""
    step = 1 if n >= 0 else -1
    out = d
    left = abs(int(n))
    while left > 0:
        out += timedelta(days=step)
        if out.weekday() < 5:
            left -= 1
    if n > 0:
        while out.weekday() >= 5:
            out += timedelta(days=1)
    return out


def item_master(data: Dataset) -> pd.DataFrame:
    """Items with the Order Promise view: routing family (from items, else the family most ordered), BOM and routing."""
    it = data.items.copy()
    fam_from_orders = (data.orders[data.orders["product_family"] != ""].groupby("item_id")["product_family"]
                       .agg(lambda s: s.mode().iloc[0]) if len(data.orders) else pd.Series(dtype=str))
    it["product_family"] = [f if f else str(fam_from_orders.get(i, "")) for i, f in zip(it["item_id"], it["product_family"], strict=False)]
    routed = set(data.routings["product_family"])
    it["has_routing"] = it["product_family"].isin(routed) | it["item_id"].isin(routed)
    it["has_bom"] = it["item_id"].isin(set(data.bom["parent_item"]))
    it["make_to"] = it["make_to"].where(it["make_to"].isin(["Stock", "Order"]), "Order")
    return it


def customer_row(data: Dataset, customer_id: str) -> dict:
    c = data.customers[data.customers["customer_id"] == customer_id]
    if c.empty:
        return dict(customer_id=customer_id, name=customer_id, default_ship_to="", standard_lead_days=0,
                    priority_class="B", pack_ship_days=int(data.settings.default_pack_ship_days))
    return c.iloc[0].to_dict()


def _issue(line_no, check, severity, fld, message) -> dict:
    return dict(line_no=int(line_no), check=check, severity=severity, field=fld, message=message)


# --------------------------------------------------------------------------- 1. intake validation
def validate_order(data: Dataset, header: dict, lines: pd.DataFrame, sales_orders: pd.DataFrame | None = None,
                   order_lines: pd.DataFrame | None = None) -> pd.DataFrame:
    """Check one order before it can be promised. Errors block the promise; warnings let it through with a flag.

    ``header``: order_id, customer_id, po_number, order_date, requested_date, ship_to. ``lines``: line_no, item_id, qty,
    requested_date (blank = the header's). ``sales_orders`` / ``order_lines``: the order book, for duplicate and history
    checks (this order's own rows are ignored). Returns one row per finding: line_no (0 = header), check, severity, field,
    message.
    """
    sales_orders = data.sales_orders if sales_orders is None else sales_orders
    order_lines = data.order_lines if order_lines is None else order_lines
    oid = str(header.get("order_id", "")).strip()
    out: list[dict] = []
    other_so = sales_orders[sales_orders["order_id"] != oid]
    other_ln = order_lines[order_lines["order_id"] != oid]

    # Customer
    cid = str(header.get("customer_id", "")).strip()
    cust = data.customers[data.customers["customer_id"] == cid]
    if not oid:
        out.append(_issue(0, "Order", "error", "order_id", "The order needs an order number."))
    if cust.empty:
        out.append(_issue(0, "Customer", "error", "customer_id", f"Customer '{cid}' is not in the customer list."))
    else:
        c = cust.iloc[0]
        ship_to = str(header.get("ship_to", "")).strip()
        if ship_to and c["default_ship_to"] and ship_to != c["default_ship_to"]:
            out.append(_issue(0, "Customer", "warning", "ship_to", f"Ship-to '{ship_to}' differs from the default '{c['default_ship_to']}'."))

    # Duplicates (header)
    po = str(header.get("po_number", "")).strip()
    if po and len(other_so[(other_so["customer_id"] == cid) & (other_so["po_number"] == po)]):
        dup = other_so[(other_so["customer_id"] == cid) & (other_so["po_number"] == po)]["order_id"].iloc[0]
        out.append(_issue(0, "Duplicates", "error", "po_number", f"PO {po} from this customer already exists as {dup}."))

    odate = _d(header.get("order_date")) or data.settings.as_of_date
    hreq = _d(header.get("requested_date"))
    lead = int(cust.iloc[0]["standard_lead_days"]) if len(cust) else 0

    items = item_master(data).set_index("item_id")
    wc_ids = set(data.work_centers["wc_id"])
    hist = other_ln.merge(other_so[["order_id", "customer_id", "order_date"]], on="order_id", how="left")
    if lines is None or lines.empty:
        out.append(_issue(0, "Order", "error", "line_no", "The order has no lines."))
        lines = pd.DataFrame(columns=["line_no", "item_id", "qty", "requested_date"])
    for ln in lines.itertuples():
        n = int(ln.line_no)
        iid = str(ln.item_id).strip()
        qty = float(pd.to_numeric(ln.qty, errors="coerce")) if pd.notna(pd.to_numeric(ln.qty, errors="coerce")) else 0.0
        # Item
        if iid not in items.index:
            out.append(_issue(n, "Item", "error", "item_id", f"Item '{iid}' is not in the item list."))
            it = None
        else:
            it = items.loc[iid]
            if not bool(it["has_bom"]) or not bool(it["has_routing"]):
                missing = " and ".join(x for x, ok in (("BOM", it["has_bom"]), ("routing", it["has_routing"])) if not ok)
                out.append(_issue(n, "Item", "error", "item_id", f"Item {iid} has no {missing}."))
            if bool(it["obsolete"]):
                out.append(_issue(n, "Item", "warning", "item_id", f"Item {iid} is marked obsolete."))
            elif not len(hist[hist["item_id"] == iid]) and not len(data.orders[data.orders["item_id"] == iid]):
                out.append(_issue(n, "Item", "warning", "item_id", f"Item {iid} is new: no order history."))
        # Quantity
        pack = int(it["pack_size"]) if it is not None and int(it["pack_size"]) > 0 else 1
        if qty <= 0:
            out.append(_issue(n, "Quantity", "error", "qty", f"Quantity {qty:g} must be above 0."))
        elif abs(qty / pack - round(qty / pack)) > 1e-9:
            out.append(_issue(n, "Quantity", "error", "qty", f"Quantity {qty:g} is not a whole multiple of the pack size {pack}."))
        else:
            past = hist.loc[hist["item_id"] == iid, "qty"]
            if len(past) >= 3 and qty > 3 * float(past.mean()):
                out.append(_issue(n, "Quantity", "warning", "qty", f"Quantity {qty:g} is over 3x the item's average order ({past.mean():.1f})."))
        # Dates
        req = _d(getattr(ln, "requested_date", None)) or hreq
        if req is None:
            out.append(_issue(n, "Dates", "error", "requested_date", "The requested date is missing."))
        elif req < odate:
            out.append(_issue(n, "Dates", "error", "requested_date", f"Requested date {req} is before the order date {odate}."))
        elif lead and req < odate + timedelta(days=lead):
            out.append(_issue(n, "Dates", "warning", "requested_date",
                              f"Requested date {req} is inside the customer's standard lead time ({lead} days)."))
        # Duplicates (line)
        if qty > 0 and len(hist):
            near = hist[(hist["customer_id"] == cid) & (hist["item_id"] == iid) & (hist["qty"] == qty)
                        & ((pd.to_datetime(hist["order_date"]) - pd.Timestamp(odate)).abs() <= pd.Timedelta(days=7))]
            if len(near):
                out.append(_issue(n, "Duplicates", "warning", "item_id",
                                  f"Same item and quantity ordered by this customer within 7 days ({near['order_id'].iloc[0]})."))
        # Master data
        if it is not None and bool(it["has_routing"]):
            key = it["product_family"] if it["product_family"] in set(data.routings["product_family"]) else iid
            fams = [key] + [c for c in data.bom.loc[data.bom["parent_item"] == iid, "component_item"]
                            if c in set(data.routings["product_family"])]
            bad = sorted(set(data.routings.loc[data.routings["product_family"].isin(fams), "wc_id"]) - wc_ids)
            if bad:
                out.append(_issue(n, "Master data", "error", "item_id", f"Routing work centre(s) {', '.join(bad)} missing from work centres."))
        if it is not None:
            comps = _bom_buy_components(data, iid)
            no_lt = sorted(c for c in comps if c in items.index and int(items.loc[c, "lead_time_days"]) <= 0)
            if no_lt:
                out.append(_issue(n, "Master data", "warning", "item_id", f"BOM component(s) {', '.join(no_lt)} have no purchasing lead time."))
    cols = ["line_no", "check", "severity", "field", "message"]
    return pd.DataFrame(out, columns=cols)


def _bom_buy_components(data: Dataset, item_id: str, _seen: set | None = None) -> set[str]:
    seen = _seen or set()
    out: set[str] = set()
    types = dict(zip(data.items["item_id"], data.items["item_type"], strict=False))
    for c in data.bom.loc[data.bom["parent_item"] == item_id, "component_item"]:
        if c in seen:
            continue
        seen.add(c)
        if types.get(c) == "Make":
            out |= _bom_buy_components(data, c, seen)
        else:
            out.add(c)
    return out


def order_frames(sales_orders: pd.DataFrame, order_lines: pd.DataFrame, order_id: str) -> tuple[dict, pd.DataFrame]:
    h = sales_orders[sales_orders["order_id"] == order_id]
    header = h.iloc[0].to_dict() if len(h) else {"order_id": order_id}
    return header, order_lines[order_lines["order_id"] == order_id].sort_values("line_no").reset_index(drop=True)


def entry_to_tables(entry: pd.DataFrame, entered_by: str = "") -> tuple[pd.DataFrame, pd.DataFrame]:
    """A flat order-entry file (one row per line, ORDER_ENTRY_COLUMNS) as sales_orders and order_lines rows."""
    e = entry.copy()
    e.columns = [str(c).strip().lower() for c in e.columns]
    for c in ORDER_ENTRY_COLUMNS:
        if c not in e.columns:
            e[c] = None
    e["order_id"] = e["order_id"].astype(str).str.strip()
    e = e[e["order_id"].ne("") & e["order_id"].ne("nan")]
    e["line_no"] = pd.to_numeric(e["line_no"], errors="coerce")
    e["line_no"] = e["line_no"].fillna(e.groupby("order_id").cumcount() + 1).astype(int)
    hdr = e.groupby("order_id", sort=False).agg(customer_id=("customer_id", "first"), po_number=("po_number", "first"),
                                                 order_date=("order_date", "first"), requested_date=("requested_date", "min"),
                                                 ship_to=("ship_to", "first")).reset_index()
    hdr["status"] = "Entered"
    hdr["entered_by"] = entered_by
    lines = e[["order_id", "line_no", "item_id", "qty", "uom", "requested_date"]].copy()
    lines["line_status"] = "Entered"
    return hdr, lines


# --------------------------------------------------------------------------- 2. ATP
def projected_available(data: Dataset, item_id: str, order_lines: pd.DataFrame | None = None,
                        sched_orders: pd.DataFrame | None = None, exclude: set | None = None) -> pd.DataFrame:
    """Daily projected stock of a finished item: supply (on hand, free POs, stock work orders) minus lines promised from stock.

    ``uncommitted`` on a day is the most that can still be promised from that day on without breaking a later
    commitment (the minimum of the cumulative balance from that day forward).
    """
    s = data.settings
    lines = data.order_lines if order_lines is None else order_lines
    exclude = exclude or set()
    rows: list[tuple[date, float, float, str]] = []
    it = data.items[data.items["item_id"] == item_id]
    if len(it):
        rows.append((s.as_of_date, float(it.iloc[0]["on_hand"]), 0.0, "On hand"))
    for po in data.purchase_orders[(data.purchase_orders["item_id"] == item_id) & (data.purchase_orders["order_id"] == "")].itertuples():
        if float(po.qty_open) > 0:
            rows.append((max(_d(po.promised_date) or s.as_of_date, s.as_of_date), float(po.qty_open), 0.0, f"PO {po.po_number}"))
    # stock work orders: active orders of this item that no order line made to order
    made_for_lines = set(lines["work_order_id"]) - {""}
    wo = data.orders[(data.orders["item_id"] == item_id) & data.orders["status"].isin(ACTIVE_ORDER_STATUSES)
                     & ~data.orders["order_id"].isin(made_for_lines)]
    fin = sched_orders.set_index("order_id")["scheduled_finish"] if sched_orders is not None and len(sched_orders) else pd.Series(dtype=object)
    for o in wo.itertuples():
        d = _d(fin.get(o.order_id)) or _d(o.due_date)
        if d is not None:
            rows.append((max(d, s.as_of_date), float(o.qty), 0.0, f"Work order {o.order_id}"))
    alloc = lines[(lines["item_id"] == item_id) & lines["line_status"].isin(COMMITTED_STATUSES) & (lines["promise_method"] == "ATP")]
    for ln in alloc.itertuples():
        if (ln.order_id, int(ln.line_no)) in exclude:
            continue
        d = _d(ln.promise_date) or _d(ln.requested_date) or s.as_of_date
        rows.append((max(d, s.as_of_date), 0.0, float(ln.qty), f"{ln.order_id}/{int(ln.line_no)}"))
    if not rows:
        rows.append((s.as_of_date, 0.0, 0.0, ""))
    df = pd.DataFrame(rows, columns=["date", "supply", "demand", "source"])
    g = df.groupby("date", as_index=False).agg(supply=("supply", "sum"), demand=("demand", "sum"),
                                               sources=("source", lambda x: ", ".join(v for v in x if v)))
    g = g.sort_values("date").reset_index(drop=True)
    g["balance"] = (g["supply"] - g["demand"]).cumsum()
    g["uncommitted"] = g["balance"][::-1].cummin()[::-1].clip(lower=0)
    return g


def uncommitted_on(pa: pd.DataFrame, d: date) -> float:
    """Uncommitted projected stock available on day ``d`` (0 before the first projected day)."""
    pos = pa.index[pa["date"] <= d]
    if len(pos) == 0:
        return 0.0
    return max(0.0, float(pa.loc[pos[-1]:, "balance"].min()))


def atp_check(data: Dataset, item_id: str, qty: float, requested: date, pack_ship_days: int,
              order_lines: pd.DataFrame | None = None, sched_orders: pd.DataFrame | None = None,
              exclude: set | None = None) -> dict:
    """Available to promise for one line: what stock can ship by the requested date and when the whole line can ship."""
    s = data.settings
    pa = projected_available(data, item_id, order_lines, sched_orders, exclude)
    need = max(add_workdays(requested, -int(pack_ship_days)), s.as_of_date)
    by_request = min(float(qty), uncommitted_on(pa, need))
    full_day = next((d for d in pa["date"] if d >= s.as_of_date and uncommitted_on(pa, d) >= qty - 1e-9), None)
    if full_day is not None and full_day <= need:
        promise = requested
    elif full_day is not None:
        promise = add_workdays(full_day, int(pack_ship_days))
    else:
        promise = None
    return dict(projection=pa, need_date=need, qty_by_request=by_request, full_date=full_day, promise_date=promise,
                covers=by_request >= qty - 1e-9)


# --------------------------------------------------------------------------- 3. CTP and levers
@dataclass
class PromiseOption:
    key: str                      # atp | wait_stock | ctp | split | overtime | pull_ahead
    name: str
    method: str                   # ATP | CTP
    promise_date: date | None
    meets_request: bool
    shipments: list[dict] = field(default_factory=list)   # [{qty, date, method}]
    actions: list[Action] = field(default_factory=list)   # booked as a workbench draft on Accept
    extra_cost: float = 0.0       # overtime / subcontract / expedite spend vs the plan in force
    penalty_change: float = 0.0   # change in late-delivery penalty exposure of the other orders
    others_later: list[str] = field(default_factory=list)
    breaks_confirmed: list[str] = field(default_factory=list)
    finish: date | None = None
    start: date | None = None
    material_ready: date | None = None
    gating: str = ""
    note: str = ""
    eval: Evaluation | None = None

    @property
    def cost(self) -> float:
        return round(self.extra_cost + max(self.penalty_change, 0.0), 2)


def next_work_order_id(data: Dataset, order_lines: pd.DataFrame, actions: list[dict] | None = None, prefix: str = "CO-") -> str:
    """Next free work order number after the highest CO-#### in orders, order lines and booked actions."""
    ids = set(data.orders["order_id"]) | set(order_lines["work_order_id"])
    for a in actions or []:
        p = a.get("params", {}) if isinstance(a, dict) else a.params
        ids.add(str(p.get("order_id", "")))
    nums = [int(x[len(prefix):]) for x in ids if str(x).startswith(prefix) and str(x)[len(prefix):].isdigit()]
    return f"{prefix}{(max(nums) + 1) if nums else 1001}"


def _trial(data, scenario, base_actions, frozen_ops, base_ev, acts, wo_id) -> dict:
    ev = evaluate(data, scenario, base_actions + acts, frozen_ops)
    so = ev.schedule.orders.set_index("order_id")
    fin = start = None
    if wo_id in so.index:
        o = so.loc[wo_id]
        fin = None if pd.isna(o["scheduled_finish"]) else pd.Timestamp(o["scheduled_finish"]).date()
        start = None if pd.isna(o["scheduled_start"]) else pd.Timestamp(o["scheduled_start"]).date()
    rd = ev.mrp.order_readiness
    rd = rd[rd["order_id"] == wo_id]
    mat = _d(rd["material_ready_date"].iloc[0]) if len(rd) else None
    gat = str(rd["gating_factor"].iloc[0]) if len(rd) else ""
    mv = movers(base_ev, ev)
    mv = mv[mv["order_id"] != wo_id]
    later = mv[mv["shift_days"].fillna(0) > 0]
    return dict(ev=ev, finish=fin, start=start, material_ready=mat, gating=gat, later=later,
                extra_cost=round(ev.kpis["extra_cost"] - base_ev.kpis["extra_cost"], 2),
                penalty_change=round(ev.kpis["penalty_exposure"] - base_ev.kpis["penalty_exposure"], 2))


def _broken_promises(later: pd.DataFrame, order_lines: pd.DataFrame, pack: dict[str, int], ev: Evaluation) -> list[str]:
    """Confirmed lines whose work order now finishes too late for their promise date."""
    out = []
    so = ev.schedule.orders.set_index("order_id")
    for wo in later["order_id"]:
        ln = order_lines[(order_lines["work_order_id"] == wo) & order_lines["line_status"].isin(CONFIRMED_STATUSES)]
        if ln.empty or wo not in so.index or pd.isna(so.loc[wo, "scheduled_finish"]):
            continue
        r = ln.iloc[0]
        ship = add_workdays(pd.Timestamp(so.loc[wo, "scheduled_finish"]).date(), pack.get(r["order_id"], 1))
        if _d(r["promise_date"]) is not None and ship > _d(r["promise_date"]):
            out.append(f"{r['order_id']}/{int(r['line_no'])} ({wo})")
    return out


def promise_line(data: Dataset, scenario, line: dict, customer: dict, order_lines: pd.DataFrame, *,
                 base_actions: list[Action] | None = None, frozen_ops: pd.DataFrame | None = None,
                 sched_orders: pd.DataFrame | None = None, wo_id: str | None = None,
                 base_ev: Evaluation | None = None) -> dict:
    """ATP first, then CTP for what stock cannot cover, then levers when CTP misses the requested date.

    ``line``: order_id, line_no, item_id, qty, requested_date. ``customer``: a customers row (priority_class,
    pack_ship_days, name). ``base_actions``: approved decisions in force plus earlier lines of the same order.
    Returns dict(atp, options: list[PromiseOption], recommended: key, wo_id, error).
    """
    s = data.settings
    base_actions = list(base_actions or [])
    items = item_master(data).set_index("item_id")
    iid = str(line["item_id"])
    if iid not in items.index:
        return dict(error=f"Item {iid} is not in the item list.", options=[], atp=None, recommended=None, wo_id=None)
    it = items.loc[iid]
    qty = float(line["qty"])
    req = _d(line["requested_date"])
    pack = int(customer.get("pack_ship_days", s.default_pack_ship_days) or 0)
    key = (line["order_id"], int(line["line_no"]))
    opts: list[PromiseOption] = []

    atp = None
    make_qty = qty
    if it["make_to"] == "Stock":
        atp = atp_check(data, iid, qty, req, pack, order_lines, sched_orders, exclude={key})
        if atp["covers"]:
            opts.append(PromiseOption("atp", "Ship from stock", "ATP", req, True,
                                      [dict(qty=qty, date=req, method="ATP")], note="Stock covers the line on the requested date."))
            return dict(atp=atp, options=opts, recommended="atp", wo_id=None, error=None)
        if atp["promise_date"] is not None:
            opts.append(PromiseOption("wait_stock", "Wait for stock", "ATP", atp["promise_date"], False,
                                      [dict(qty=qty, date=atp["promise_date"], method="ATP")],
                                      note=f"Projected stock covers the whole line on {atp['full_date']}."))
        make_qty = qty - atp["qty_by_request"]

    if not it["has_routing"] or not it["has_bom"]:
        rec = opts[0].key if opts else None
        return dict(atp=atp, options=opts, recommended=rec, wo_id=None,
                    error=None if opts else f"Item {iid} has no routing or BOM, so it cannot be made to order.")

    wo_id = wo_id or next_work_order_id(data, order_lines, [a.to_dict() for a in base_actions])
    latest_finish = max(add_workdays(req, -pack), s.as_of_date)
    base_ev = base_ev or evaluate(data, scenario, base_actions, frozen_ops)
    cls = str(customer.get("priority_class", "B"))
    wo = dict(order_id=wo_id, customer=str(customer.get("name", "")), project_name=f"{line['order_id']} line {int(line['line_no'])}",
              item_id=iid, product_family=str(it["product_family"]), qty=make_qty, due_date=latest_finish.isoformat(), priority=4)
    hold = []
    if int(s.order_release_buffer_days) > 0:
        hold = [Action("hold", {"order_id": wo_id, "date": add_workdays(s.as_of_date, int(s.order_release_buffer_days)).isoformat()})]

    def make_opt(k, name, acts, note) -> PromiseOption:
        t = _trial(data, scenario, base_actions, frozen_ops, base_ev, acts, wo_id)
        earliest = add_workdays(t["finish"], pack) if t["finish"] else None
        prom = None if earliest is None else max(earliest, req)   # never promise earlier than the customer asked
        ships = [dict(qty=qty, date=prom, method="CTP")]   # any stock part ships with the made part
        return PromiseOption(k, name, "CTP", prom, prom is not None and prom <= req, ships, acts, t["extra_cost"],
                             t["penalty_change"], t["later"]["order_id"].tolist(),
                             _broken_promises(t["later"], order_lines, _pack_by_order(data, order_lines), t["ev"]),
                             t["finish"], t["start"], t["material_ready"], t["gating"], note, t["ev"])

    ctp_acts = [Action("urgent_order", wo)] + hold
    ctp = make_opt("ctp", "Make to order (free capacity)" if make_qty == qty else "Make the shortfall (free capacity)",
                   ctp_acts, "Fits in capacity nobody else needs: no other order moves.")
    if ctp.material_ready and ctp.start and ctp.material_ready >= ctp.start - timedelta(days=1):
        ctp.note += f" Start set by material ({ctp.gating})."
    opts.append(ctp)

    if not ctp.meets_request:
        # split shipment: what stock covers now, the rest when made
        if atp is not None and atp["qty_by_request"] > 0 and ctp.promise_date:
            opts.append(PromiseOption("split", "Split shipment", "CTP", ctp.promise_date, False,
                                      [dict(qty=atp["qty_by_request"], date=req, method="ATP"),
                                       dict(qty=make_qty, date=ctp.promise_date, method="CTP")], ctp.actions,
                                      ctp.extra_cost, ctp.penalty_change, ctp.others_later, ctp.breaks_confirmed,
                                      ctp.finish, ctp.start, ctp.material_ready, ctp.gating,
                                      f"{atp['qty_by_request']:g} from stock on the requested date, {make_qty:g} on {ctp.promise_date}.",
                                      ctp.eval))
        wcs = data.work_centers.set_index("wc_id")

        def ot_action(wc: str) -> Action:
            hrs = max(1.0, round(float(wcs.loc[wc, "max_ot_hours_week"]) / 5.0, 1)) if wc in wcs.index else 4.0
            return Action("overtime", {"wc_id": wc, "date_from": s.as_of_date.isoformat(), "date_to": latest_finish.isoformat(),
                                       "hours_per_day": hrs, "weekdays_only": True})

        def waits(o: PromiseOption, orders: list[str]) -> list[str]:
            ops = o.eval.schedule.operations if o.eval is not None else pd.DataFrame()
            ops = ops[ops["order_id"].isin(orders)] if len(ops) else ops
            w = ops.groupby("wc_id")["queue_wait_days"].sum().sort_values(ascending=False) if len(ops) else pd.Series(dtype=float)
            return list(w[w > 0].index)

        # pull ahead: raise the work order's priority; other orders may slip
        # priority rules: A customers may pull ahead up to top rank, B customers to high priority, C customers not at all
        pulls = {"A": [("A customer priority", dict(wo, priority=1), []),
                       ("Top rank", dict(wo, priority=1), [Action("rank", {"order_id": wo_id, "rank": 1})])],
                 "B": [("High priority", dict(wo, priority=2), [])]}.get(cls, [])
        pull = None
        for label, w2, extra in pulls:
            cand = make_opt("pull_ahead", f"Pull ahead ({label.lower()})", [Action("urgent_order", w2)] + extra + hold,
                            f"Runs with {label.lower()} and takes material before lower-priority orders; the orders listed slip.")
            if pull is None or (cand.promise_date or date.max) < (pull.promise_date or date.max):
                pull = cand
            if cand.meets_request:
                pull = cand
                break
        if pull is not None and pull.others_later:
            lower = _lower_class_unconfirmed(pull.others_later, order_lines, data, cls)
            shown = ", ".join(pull.others_later[:3]) + ("…" if len(pull.others_later) > 3 else "")
            pull.name = f"Pull ahead of {shown}"
            if lower == len(pull.others_later) and not pull.breaks_confirmed:
                pull.note += " Every order that slips is unconfirmed and from a lower customer class."
            else:
                pull.note += " Check first: some orders that slip are confirmed or from the same or a higher customer class."

        # overtime: first on the work centres where the new work order waits (nobody moves); if that is not enough,
        # pull it ahead and put overtime where the orders that slip wait, until no confirmed promise breaks
        best = None
        ot_acts: list[Action] = []
        for wc in waits(ctp, [wo_id])[:3]:
            ot_acts = ot_acts + [ot_action(wc)]
            best = make_opt("overtime", "Overtime on " + ", ".join(a.params["wc_id"] for a in ot_acts), ctp_acts + ot_acts,
                            "Overtime (each work centre's weekly limit, spread over the weekdays) from today to the latest "
                            "finish; no other order moves.")
            if best.meets_request:
                break
        if (best is None or not best.meets_request) and pull is not None and pull.meets_request and pull.others_later:
            ot_acts = []
            for wc in waits(pull, pull.others_later)[:3]:
                ot_acts = ot_acts + [ot_action(wc)]
                cand = make_opt("overtime", "Pull ahead + overtime on " + ", ".join(a.params["wc_id"] for a in ot_acts),
                                pull.actions + ot_acts,
                                "Pulled ahead, with overtime where the other orders wait so they keep their dates.")
                best = cand
                if cand.meets_request and not cand.breaks_confirmed and cand.penalty_change <= 0:
                    break
        if best is not None and (best.promise_date or date.max) < (ctp.promise_date or date.max):
            opts.append(best)
        if pull is not None and (pull.promise_date or date.max) < (ctp.promise_date or date.max):
            opts.append(pull)

    meeting = [o for o in opts if o.meets_request and not o.breaks_confirmed]
    rec = min(meeting, key=lambda o: (o.cost, o.key != "ctp")).key if meeting else ctp.key
    return dict(atp=atp, options=opts, recommended=rec, wo_id=wo_id, error=None, base_ev=base_ev)


def _pack_by_order(data: Dataset, order_lines: pd.DataFrame) -> dict[str, int]:
    so = data.sales_orders.merge(data.customers[["customer_id", "pack_ship_days"]], on="customer_id", how="left")
    return {r.order_id: int(r.pack_ship_days) if pd.notna(r.pack_ship_days) else int(data.settings.default_pack_ship_days)
            for r in so.itertuples()}


def _lower_class_unconfirmed(work_orders: list[str], order_lines: pd.DataFrame, data: Dataset, cls: str) -> int:
    lines = order_lines[order_lines["work_order_id"].isin(work_orders)].merge(
        data.sales_orders[["order_id", "customer_id"]], on="order_id", how="left").merge(
        data.customers[["customer_id", "priority_class"]], on="customer_id", how="left")
    ok = lines[~lines["line_status"].isin(CONFIRMED_STATUSES)
               & (lines["priority_class"].map(CLASS_ORDER).fillna(2) > CLASS_ORDER.get(cls, 2))]
    return int(ok["work_order_id"].nunique())


def promise_order(data: Dataset, scenario, header: dict, lines: pd.DataFrame, order_lines: pd.DataFrame, *,
                  choices: dict | None = None, in_force: list[Action] | None = None, frozen_ops=None,
                  sched_orders=None) -> list[dict]:
    """Promise every line of an order in turn; each line sees the options chosen for the lines before it."""
    choices = choices or {}
    cust = customer_row(data, str(header.get("customer_id", "")))
    base_actions = list(in_force or [])
    lines_wb = order_lines.copy()
    used_wo: list[dict] = []
    out = []
    for ln in lines.sort_values("line_no").to_dict("records"):
        ln["requested_date"] = _d(ln.get("requested_date")) or _d(header.get("requested_date"))
        wo_id = next_work_order_id(data, lines_wb, [a.to_dict() for a in base_actions] + used_wo)
        r = promise_line(data, scenario, ln, cust, lines_wb, base_actions=base_actions, frozen_ops=frozen_ops,
                         sched_orders=sched_orders, wo_id=wo_id)
        r["line"] = ln
        pick = choices.get(int(ln["line_no"]), r["recommended"])
        if r["options"] and pick not in [o.key for o in r["options"]]:
            pick = r["recommended"]
        r["chosen"] = pick
        opt = next((o for o in r["options"] if o.key == pick), None)
        if opt is not None:
            base_actions = base_actions + opt.actions
            used_wo += [a.to_dict() for a in opt.actions]
            if opt.method == "ATP" or any(sh["method"] == "ATP" for sh in opt.shipments):
                # the stock part now counts as allocated for the next lines
                q = next((sh["qty"] for sh in opt.shipments if sh["method"] == "ATP"), 0)
                lines_wb = pd.concat([lines_wb, pd.DataFrame([dict(order_id=ln["order_id"], line_no=900 + int(ln["line_no"]),
                                      item_id=ln["item_id"], qty=q, promise_date=opt.shipments[0]["date"], promise_method="ATP",
                                      line_status="Promised", work_order_id="")])], ignore_index=True)
        out.append(r)
    return out


# --------------------------------------------------------------------------- 4. booking
def book_order(header: dict, results: list[dict], sales_orders: pd.DataFrame, order_lines: pd.DataFrame,
               promise_log: pd.DataFrame, order_events: pd.DataFrame, user: str, draft_ref: str = "") -> dict:
    """Write the chosen promise of every line: line fields, split lines, promise_log and order_events rows.

    Returns the new tables and the workbench actions to propose (empty when every line ships from stock).
    """
    if not user.strip():
        raise ValueError("Enter who makes the promise.")
    oid = header["order_id"]
    ts = now_utc()
    ol = order_lines.copy()
    logs, evs, actions = [], [], []
    for r in results:
        opt = next((o for o in r["options"] if o.key == r["chosen"]), None)
        if opt is None:
            raise ValueError(f"Line {int(r['line']['line_no'])} has no promise to accept.")
        n = int(r["line"]["line_no"])
        idx = ol.index[(ol["order_id"] == oid) & (ol["line_no"] == n)]
        if len(idx) == 0:
            continue
        i = idx[0]
        old = _d(ol.at[i, "promise_date"])
        wo = next((a.params["order_id"] for a in opt.actions if a.kind == "urgent_order"), "")
        actions += [a.to_dict() for a in opt.actions]
        ref = draft_ref if opt.actions else "From stock"
        if opt.key == "split":
            atp_part, ctp_part = opt.shipments[0], opt.shipments[1]
            new_no = int(ol.loc[ol["order_id"] == oid, "line_no"].max()) + 1
            ol.at[i, "qty"] = float(atp_part["qty"])
            ol.at[i, "promise_date"] = pd.Timestamp(atp_part["date"])
            ol.at[i, "promise_method"] = "ATP"
            ol.at[i, "work_order_id"] = ""
            ol.at[i, "line_status"] = "Promised"
            ol.at[i, "notes"] = f"Split shipment: rest on line {new_no}"
            extra = ol.loc[i].copy()
            extra["line_no"] = new_no
            extra["qty"] = float(ctp_part["qty"])
            extra["promise_date"] = pd.Timestamp(ctp_part["date"])
            extra["promise_method"] = "CTP"
            extra["work_order_id"] = wo
            extra["notes"] = f"Split shipment of line {n}"
            ol = pd.concat([ol, extra.to_frame().T], ignore_index=True)
            logs += [dict(order_id=oid, line_no=n, timestamp=ts, old_date=old, new_date=atp_part["date"], reason_code="First promise",
                          plan_version="From stock", user=user),
                     dict(order_id=oid, line_no=new_no, timestamp=ts, old_date=None, new_date=ctp_part["date"],
                          reason_code="First promise", plan_version=ref, user=user)]
            evs += [dict(order_id=oid, line_no=n, event="Promised", timestamp=ts, user=user, note=f"Split: {atp_part['qty']:g} from stock"),
                    dict(order_id=oid, line_no=new_no, event="Promised", timestamp=ts, user=user, note=f"Split: {ctp_part['qty']:g} made ({wo})")]
            continue
        ol.at[i, "promise_date"] = pd.Timestamp(opt.promise_date) if opt.promise_date else pd.NaT
        ol.at[i, "promise_method"] = opt.method
        ol.at[i, "work_order_id"] = wo
        ol.at[i, "line_status"] = "Promised"
        logs.append(dict(order_id=oid, line_no=n, timestamp=ts, old_date=old, new_date=opt.promise_date,
                         reason_code="First promise" if old is None else "Other", plan_version=ref, user=user))
        evs.append(dict(order_id=oid, line_no=n, event="Promised", timestamp=ts, user=user, note=f"{opt.name}" + (f" ({wo})" if wo else "")))
    so = sales_orders.copy()
    so.loc[so["order_id"] == oid, "status"] = "Promised"
    return dict(sales_orders=so, order_lines=ol, actions=actions,
                promise_log=_append(promise_log, logs), order_events=_append(order_events, evs))


def _append(df: pd.DataFrame, rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return df
    new = pd.DataFrame(rows)
    return new if df.empty else pd.concat([df, new], ignore_index=True)


def draft_id_of(plan_version: str) -> int | None:
    v = str(plan_version or "")
    if v.startswith("Draft #") and v[7:].isdigit():
        return int(v[7:])
    return None


def sync_bookings(order_lines: pd.DataFrame, promise_log: pd.DataFrame, order_events: pd.DataFrame,
                  draft_status: dict[int, str]) -> tuple[pd.DataFrame, pd.DataFrame, bool]:
    """Undo promises whose workbench draft was rejected: the line goes back to Validated for a new promise."""
    if promise_log.empty:
        return order_lines, order_events, False
    last = promise_log.drop_duplicates(["order_id", "line_no"], keep="last")
    ol = order_lines.copy()
    evs = []
    for r in last.itertuples():
        did = draft_id_of(r.plan_version)
        if did is None or draft_status.get(did) != "Rejected":
            continue
        idx = ol.index[(ol["order_id"] == r.order_id) & (ol["line_no"] == int(r.line_no)) & (ol["line_status"] == "Promised")]
        for i in idx:
            ol.at[i, "line_status"] = "Validated"
            ol.at[i, "promise_date"] = pd.NaT
            ol.at[i, "promise_method"] = ""
            ol.at[i, "work_order_id"] = ""
            evs.append(dict(order_id=r.order_id, line_no=int(r.line_no), event="Validated", timestamp=now_utc(), user="",
                            note=f"Booking draft #{did} was rejected: promise again"))
    return ol, _append(order_events, evs), bool(evs)


def booking_state(order_lines: pd.DataFrame, promise_log: pd.DataFrame, draft_status: dict[int, str],
                  in_plan: set[str]) -> pd.Series:
    """Per line: From stock | In plan | Awaiting approval | Rejected | '' (not promised)."""
    last = (promise_log.drop_duplicates(["order_id", "line_no"], keep="last").set_index(["order_id", "line_no"])["plan_version"]
            if len(promise_log) else pd.Series(dtype=str))
    out = []
    for r in order_lines.itertuples():
        if r.line_status in ("Entered", "Validated", "Cancelled"):
            out.append("")
        elif r.promise_method == "ATP":
            out.append("From stock")
        elif r.work_order_id and r.work_order_id in in_plan:
            out.append("In plan")
        else:
            did = draft_id_of(last.get((r.order_id, int(r.line_no)), ""))
            st_ = draft_status.get(did, "") if did is not None else ""
            out.append({"Proposed": "Awaiting approval", "Draft": "Awaiting approval", "Rejected": "Rejected",
                        "Approved": "In plan"}.get(st_, "Not in plan"))
    return pd.Series(out, index=order_lines.index, dtype=str)


# --------------------------------------------------------------------------- 5. order book
def effective_status(line_status: str, wo_status: str | None) -> str:
    """Line status moved on by its work order's progress on the shop floor."""
    if line_status not in CONFIRMED_STATUSES:   # e.g. Promised: released early, confirmation not sent yet
        return line_status
    m = {"Released": "Released", "In progress": "In production", "Completed": "Completed"}
    return m.get(str(wo_status or ""), line_status)


def order_book(data: Dataset, sales_orders: pd.DataFrame, order_lines: pd.DataFrame, sched_orders: pd.DataFrame,
               promise_log: pd.DataFrame | None = None, draft_status: dict[int, str] | None = None,
               include_closed: bool = False) -> pd.DataFrame:
    """One row per order line: status, promise date, scheduled finish and ship date, at-risk flag and cause."""
    promise_log = promise_log if promise_log is not None else pd.DataFrame(columns=["order_id", "line_no", "plan_version"])
    ln = order_lines.merge(sales_orders[["order_id", "customer_id", "po_number", "order_date"]], on="order_id", how="left")
    ln = ln.merge(data.customers[["customer_id", "name", "priority_class", "pack_ship_days"]], on="customer_id", how="left")
    im = item_master(data)[["item_id", "description", "product_family", "make_to"]]
    ln = ln.merge(im, on="item_id", how="left")
    so = sched_orders.set_index("order_id") if len(sched_orders) else pd.DataFrame()
    wo_status = data.orders.set_index("order_id")["status"].to_dict()
    ln["status"] = [effective_status(a, wo_status.get(b)) for a, b in zip(ln["line_status"], ln["work_order_id"], strict=False)]
    in_plan = set(so.index) if len(so) else set()
    ln["booking"] = booking_state(ln, promise_log, draft_status or {}, in_plan).values
    fin, ship, risk, days, cause = [], [], [], [], []
    for r in ln.itertuples():
        pack = int(r.pack_ship_days) if pd.notna(r.pack_ship_days) else int(data.settings.default_pack_ship_days)
        f = None
        c = ""
        if r.work_order_id and r.work_order_id in in_plan:
            o = so.loc[r.work_order_id]
            f = None if pd.isna(o["scheduled_finish"]) else pd.Timestamp(o["scheduled_finish"]).date()
            if str(o.get("schedule_status", "")) == "Beyond horizon":
                c = "Beyond horizon"
            else:
                g = str(o.get("gating_factor", "") or "")
                b = str(o.get("bottleneck_wc", "") or "")
                parts = []
                if b and b != "None":
                    parts.append(f"Capacity: {b}")
                if g and not g.startswith(("All materials", "On shop floor", "Completed")):
                    parts.append(f"Material: {g}")
                c = "; ".join(parts)
        sd = add_workdays(f, pack) if f else None
        p = _d(r.promise_date)
        at = bool(p is not None and r.status not in CLOSED_STATUSES and r.status in COMMITTED_STATUSES
                  and ((sd is not None and sd > p) or (c == "Beyond horizon")))
        fin.append(f)
        ship.append(sd)
        risk.append(at)
        days.append((sd - p).days if at and sd else (None if not at else None))
        cause.append(c if at else "")
    ln["scheduled_finish"] = pd.to_datetime(pd.Series(fin, index=ln.index, dtype=object))
    ln["planned_ship"] = pd.to_datetime(pd.Series(ship, index=ln.index, dtype=object))
    ln["at_risk"] = risk
    ln["days_late"] = days
    ln["risk_cause"] = cause
    if not include_closed:
        ln = ln[~ln["status"].isin(CLOSED_STATUSES)]
    cols = ["order_id", "line_no", "name", "priority_class", "po_number", "item_id", "description", "product_family",
            "make_to", "qty", "requested_date", "promise_date", "promise_method", "work_order_id", "status", "booking",
            "scheduled_finish", "planned_ship", "at_risk", "days_late", "risk_cause", "customer_id", "order_date"]
    return ln[cols].sort_values(["at_risk", "promise_date", "order_id", "line_no"], ascending=[False, True, True, True]).reset_index(drop=True)


def in_force_actions(actions: list) -> list[Action]:
    return [a if isinstance(a, Action) else Action.from_dict(a) for a in actions or []]


def plan_data(data: Dataset, actions: list) -> Dataset:
    """The dataset with the decisions in force applied (booked work orders become rows in orders)."""
    d2, _, _ = apply_actions(data, in_force_actions(actions))
    return replace(data, orders=d2.orders)
