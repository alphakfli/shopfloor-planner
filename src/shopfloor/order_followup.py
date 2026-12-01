"""Order Promise, after the promise: re-promise, confirmations, work-order close-out and delivery KPIs.

* Re-promise: a new date with a reason code, written to ``promise_log`` and ``order_events``.
* Confirmations: which orders need a (revised) confirmation, its plain-text email draft, and marking it sent.
* Close-out: shipped lines with their work order's actuals (``wo_actuals``) checked against the order, the routing and
  the BOM; Close moves the line to Closed.
* Delivery KPIs: on-time delivery to promise and to request, production lead time, promise accuracy, order entry
  accuracy and quoted lead time, weekly, plus the late lines split by cause.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from shopfloor.bom_mrp import rolled_material_cost
from shopfloor.models import Dataset, normalize
from shopfloor.order_promise import REASON_CODES, _d, customer_row, item_master, now_utc

INTERNAL_REASONS = tuple(r for r in REASON_CODES if r != "Customer change")
# close-out tolerances (spec): qty produced vs ordered, actual vs routing hours, material issued vs BOM, days open
QTY_TOL_PCT, HOURS_TOL_PCT, MATERIAL_TOL_PCT, OPEN_DAYS = 2.0, 10.0, 5.0, 7
KPI_TARGETS = {"otd_promise": 95.0, "otd_request": 85.0, "promise_accuracy": 90.0, "entry_accuracy": 98.0}


def _append(df: pd.DataFrame, name: str, rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return df
    new = normalize(name, pd.DataFrame(rows))
    return new if df.empty else pd.concat([df, new], ignore_index=True)


# --------------------------------------------------------------------------- re-promise
def repromise(order_lines: pd.DataFrame, promise_log: pd.DataFrame, order_events: pd.DataFrame, order_id: str,
              line_no: int, new_date: date, reason: str, user: str, plan_version: str = "") -> dict:
    """Move a line's promise date. Needs a reason code and a name; logged with the old and new date."""
    if reason not in REASON_CODES:
        raise ValueError(f"Pick a reason code: {', '.join(REASON_CODES)}.")
    if not str(user).strip():
        raise ValueError("Enter who re-promises the line.")
    ol = order_lines.copy()
    idx = ol.index[(ol["order_id"] == order_id) & (ol["line_no"] == int(line_no))]
    if len(idx) == 0:
        raise ValueError(f"{order_id} line {line_no} is not in the order book.")
    i = idx[0]
    old = _d(ol.at[i, "promise_date"])
    ol.at[i, "promise_date"] = pd.Timestamp(new_date)
    ts = now_utc()
    log = _append(promise_log, "promise_log", [dict(order_id=order_id, line_no=int(line_no), timestamp=ts, old_date=old,
                                                     new_date=new_date, reason_code=reason, plan_version=plan_version,
                                                     user=user.strip())])
    ev = _append(order_events, "order_events", [dict(order_id=order_id, line_no=int(line_no), event="Re-promised", timestamp=ts,
                                                      user=user.strip(), note=f"{old} → {new_date} ({reason})")])
    return dict(order_lines=ol, promise_log=log, order_events=ev)


# --------------------------------------------------------------------------- confirmations
def confirmation_queue(sales_orders: pd.DataFrame, order_lines: pd.DataFrame, promise_log: pd.DataFrame,
                       order_events: pd.DataFrame) -> pd.DataFrame:
    """Orders that need a confirmation: a line promised but not confirmed, or re-promised since the last confirmation.

    Events are kept in the order they happened, so "since" is read from their position, not from their timestamps.
    """
    open_ln = order_lines[~order_lines["line_status"].isin(["Entered", "Validated", "Shipped", "Closed", "Cancelled"])]
    ev = order_events.reset_index(drop=True)
    rows = []
    for oid, g in open_ln.groupby("order_id"):
        new = g[g["line_status"] == "Promised"]
        eo = ev[ev["order_id"] == oid]
        conf = eo.index[eo["event"] == "Confirmed"]
        rp = eo[(eo["event"] == "Re-promised") & (eo.index > (conf.max() if len(conf) else -1))]
        if len(new) == 0 and len(rp) == 0:
            continue
        reasons = sorted({n.rsplit("(", 1)[-1].rstrip(")") for n in rp["note"] if "(" in n})
        h = sales_orders[sales_orders["order_id"] == oid]
        rows.append(dict(order_id=oid, customer_id=h["customer_id"].iloc[0] if len(h) else "",
                         po_number=h["po_number"].iloc[0] if len(h) else "",
                         kind="Revised confirmation" if len(rp) else "Confirmation", lines=len(g), reasons=", ".join(reasons)))
    return pd.DataFrame(rows, columns=["order_id", "customer_id", "po_number", "kind", "lines", "reasons"])


def confirmation_lines(data: Dataset, order_lines: pd.DataFrame, order_id: str) -> pd.DataFrame:
    ln = order_lines[(order_lines["order_id"] == order_id) & (order_lines["line_status"] != "Cancelled")].sort_values("line_no")
    desc = item_master(data).set_index("item_id")["description"]
    out = ln[["line_no", "item_id", "qty", "uom", "requested_date", "promise_date", "notes"]].copy()
    out["description"] = out["item_id"].map(desc).fillna("")
    return out


def confirmation_text(data: Dataset, header: dict, lines: pd.DataFrame, revised: bool = False, reasons: str = "") -> str:
    """Plain-text email draft. The app only drafts it; the planner sends it from their own mail."""
    c = customer_row(data, str(header.get("customer_id", "")))
    title = "Revised order confirmation" if revised else "Order confirmation"
    out = [f"Subject: {title} {header['order_id']} (your PO {header.get('po_number', '')})", "",
           f"Dear {c['name']} team,", ""]
    if revised:
        out.append("We have had to change the delivery date of the line(s) below" + (f" ({reasons.lower()})." if reasons else ".")
                   + " Please see the revised dates.")
    else:
        out.append("Thank you for your order. We confirm the delivery dates below.")
    out += ["", f"Order {header['order_id']} · PO {header.get('po_number', '')} · ship to: {header.get('ship_to', '') or c['default_ship_to']}", ""]
    for r in lines.itertuples():
        prom = _d(r.promise_date)
        req = _d(r.requested_date) or _d(header.get("requested_date"))
        note = f"  ({r.notes})" if str(r.notes).startswith("Split") else ""
        out.append(f"  Line {int(r.line_no)}: {r.qty:g} {r.uom} {r.item_id} {r.description}")
        out.append(f"          requested {req:%a %d %b %Y} · promised {prom:%a %d %b %Y}{note}" if prom and req
                   else f"          requested {req} · promised {prom}{note}")
    out += ["", "Please reply if anything does not match your order.", "", "Kind regards,", data.settings.company]
    return "\n".join(out)


def confirm_order(sales_orders: pd.DataFrame, order_lines: pd.DataFrame, order_events: pd.DataFrame, order_id: str,
                  user: str) -> dict:
    """Mark the confirmation as sent: promised lines become Confirmed and lock their date until re-promised."""
    if not str(user).strip():
        raise ValueError("Enter who sent the confirmation.")
    ol = order_lines.copy()
    m = (ol["order_id"] == order_id) & (ol["line_status"] == "Promised")
    ol.loc[m, "line_status"] = "Confirmed"
    so = sales_orders.copy()
    so.loc[(so["order_id"] == order_id) & (so["status"] == "Promised"), "status"] = "Confirmed"
    ev = _append(order_events, "order_events", [dict(order_id=order_id, line_no=0, event="Confirmed", timestamp=now_utc(),
                                                      user=user.strip(), note=f"{int(m.sum())} line(s) newly confirmed")])
    return dict(sales_orders=so, order_lines=ol, order_events=ev)


# --------------------------------------------------------------------------- close-out
def standard_hours(data: Dataset, item_id: str, qty: float, family_of: dict | None = None) -> float:
    """Routing hours to make ``qty``: the item's family routing plus routed sub-assemblies in its BOM (setup + run x qty).

    ``family_of`` (item -> routing family) can be passed in when this is called for many lines.
    """
    if family_of is None:
        family_of = item_master(data).set_index("item_id")["product_family"].to_dict()
    fam = str(family_of.get(item_id, ""))

    def route(key: str, q: float) -> float:
        rt = data.routings[data.routings["product_family"] == key]
        return float((rt["setup_hours"] + rt["run_hours_per_unit"] * q).sum())

    hrs = route(fam, qty) if fam else 0.0
    for b in data.bom[data.bom["parent_item"] == item_id].itertuples():
        if b.component_item in set(data.routings["product_family"]):
            hrs += route(b.component_item, float(b.qty_per) * qty)
    return round(hrs, 2)


def _pct(actual: float, std: float) -> float | None:
    return None if not std else round((actual - std) / std * 100.0, 1)


def closeout_table(data: Dataset, order_lines: pd.DataFrame, wo_actuals: pd.DataFrame, as_of: date | None = None) -> pd.DataFrame:
    """Shipped lines waiting for close-out, with their variance checks and flags."""
    as_of = as_of or data.settings.as_of_date
    ln = order_lines[order_lines["line_status"] == "Shipped"].copy()
    act = wo_actuals.drop_duplicates("work_order_id", keep="last").set_index("work_order_id") if len(wo_actuals) else pd.DataFrame()
    mat = rolled_material_cost(data)
    family_of = item_master(data).set_index("item_id")["product_family"].to_dict()
    rows = []
    for r in ln.itertuples():
        shipped = _d(r.shipped_date)
        days_open = (as_of - shipped).days if shipped else None
        row = dict(order_id=r.order_id, line_no=int(r.line_no), item_id=r.item_id, work_order_id=r.work_order_id,
                   qty_ordered=float(r.qty), shipped_date=shipped, days_since_ship=days_open, qty_produced=None,
                   qty_var_pct=None, std_hours=None, actual_hours=None, hours_var_pct=None, bom_material=None,
                   material_issued=None, material_var_pct=None)
        flags = []
        if r.work_order_id:
            if r.work_order_id in act.index:
                a = act.loc[r.work_order_id]
                q = float(a["qty_produced"])
                std_h = standard_hours(data, r.item_id, q, family_of)
                bom = round(float(mat.get(r.item_id, 0.0)) * q, 2)
                row.update(qty_produced=q, qty_var_pct=_pct(q, float(r.qty)), std_hours=std_h, actual_hours=float(a["actual_hours"]),
                           hours_var_pct=_pct(float(a["actual_hours"]), std_h), bom_material=bom,
                           material_issued=float(a["material_issued"]), material_var_pct=_pct(float(a["material_issued"]), bom))
                if row["qty_var_pct"] is not None and abs(row["qty_var_pct"]) > QTY_TOL_PCT:
                    flags.append(f"Qty {'over' if row['qty_var_pct'] > 0 else 'short'} {abs(row['qty_var_pct']):g}%")
                if row["hours_var_pct"] is not None and abs(row["hours_var_pct"]) > HOURS_TOL_PCT:
                    flags.append(f"Hours {row['hours_var_pct']:+g}%")
                if row["material_var_pct"] is not None and abs(row["material_var_pct"]) > MATERIAL_TOL_PCT:
                    flags.append(f"Material {row['material_var_pct']:+g}%")
            else:
                flags.append("No actuals reported")
        if days_open is not None and days_open > OPEN_DAYS:
            flags.append(f"Open {days_open} days after shipping")
        row["findings"] = "; ".join(flags)
        rows.append(row)
    cols = ["order_id", "line_no", "item_id", "work_order_id", "qty_ordered", "qty_produced", "qty_var_pct", "std_hours",
            "actual_hours", "hours_var_pct", "bom_material", "material_issued", "material_var_pct", "shipped_date",
            "days_since_ship", "findings"]
    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values(["findings", "shipped_date"], ascending=[False, True]).reset_index(drop=True)


def close_lines(order_lines: pd.DataFrame, order_events: pd.DataFrame, keys: list[tuple[str, int]], user: str,
                note: str = "") -> dict:
    """Close shipped lines (after their close-out check)."""
    if not str(user).strip():
        raise ValueError("Enter who closes the lines.")
    ol = order_lines.copy()
    evs = []
    for oid, n in keys:
        m = (ol["order_id"] == oid) & (ol["line_no"] == int(n)) & (ol["line_status"] == "Shipped")
        if m.any():
            ol.loc[m, "line_status"] = "Closed"
            evs.append(dict(order_id=oid, line_no=int(n), event="Closed", timestamp=now_utc(), user=user.strip(), note=note))
    return dict(order_lines=ol, order_events=_append(order_events, "order_events", evs), closed=len(evs))


# --------------------------------------------------------------------------- KPIs
@dataclass
class DeliveryKPIs:
    lines_shipped: int
    otd_promise: float | None
    otd_request: float | None
    lead_time_days: float | None
    lead_time_by_family: pd.DataFrame
    promise_accuracy: float | None
    entry_accuracy: float | None
    quoted_lead_days: float | None
    weekly: pd.DataFrame
    pareto: pd.DataFrame
    late_lines: pd.DataFrame


def _mean_pct(s: pd.Series) -> float | None:
    return None if len(s) == 0 else round(float(s.mean()) * 100.0, 1)


def _workdays(a, b) -> float | None:
    a, b = _d(a), _d(b)
    if a is None or b is None:
        return None
    return float(np.busday_count(a, b))


def delivery_kpis(data: Dataset, sales_orders: pd.DataFrame, order_lines: pd.DataFrame, promise_log: pd.DataFrame,
                  order_events: pd.DataFrame, wo_actuals: pd.DataFrame, start: date | None = None,
                  end: date | None = None) -> DeliveryKPIs:
    """KPIs on lines shipped between ``start`` and ``end`` (inclusive); orders and confirmations in the same window.

    * on-time to promise = lines shipped on or before the promise date ÷ lines shipped
    * on-time to request = lines shipped on or before the requested date ÷ lines shipped
    * production lead time = completion − release, working days, per work order of the lines shipped (by family)
    * promise accuracy = lines never re-promised for an internal reason ÷ lines confirmed (shipped in the window)
    * order entry accuracy = orders with zero validation errors on first entry ÷ orders entered (order date in window)
    * quoted lead time = promise date − order date, calendar days (lines shipped)
    """
    ln = order_lines.merge(sales_orders[["order_id", "customer_id", "order_date"]], on="order_id", how="left")
    ln = ln.merge(item_master(data)[["item_id", "product_family"]], on="item_id", how="left")
    sh = ln[ln["line_status"].isin(["Shipped", "Closed"]) & ln["shipped_date"].notna()].copy()
    if start is not None:
        sh = sh[sh["shipped_date"] >= pd.Timestamp(start)]
    if end is not None:
        sh = sh[sh["shipped_date"] <= pd.Timestamp(end)]
    sh["on_time_promise"] = sh["shipped_date"] <= sh["promise_date"]
    sh["on_time_request"] = sh["shipped_date"] <= sh["requested_date"]

    # production lead time, from the work orders' actuals
    act = wo_actuals.drop_duplicates("work_order_id", keep="last")
    lt = sh[sh["work_order_id"] != ""].merge(act[["work_order_id", "release_date", "completed_date"]], on="work_order_id", how="inner")
    lt["lead_days"] = [_workdays(a, b) for a, b in zip(lt["release_date"], lt["completed_date"], strict=False)]
    lt = lt[lt["lead_days"].notna()]
    by_fam = (lt.groupby("product_family", as_index=False).agg(work_orders=("work_order_id", "nunique"), avg_days=("lead_days", "mean"))
              .assign(avg_days=lambda x: x["avg_days"].round(1)) if len(lt) else
              pd.DataFrame(columns=["product_family", "work_orders", "avg_days"]))

    # promise accuracy
    internal = promise_log[promise_log["reason_code"].isin(INTERNAL_REASONS)] if len(promise_log) else promise_log
    hit = set(zip(internal["order_id"], internal["line_no"].astype(int), strict=False)) if len(internal) else set()
    confirmed = sh  # every shipped line was confirmed on the way
    acc = confirmed.apply(lambda r: (r["order_id"], int(r["line_no"])) not in hit, axis=1) if len(confirmed) else pd.Series(dtype=bool)

    # order entry accuracy, from the first Entered event of each order
    ent = order_events[order_events["event"] == "Entered"].drop_duplicates("order_id", keep="first") if len(order_events) else order_events
    if len(ent):
        ent = ent.merge(sales_orders[["order_id", "order_date"]], on="order_id", how="left")
        if start is not None:
            ent = ent[ent["order_date"] >= pd.Timestamp(start)]
        if end is not None:
            ent = ent[ent["order_date"] <= pd.Timestamp(end)]
    entry = _mean_pct(ent["errors"] == 0) if len(ent) else None

    quoted = (sh["promise_date"] - sh["order_date"]).dt.days.dropna()

    # weekly trend, by ship week (Monday)
    sh["week"] = sh["shipped_date"] - pd.to_timedelta(sh["shipped_date"].dt.day_of_week, unit="D")
    wk = (sh.groupby("week", as_index=False).agg(lines=("line_no", "size"), otd_promise=("on_time_promise", "mean"),
                                                 otd_request=("on_time_request", "mean")) if len(sh) else
          pd.DataFrame(columns=["week", "lines", "otd_promise", "otd_request"]))
    if len(wk):
        wk["otd_promise"] = (wk["otd_promise"] * 100).round(1)
        wk["otd_request"] = (wk["otd_request"] * 100).round(1)

    late = late_lines(sh, promise_log)
    par = (late.groupby("cause", as_index=False).size().rename(columns={"size": "lines"})
           .sort_values("lines", ascending=False).reset_index(drop=True) if len(late) else pd.DataFrame(columns=["cause", "lines"]))
    if len(par):
        par["cum_pct"] = (par["lines"].cumsum() / par["lines"].sum() * 100).round(1)

    return DeliveryKPIs(
        lines_shipped=len(sh), otd_promise=_mean_pct(sh["on_time_promise"]), otd_request=_mean_pct(sh["on_time_request"]),
        lead_time_days=round(float(lt["lead_days"].mean()), 1) if len(lt) else None, lead_time_by_family=by_fam,
        promise_accuracy=_mean_pct(acc) if len(acc) else None, entry_accuracy=entry,
        quoted_lead_days=round(float(quoted.mean()), 1) if len(quoted) else None, weekly=wk, pareto=par, late_lines=late)


def late_lines(shipped: pd.DataFrame, promise_log: pd.DataFrame) -> pd.DataFrame:
    """Lines shipped after the requested date, each with its cause: the last re-promise reason, else how it went late."""
    late = shipped[shipped["shipped_date"] > shipped["requested_date"]].copy()
    rp = promise_log[promise_log["reason_code"].isin(REASON_CODES)] if len(promise_log) else promise_log
    last = rp.drop_duplicates(["order_id", "line_no"], keep="last").set_index(["order_id", "line_no"])["reason_code"] if len(rp) else {}
    causes = []
    for r in late.itertuples():
        reason = last.get((r.order_id, int(r.line_no))) if len(rp) else None
        if reason:
            causes.append(reason)
        elif r.shipped_date > r.promise_date:
            causes.append("Missed the promise")
        else:
            causes.append("Promised later than requested")
    late["cause"] = causes
    late["days_late"] = (late["shipped_date"] - late["requested_date"]).dt.days
    return late


def kpi_window(as_of: date, weeks: int | None) -> tuple[date | None, date]:
    return (None if weeks is None else as_of - timedelta(weeks=weeks)), as_of
