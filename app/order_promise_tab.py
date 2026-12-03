"""Order Promise pages: Enter orders, Promise an order, Order book, Confirmations, Close-out and Delivery KPIs.

The order tables (sales_orders, order_lines, promise_log, order_events) start from the loaded data and are then kept in
SQLite per company, like actions and overrides. Accepting a promise that needs capacity proposes a Planning workbench
draft; the work order joins the plan when someone else approves that draft.
"""

from __future__ import annotations

import inspect
import io
from dataclasses import replace
from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st
import ui_common as ui

from shopfloor.engine import fmt_money
from shopfloor.models import normalize
from shopfloor.order_followup import (
    HOURS_TOL_PCT,
    KPI_TARGETS,
    MATERIAL_TOL_PCT,
    OPEN_DAYS,
    QTY_TOL_PCT,
    close_lines,
    closeout_table,
    confirm_order,
    confirmation_lines,
    confirmation_queue,
    confirmation_text,
    delivery_kpis,
    kpi_window,
    repromise,
)
from shopfloor.order_promise import (
    CLOSED_STATUSES,
    CONFIRMED_STATUSES,
    ORDER_ENTRY_COLUMNS,
    REASON_CODES,
    add_workdays,
    book_order,
    customer_row,
    entry_to_tables,
    in_force_actions,
    item_master,
    now_utc,
    order_book,
    order_frames,
    promise_order,
    sync_bookings,
    validate_order,
)
from shopfloor.reports.confirmation import confirmation_pdf

TABLES = ("sales_orders", "order_lines", "promise_log", "order_events")
_W = {"width": "stretch"} if "width" in inspect.signature(st.button).parameters else {"use_container_width": True}
_WD = {"width": "stretch"} if "width" in inspect.signature(st.dataframe).parameters else {"use_container_width": True}
_WP = {"width": "stretch"} if "width" in inspect.signature(st.plotly_chart).parameters else {"use_container_width": True}
SEV_ICON = {"error": "🔴 Error", "warning": "🟠 Warning"}

HEADERS = {
    "order_id": "Order", "line_no": "Line", "name": "Customer", "priority_class": "Class", "po_number": "PO", "item_id": "Item",
    "description": "Description", "product_family": "Family", "make_to": "Made to", "qty": "Qty", "requested_date": "Requested",
    "promise_date": "Promised", "promise_method": "Method", "work_order_id": "Work order", "status": "Status",
    "booking": "Booking", "scheduled_finish": "Scheduled finish", "planned_ship": "Planned ship", "at_risk": "At risk",
    "days_late": "Days late", "risk_cause": "Cause", "customer_id": "Customer ID", "order_date": "Ordered",
    "check": "Check", "severity": "Severity", "field": "Field", "message": "Finding",
}


def _table(df: pd.DataFrame, **kw) -> None:
    if df is None or df.empty:
        st.caption("Nothing to show.")
        return
    d = df.rename(columns=HEADERS)
    for c in d.columns:
        if pd.api.types.is_datetime64_any_dtype(d[c]):
            d[c] = d[c].dt.strftime("%Y-%m-%d").fillna("")
    st.dataframe(d, hide_index=True, **_WD, **kw)


def _save(store, dkey: str, **tables) -> None:
    for name, df in tables.items():
        store.save_table(dkey, name, df)


def _events(df: pd.DataFrame, rows: list[dict]) -> pd.DataFrame:
    new = normalize("order_events", pd.DataFrame(rows))
    return new if df.empty else pd.concat([df, new], ignore_index=True)


def _validated_status(issues: pd.DataFrame) -> str:
    return "Entered" if (issues["severity"] == "error").any() else "Validated"


SECTIONS = ("intake", "promise", "book", "confirm", "closeout", "kpis")


def _load(data, store, dkey: str):
    """The order tables kept in SQLite, with bookings synced to the workbench drafts' status."""
    t = {n: store.load_table(dkey, n, fallback=getattr(data, n)) for n in TABLES}
    drafts = store.list_drafts(dkey)
    draft_status = dict(zip(drafts["draft_id"].astype(int), drafts["status"], strict=False)) if len(drafts) else {}
    ol, ev, changed = sync_bookings(t["order_lines"], t["promise_log"], t["order_events"], draft_status)
    if changed:
        t["order_lines"], t["order_events"] = ol, ev
        _save(store, dkey, order_lines=ol, order_events=ev)
    d = replace(data, sales_orders=t["sales_orders"], order_lines=t["order_lines"])
    return t, d, draft_status


def home_summary(*, data, res, store, dkey: str) -> dict:
    """Headline numbers for the Home card: on time to promise (last 4 weeks, and the last two ship weeks) and lines at risk."""
    if data.customers.empty:
        return {}
    t, d, draft_status = _load(data, store, dkey)
    start, end = kpi_window(d.settings.as_of_date, 4)
    k = delivery_kpis(d, t["sales_orders"], t["order_lines"], t["promise_log"], t["order_events"], d.wo_actuals, start, end)
    book = order_book(d, t["sales_orders"], t["order_lines"], res.schedule.orders, t["promise_log"], draft_status)
    wk = k.weekly.dropna(subset=["otd_promise"]) if len(k.weekly) else k.weekly
    return dict(otd_promise=k.otd_promise, target=KPI_TARGETS["otd_promise"], weekly=wk[["week", "otd_promise"]] if len(wk) else wk,
                last_week=float(wk["otd_promise"].iloc[-1]) if len(wk) else None,
                prev_week=float(wk["otd_promise"].iloc[-2]) if len(wk) > 1 else None,
                at_risk=int(book["at_risk"].sum()) if len(book) else 0,
                at_risk_confirmed=int((book["at_risk"] & book["status"].isin(CONFIRMED_STATUSES)).sum()) if len(book) else 0,
                to_confirm=int(len(confirmation_queue(t["sales_orders"], t["order_lines"], t["promise_log"], t["order_events"]))),
                awaiting=int((book["booking"] == "Awaiting approval").sum()) if len(book) else 0)


def render(*, data, scen, res, store, dkey: str, frozen_ops, lock_fz: bool, active: list[dict], cur: str,
           section: str = "intake") -> None:
    """One Order Promise page: ``section`` is one of SECTIONS (each is its own page in the navigation)."""
    t, d, draft_status = _load(data, store, dkey)
    fz = frozen_ops if lock_fz else None

    if d.customers.empty:
        st.info("This data has no customers table, so Order Promise has nothing to work with. Add the sheets customers, "
                "sales_orders and order_lines (see the blank template), or switch to the Sample company.")
        return
    if section == "intake":
        _intake(d, t, store, dkey)
    elif section == "promise":
        _promise_desk(d, t, store, dkey, scen, res, fz, active, cur)
    elif section == "book":
        _order_book(d, t, store, dkey, res, draft_status, data)
    elif section == "confirm":
        _confirmations(d, t, store, dkey)
    elif section == "closeout":
        _closeout(d, t, store, dkey)
    elif section == "kpis":
        _kpis(d, t, cur)
    else:
        raise ValueError(f"unknown Order Promise section {section!r}")


# --------------------------------------------------------------------------- Order intake
def _intake(d, t, store, dkey) -> None:
    so, ol = t["sales_orders"], t["order_lines"]
    at_intake = so[so["status"].isin(["Entered", "Validated"])]
    rows = []
    for h in at_intake.itertuples():
        header, lines = order_frames(so, ol, h.order_id)
        iss = validate_order(d, header, lines, so, ol)
        rows.append(dict(order_id=h.order_id, customer_id=h.customer_id, name=customer_row(d, h.customer_id)["name"],
                         po_number=h.po_number, requested_date=h.requested_date, lines=len(lines), status=h.status,
                         errors=int((iss["severity"] == "error").sum()), warnings=int((iss["severity"] == "warning").sum())))
    tab = pd.DataFrame(rows)
    c = st.columns(3)
    c[0].metric("Orders at intake", len(tab))
    c[1].metric("With errors (cannot be promised)", int((tab["errors"] > 0).sum()) if len(tab) else 0)
    c[2].metric("Ready to promise", int(((tab["errors"] == 0) & (tab["status"] == "Validated")).sum()) if len(tab) else 0)
    _table(tab.rename(columns={"lines": "Lines", "errors": "Errors", "warnings": "Warnings"}))

    if len(tab):
        st.markdown("**Check and fix an order**")
        pick = st.selectbox("Order", tab["order_id"].tolist(), key="op_in_pick",
                            format_func=lambda x: f"{x} · {tab.set_index('order_id').loc[x, 'name']}")
        _fix_order(d, t, store, dkey, pick)

    with st.expander("Enter a new order"):
        _new_order(d, t, store, dkey)
    with st.expander("Upload orders (CSV or Excel)"):
        _upload_orders(d, t, store, dkey)


def _fix_order(d, t, store, dkey, oid: str) -> None:
    so, ol = t["sales_orders"], t["order_lines"]
    header, lines = order_frames(so, ol, oid)
    custs = d.customers["customer_id"].tolist()
    items = item_master(d)
    item_ids = items["item_id"].tolist()
    h1, h2, h3, h4 = st.columns(4)
    cid = h1.selectbox("Customer", sorted(set(custs) | {header["customer_id"]}), key=f"op_fx_c_{oid}",
                       index=sorted(set(custs) | {header["customer_id"]}).index(header["customer_id"]),
                       format_func=lambda x: f"{x} {customer_row(d, x)['name']}" if x in custs else f"{x} (unknown)")
    po = h2.text_input("Customer PO", header.get("po_number", ""), key=f"op_fx_po_{oid}")
    req = h3.date_input("Requested date", pd.Timestamp(header["requested_date"]).date() if pd.notna(header.get("requested_date")) else d.settings.as_of_date,
                        key=f"op_fx_r_{oid}")
    ship = h4.text_input("Ship to", header.get("ship_to", ""), key=f"op_fx_s_{oid}")
    ed = lines[["line_no", "item_id", "qty", "uom", "requested_date"]].copy()
    ed["requested_date"] = pd.to_datetime(ed["requested_date"]).dt.date
    issues = validate_order(d, dict(header, customer_id=cid, po_number=po, requested_date=req, ship_to=ship), lines, so, ol)
    ed["check"] = [", ".join(f"{SEV_ICON[r.severity].split()[0]} {r.check}" for r in issues[issues["line_no"] == n].itertuples())
                   for n in ed["line_no"]]
    opts = sorted(set(item_ids) | set(ed["item_id"]))
    new = st.data_editor(
        ed, key=f"op_fx_ed_{oid}", hide_index=True, num_rows="dynamic", **_WD,
        column_config={
            "line_no": st.column_config.NumberColumn("Line", min_value=1, step=1),
            "item_id": st.column_config.SelectboxColumn("Item (fix)", options=opts, help="Pick an item from the item list"),
            "qty": st.column_config.NumberColumn("Qty"),
            "uom": st.column_config.TextColumn("UoM"),
            "requested_date": st.column_config.DateColumn("Requested (blank = order's)"),
            "check": st.column_config.TextColumn("Check", disabled=True),
        })
    hdr_issues = issues[issues["line_no"] == 0]
    if len(issues):
        show = issues.copy()
        show["severity"] = show["severity"].map(SEV_ICON)
        _table(show.rename(columns={"line_no": "Line (0 = order)"}))
    else:
        st.success("No errors or warnings.")
    if (hdr_issues["severity"] == "error").any():
        st.caption("Header errors: fix the customer or PO above.")
    if st.button("Save and validate", key=f"op_fx_save_{oid}", type="primary"):
        nl = new.drop(columns=["check"]).copy()
        nl = nl[nl["item_id"].notna() & (nl["item_id"].astype(str).str.strip() != "")]
        nl["order_id"] = oid
        nl["line_no"] = pd.to_numeric(nl["line_no"], errors="coerce").fillna(pd.Series(range(1, len(nl) + 1), index=nl.index)).astype(int)
        keep = ol[ol["order_id"] == oid].set_index("line_no")
        nl["line_status"] = "Entered"
        nl["notes"] = [keep["notes"].get(n, "") if n in keep.index else "" for n in nl["line_no"]]
        hdr = dict(header, customer_id=cid, po_number=po, requested_date=pd.Timestamp(req), ship_to=ship)
        iss = validate_order(d, hdr, nl, so, ol)
        stt = _validated_status(iss)
        nl["line_status"] = stt
        hdr["status"] = stt
        so2 = pd.concat([so[so["order_id"] != oid], normalize("sales_orders", pd.DataFrame([hdr]))], ignore_index=True)
        ol2 = pd.concat([ol[ol["order_id"] != oid], normalize("order_lines", nl)], ignore_index=True)
        n_err = int((iss["severity"] == "error").sum())
        ev = _events(t["order_events"], [dict(order_id=oid, line_no=0, event=stt if stt == "Validated" else "Entered",
                                              timestamp=now_utc(), user=ss_user(), note=f"{n_err} error(s) after fix", errors=n_err)])
        _save(store, dkey, sales_orders=so2, order_lines=ol2, order_events=ev)
        st.toast(f"{oid} saved: {'validated, ready to promise' if stt == 'Validated' else f'{n_err} error(s) left'}")
        st.rerun()


def ss_user() -> str:
    return str(st.session_state.get("op_who", "") or st.session_state.get("wb_who", "") or "")


def _add_orders(d, t, store, dkey, hdr: pd.DataFrame, lines: pd.DataFrame) -> list[str]:
    so, ol = t["sales_orders"], t["order_lines"]
    msgs, evs = [], []
    hdr = normalize("sales_orders", hdr)
    lines = normalize("order_lines", lines)
    for h in hdr.to_dict("records"):
        oid = h["order_id"]
        if oid in set(so["order_id"]):
            msgs.append(f"{oid} already exists: skipped.")
            continue
        ln = lines[lines["order_id"] == oid].copy()
        iss = validate_order(d, h, ln, so, ol)
        stt = _validated_status(iss)
        h["status"] = stt
        ln["line_status"] = stt
        n_err = int((iss["severity"] == "error").sum())
        so = pd.concat([so, normalize("sales_orders", pd.DataFrame([h]))], ignore_index=True)
        ol = pd.concat([ol, ln], ignore_index=True)
        evs.append(dict(order_id=oid, line_no=0, event="Entered", timestamp=now_utc(), user=h.get("entered_by", ""),
                        note=f"{n_err} error(s) on first entry", errors=n_err))
        if stt == "Validated":
            evs.append(dict(order_id=oid, line_no=0, event="Validated", timestamp=now_utc(), user=h.get("entered_by", ""), note=""))
        msgs.append(f"{oid}: {'validated' if stt == 'Validated' else f'{n_err} error(s), fix it in the list above'}.")
    _save(store, dkey, sales_orders=so, order_lines=ol, order_events=_events(t["order_events"], evs))
    return msgs


def _new_order(d, t, store, dkey) -> None:
    so = t["sales_orders"]
    nums = [int(x[3:]) for x in so["order_id"] if str(x).startswith("SO-") and str(x)[3:].isdigit()]
    c1, c2, c3 = st.columns(3)
    oid = c1.text_input("Order number", f"SO-{max(nums) + 1 if nums else 1001}", key="op_new_id")
    cid = c2.selectbox("Customer", d.customers["customer_id"].tolist(), key="op_new_c",
                       format_func=lambda x: f"{x} {customer_row(d, x)['name']}")
    po = c3.text_input("Customer PO", key="op_new_po")
    c4, c5, c6 = st.columns(3)
    odate = c4.date_input("Order date", d.settings.as_of_date, key="op_new_od")
    req = c5.date_input("Requested date", add_workdays(d.settings.as_of_date, 10), key="op_new_rd")
    who = c6.text_input("Entered by", key="op_new_by")
    items = item_master(d)
    blank = pd.DataFrame({"item_id": pd.Series([None, None], dtype=object), "qty": [1.0, None]})
    ed = st.data_editor(blank, key="op_new_lines", num_rows="dynamic", hide_index=True, **_WD,
                        column_config={"item_id": st.column_config.SelectboxColumn("Item", options=items["item_id"].tolist()),
                                       "qty": st.column_config.NumberColumn("Qty")})
    if st.button("Add order", key="op_new_add", disabled=not who.strip()):
        ln = ed[ed["item_id"].notna()].reset_index(drop=True)
        uom = dict(zip(items["item_id"], items["uom"], strict=False))
        lines = pd.DataFrame(dict(order_id=oid, line_no=range(1, len(ln) + 1), item_id=ln["item_id"], qty=ln["qty"],
                                  uom=ln["item_id"].map(uom), requested_date=None))
        hdr = pd.DataFrame([dict(order_id=oid, customer_id=cid, po_number=po, order_date=odate, requested_date=req,
                                 ship_to=customer_row(d, cid)["default_ship_to"], status="Entered", entered_by=who.strip())])
        for m in _add_orders(d, t, store, dkey, hdr, lines):
            st.toast(m)
        st.rerun()
    if not who.strip():
        st.caption("Enter who enters the order to add it.")


def _upload_orders(d, t, store, dkey) -> None:
    st.caption("One row per order line, with the columns: " + ", ".join(f"`{c}`" for c in ORDER_ENTRY_COLUMNS) + ".")
    tmpl = pd.DataFrame(columns=ORDER_ENTRY_COLUMNS).to_csv(index=False).encode("utf-8")
    st.download_button("Order entry template (CSV)", tmpl, "order_entry_template.csv", key="op_up_tmpl")
    f = st.file_uploader("Orders file", type=["csv", "xlsx"], key="op_up_file")
    who = st.text_input("Entered by", key="op_up_by")
    if f is not None and st.button("Add the orders in the file", key="op_up_add", disabled=not who.strip()):
        raw = pd.read_csv(io.BytesIO(f.getvalue())) if f.name.lower().endswith(".csv") else pd.read_excel(io.BytesIO(f.getvalue()))
        hdr, lines = entry_to_tables(raw, who.strip())
        for m in _add_orders(d, t, store, dkey, hdr, lines):
            st.toast(m)
        st.rerun()


# --------------------------------------------------------------------------- Promise desk
def _promise_desk(d, t, store, dkey, scen, res, fz, active, cur) -> None:
    ss = st.session_state
    so, ol = t["sales_orders"], t["order_lines"]
    ready = so[so["status"] == "Validated"]
    if ready.empty:
        st.info("No validated order is waiting for a promise. Validate one in Order intake.")
        return
    oid = st.selectbox("Order to promise", ready["order_id"].tolist(), key="op_pd_pick",
                       format_func=lambda x: f"{x} · {customer_row(d, so.set_index('order_id').loc[x, 'customer_id'])['name']}")
    header, lines = order_frames(so, ol, oid)
    cust = customer_row(d, header["customer_id"])
    iss = validate_order(d, header, lines, so, ol)
    if (iss["severity"] == "error").any():
        st.error("This order has validation errors and cannot be promised. Fix it in Order intake.")
        return
    st.markdown(f"**{cust['name']}** · class {cust['priority_class']} · PO {header['po_number']} · ordered "
                f"{pd.Timestamp(header['order_date']):%d %b} · requested {pd.Timestamp(header['requested_date']):%a %d %b %Y} · "
                f"pack and ship {int(cust['pack_ship_days'])} working day(s)")
    for w in iss[iss["severity"] == "warning"]["message"]:
        st.warning(w)

    choices = ss.setdefault("op_choices", {}).setdefault(oid, {})
    key = (oid, tuple(sorted(choices.items())), len(active), dkey)
    cache = ss.setdefault("op_cache", {})
    if key not in cache:
        if not st.button("Check the promise", type="primary", key=f"op_pd_run_{oid}") and not ss.get(f"op_ran_{oid}"):
            st.caption("Checks stock first (ATP), then capacity and material (CTP), and the levers when CTP misses the date. "
                       "Takes a few seconds per line.")
            return
        ss[f"op_ran_{oid}"] = True
        with st.spinner("Checking stock, capacity and material…"):
            cache.clear()
            cache[key] = promise_order(d, scen, header, lines, ol, choices=choices, in_force=in_force_actions(active),
                                       frozen_ops=fz, sched_orders=res.schedule.orders)
    results = cache[key]

    for r in results:
        ln = r["line"]
        it = item_master(d).set_index("item_id").loc[ln["item_id"]]
        st.markdown(f"#### Line {int(ln['line_no'])}: {ln['qty']:g} × {ln['item_id']} · {it['description']}")
        st.caption(f"Made to {it['make_to'].lower()} · requested {ln['requested_date']:%a %d %b}")
        if r.get("error"):
            st.error(r["error"])
            continue
        if r["atp"] is not None:
            a = r["atp"]
            st.markdown(f"**ATP:** {a['qty_by_request']:g} of {ln['qty']:g} uncommitted in stock for shipment on "
                        f"{ln['requested_date']:%d %b}" + (f"; the whole line is covered from {a['full_date']:%d %b}." if a["full_date"] else "."))
            with st.expander("Projected stock"):
                pa = a["projection"].copy()
                pa["date"] = pd.to_datetime(pa["date"])
                _table(pa.rename(columns={"date": "Date", "supply": "Supply", "demand": "Promised from stock",
                                          "balance": "Projected", "uncommitted": "Uncommitted", "sources": "Sources"}))
        opts = r["options"]
        tab = pd.DataFrame([dict(Option=o.name, Promise=o.promise_date, Meets="✓" if o.meets_request else "",
                                 **{"Extra spend": fmt_money(o.extra_cost, cur), "Penalty change": fmt_money(o.penalty_change, cur),
                                    "Orders that slip": ", ".join(o.others_later), "Breaks a confirmed promise": ", ".join(o.breaks_confirmed),
                                    "Why": o.note}) for o in opts])
        tab["Promise"] = pd.to_datetime(tab["Promise"])
        _table(tab)
        keys = [o.key for o in opts]
        label = {o.key: f"{o.name} → {o.promise_date:%a %d %b}" if o.promise_date else f"{o.name} → no date in the horizon" for o in opts}
        cur_pick = r["chosen"]
        pick = st.radio("Promise with", keys, index=keys.index(cur_pick), key=f"op_pd_opt_{oid}_{int(ln['line_no'])}",
                        format_func=lambda k, lab=label, rec=r["recommended"]: lab[k] + ("  (recommended)" if k == rec else ""),
                        horizontal=False)
        if pick != cur_pick:
            choices[int(ln["line_no"])] = pick
            for later in [int(x["line"]["line_no"]) for x in results if int(x["line"]["line_no"]) > int(ln["line_no"])]:
                choices.pop(later, None)
            st.rerun()
        opt = next(o for o in opts if o.key == pick)
        if opt.method == "CTP" and opt.eval is not None:
            _gantt(opt, r["wo_id"], ln, cust, d)
            if opt.material_ready:
                st.caption(f"Material ready {opt.material_ready:%d %b} ({opt.gating}), from this plan's material check. "
                           "FlowLine sees the new work order in the next production_schedule.csv.")

    st.divider()
    who = st.text_input("Your name (you propose; someone else approves in the Planning workbench)", key="op_who")
    picked = [next((o for o in r["options"] if o.key == r["chosen"]), None) for r in results]
    blocked = any(o is None or o.promise_date is None for o in picked)
    needs_draft = any(o is not None and o.actions for o in picked)
    if blocked:
        st.warning("A line has no promise date inside the horizon: choose another option or promise it by hand later.")
    if st.button("Accept and book" + (" (propose a workbench draft)" if needs_draft else ""), type="primary",
                 key=f"op_pd_accept_{oid}", disabled=blocked or not who.strip(), **_W):
        try:
            acts = [a.to_dict() for o in picked if o is not None for a in o.actions]
            ref = ""
            if acts:
                did = store.save_draft(dkey, f"Promise {oid} ({cust['name']})", acts)
                store.propose_draft(did, who)
                ref = f"Draft #{did}"
            out = book_order(header, results, so, ol, t["promise_log"], t["order_events"], who.strip(), ref)
            _save(store, dkey, sales_orders=out["sales_orders"], order_lines=out["order_lines"],
                  promise_log=out["promise_log"], order_events=out["order_events"])
            ss["op_cache"] = {}
            st.toast(f"{oid} promised" + (f"; {ref} waits for approval in the Planning workbench" if ref else " from stock"))
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))


def _gantt(opt, wo_id: str, ln: dict, cust: dict, d) -> None:
    ops = opt.eval.schedule.operations
    ops = ops[(ops["order_id"] == wo_id) & ops["start_date"].notna()].copy()
    if ops.empty:
        return
    ops["Finish"] = pd.to_datetime(ops["finish_date"]) + pd.Timedelta(days=1)
    ops["Start"] = pd.to_datetime(ops["start_date"])
    ops["Row"] = ops["wc_id"] + " " + ops["work_center"]
    rows = list(dict.fromkeys(ops.sort_values("Start")["Row"]))
    fig = px.timeline(ops, x_start="Start", x_end="Finish", y="Row", color_discrete_sequence=[ui.BLUE],
                      hover_data={"operation": True, "queue_wait_days": True, "overtime_hours": True, "Row": False})
    latest = add_workdays(ln["requested_date"], -int(cust["pack_ship_days"]))
    ui.add_due_lines(fig, rows, [latest] * len(rows), label="Latest finish for the requested date")
    ui.add_today(fig, d.settings.as_of_date)
    ui.style_fig(fig, height=80 + 34 * len(rows), title=f"Trial work order {wo_id}: {opt.name}")
    st.plotly_chart(fig, **_WP)


# --------------------------------------------------------------------------- Order book
def _order_book(d, t, store, dkey, res, draft_status, data) -> None:
    ss = st.session_state
    book = order_book(d, t["sales_orders"], t["order_lines"], res.schedule.orders, t["promise_log"], draft_status)
    c = st.columns(4)
    c[0].metric("Open lines", len(book))
    c[1].metric("At risk", int(book["at_risk"].sum()))
    c[2].metric("Awaiting approval", int((book["booking"] == "Awaiting approval").sum()))
    c[3].metric("Promised, not confirmed", int((book["status"] == "Promised").sum()))
    f1, f2, f3, f4 = st.columns([1.4, 1.2, 1.6, 0.8])
    cu = f1.multiselect("Customer", sorted(book["name"].dropna().unique()), key="op_ob_c")
    fa = f2.multiselect("Item family", sorted(book["product_family"].dropna().unique()), key="op_ob_f")
    stt = f3.multiselect("Status", [s for s in ("Entered", "Validated", "Promised", "Confirmed", "Released", "In production",
                                                "Completed", "On hold") if s in set(book["status"])], key="op_ob_s")
    risk = f4.checkbox("At risk only", key="op_ob_r")
    v = book
    if cu:
        v = v[v["name"].isin(cu)]
    if fa:
        v = v[v["product_family"].isin(fa)]
    if stt:
        v = v[v["status"].isin(stt)]
    if risk:
        v = v[v["at_risk"]]
    show = v.drop(columns=["customer_id", "order_date", "description"]).copy()
    show["at_risk"] = show["at_risk"].map({True: "⚠️", False: ""})
    _table(show, height=min(560, 40 + 35 * len(show)))
    st.download_button("Download the order book (CSV)", v.to_csv(index=False).encode("utf-8"), "order_book.csv", key="op_ob_dl")

    _repromise(d, t, store, dkey, book)
    with st.expander("History of an order"):
        ids = sorted(set(t["sales_orders"]["order_id"]))
        if ids:
            pick = st.selectbox("Order", ids, index=len(ids) - 1, key="op_ob_hist")
            _table(t["promise_log"][t["promise_log"]["order_id"] == pick])
            _table(t["order_events"][t["order_events"]["order_id"] == pick])
    with st.expander("Reset the order book"):
        st.caption("Puts the order tables back to the loaded data (the promises, splits and history made here are lost). "
                   "Workbench drafts and decisions in force are not touched.")
        if st.button("Reset the order book", key="op_ob_reset"):
            ss["op_confirm_reset"] = True
        if ss.get("op_confirm_reset"):
            y, n = st.columns(2)
            if y.button("Yes, reset it", key="op_ob_reset_yes"):
                _save(store, dkey, **{n_: getattr(data, n_) for n_ in TABLES})
                ss["op_confirm_reset"] = False
                ss["op_cache"] = {}
                st.rerun()
            if n.button("Keep it", key="op_ob_reset_no"):
                ss["op_confirm_reset"] = False
                st.rerun()
    st.caption(f"Closed, shipped and cancelled lines are left out ({len(t['order_lines'][t['order_lines']['line_status'].isin(CLOSED_STATUSES)])} lines). "
               f"Planned ship = scheduled finish + the customer's pack and ship days; a line is at risk when that passes its promise. "
               f"As of {date.fromisoformat(str(d.settings.as_of_date)):%d %b %Y}.")


# --------------------------------------------------------------------------- Re-promise (in the Order book)
def _repromise(d, t, store, dkey, book) -> None:
    risky = book[book["at_risk"] & book["status"].isin(CONFIRMED_STATUSES + ("Promised",))]
    st.markdown("**Re-promise at-risk lines**")
    if risky.empty:
        st.caption("No promised or confirmed line is at risk.")
        return
    st.caption("A re-promise needs a reason code. The new date is the planned ship date of the plan in force; the order "
               "then needs a revised confirmation (Confirmations).")
    idx = risky.set_index(["order_id", "line_no"])
    keys = [f"{r.order_id}/{int(r.line_no)}" for r in risky.itertuples()]

    def label(k: str) -> str:
        oid, n = k.split("/")
        r = idx.loc[(oid, int(n))]
        return f"{k} · {r['name']} · promised {pd.Timestamp(r['promise_date']):%d %b} → ships {pd.Timestamp(r['planned_ship']):%d %b}"

    pick = st.multiselect("Lines", keys, default=keys, key="op_rp_lines", format_func=label)
    c1, c2 = st.columns(2)
    reason = c1.selectbox("Reason code", REASON_CODES, key="op_rp_reason")
    who = c2.text_input("Your name", key="op_rp_who")
    if st.button("Re-promise to the planned ship date", key="op_rp_go", disabled=not (pick and who.strip())):
        ol, log, ev = t["order_lines"], t["promise_log"], t["order_events"]
        try:
            for k in pick:
                oid, n = k.split("/")
                r = idx.loc[(oid, int(n))]
                out = repromise(ol, log, ev, oid, int(n), pd.Timestamp(r["planned_ship"]).date(), reason, who, "Plan in force")
                ol, log, ev = out["order_lines"], out["promise_log"], out["order_events"]
            _save(store, dkey, order_lines=ol, promise_log=log, order_events=ev)
            st.toast(f"{len(pick)} line(s) re-promised ({reason}). Send the revised confirmations.")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))


# --------------------------------------------------------------------------- Confirmations
def _confirmations(d, t, store, dkey) -> None:
    so, ol = t["sales_orders"], t["order_lines"]
    q = confirmation_queue(so, ol, t["promise_log"], t["order_events"])
    c = st.columns(3)
    c[0].metric("Confirmations to send", int((q["kind"] == "Confirmation").sum()))
    c[1].metric("Revised confirmations to send", int((q["kind"] == "Revised confirmation").sum()))
    c[2].metric("Lines confirmed", int(ol["line_status"].isin(CONFIRMED_STATUSES).sum()))
    st.caption("The app drafts the confirmation (PDF and email text); you send it from your own mail, then mark it sent. "
               "Sent lines move to Confirmed and keep their date until re-promised.")
    name_of = dict(zip(d.customers["customer_id"], d.customers["name"], strict=False))
    if len(q):
        q2 = q.copy()
        q2["name"] = q2["customer_id"].map(name_of).fillna(q2["customer_id"])
        _table(q2[["order_id", "name", "po_number", "kind", "lines", "reasons"]].rename(
            columns={"kind": "Needs", "lines": "Lines", "reasons": "Re-promise reasons"}))
    to_send = set(q["order_id"])
    ids = q["order_id"].tolist() + sorted(set(so["order_id"]) - to_send)
    cust_of = so.set_index("order_id")["customer_id"]
    oid = st.selectbox("Order", ids, key="op_cf_pick",
                       format_func=lambda x: f"{x} · {name_of.get(cust_of.get(x, ''), '')}" + ("  (to send)" if x in to_send else ""))
    header, _ = order_frames(so, ol, oid)
    row = q[q["order_id"] == oid]
    revised = bool(len(row) and row["kind"].iloc[0] == "Revised confirmation")
    reasons = row["reasons"].iloc[0] if len(row) else ""
    lines = confirmation_lines(d, ol, oid)
    if lines["promise_date"].isna().all():
        st.info("This order has no promise yet: promise it in the Promise desk first.")
    else:
        text = confirmation_text(d, header, lines, revised, reasons)
        st.text_area("Email draft", text, height=300, key=f"op_cf_text_{oid}")
        b1, b2 = st.columns(2)
        b1.download_button("Confirmation (PDF)", confirmation_pdf(d, header, lines, revised, reasons),
                           f"confirmation_{oid}.pdf", mime="application/pdf", key=f"op_cf_pdf_{oid}", **_W)
        b2.download_button("Email text (TXT)", text.encode("utf-8"), f"confirmation_{oid}.txt", key=f"op_cf_txt_{oid}", **_W)
        if len(row):
            who = st.text_input("Your name", key="op_cf_who")
            if st.button("Mark as sent (lines confirmed)", type="primary", key=f"op_cf_send_{oid}", disabled=not who.strip()):
                out = confirm_order(so, ol, t["order_events"], oid, who)
                _save(store, dkey, sales_orders=out["sales_orders"], order_lines=out["order_lines"], order_events=out["order_events"])
                st.toast(f"{oid} confirmed")
                st.rerun()
    st.markdown("**Promise history of this order**")
    _table(t["promise_log"][t["promise_log"]["order_id"] == oid].rename(
        columns={"timestamp": "When", "old_date": "Old date", "new_date": "New date", "reason_code": "Reason",
                 "plan_version": "Booked with", "user": "By"}))


# --------------------------------------------------------------------------- Close-out
def _closeout(d, t, store, dkey) -> None:
    co = closeout_table(d, t["order_lines"], d.wo_actuals)
    c = st.columns(3)
    c[0].metric("Shipped lines to close", len(co))
    c[1].metric("With findings", int((co["findings"] != "").sum()) if len(co) else 0)
    c[2].metric(f"Open > {OPEN_DAYS} days after shipping", int(co["findings"].str.contains("Open ").sum()) if len(co) else 0)
    st.caption(f"Checks per work order (from wo_actuals): quantity produced vs ordered (over or short by more than {QTY_TOL_PCT:g}%), "
               f"actual vs routing hours (more than {HOURS_TOL_PCT:g}%), material issued vs BOM at standard cost (more than "
               f"{MATERIAL_TOL_PCT:g}%), and lines still open {OPEN_DAYS} days after shipping. Lines shipped from stock have no work order.")
    if co.empty:
        st.success("Nothing waiting for close-out.")
        return
    only = st.checkbox("Only lines with findings", key="op_co_only")
    v = co[co["findings"] != ""] if only else co
    _table(v.rename(columns={"work_order_id": "Work order", "qty_ordered": "Ordered", "qty_produced": "Produced",
                             "qty_var_pct": "Qty var %", "std_hours": "Routing h", "actual_hours": "Actual h",
                             "hours_var_pct": "Hours var %", "bom_material": "BOM material", "material_issued": "Issued",
                             "material_var_pct": "Material var %", "shipped_date": "Shipped", "days_since_ship": "Days since",
                             "findings": "Findings"}), height=min(520, 40 + 35 * len(v)))
    vi = v.set_index(["order_id", "line_no"])
    keys = [f"{r.order_id}/{int(r.line_no)}" for r in v.itertuples()]
    pick = st.multiselect("Lines to close", keys, key="op_co_pick")
    c1, c2 = st.columns(2)
    who = c1.text_input("Your name", key="op_co_who")
    note = c2.text_input("Close-out note (e.g. variance explained)", key="op_co_note")
    flagged = [k for k in pick if vi.loc[(k.split("/")[0], int(k.split("/")[1])), "findings"]]
    if flagged and not note.strip():
        st.warning(f"{len(flagged)} selected line(s) have findings: add a note that explains them before closing.")
    if st.button("Close the selected lines", type="primary", key="op_co_go",
                 disabled=not (pick and who.strip()) or bool(flagged and not note.strip())):
        out = close_lines(t["order_lines"], t["order_events"], [(k.split("/")[0], int(k.split("/")[1])) for k in pick], who, note)
        _save(store, dkey, order_lines=out["order_lines"], order_events=out["order_events"])
        st.toast(f"{out['closed']} line(s) closed")
        st.rerun()


# --------------------------------------------------------------------------- Delivery KPIs
def _kpis(d, t, cur) -> None:
    span = st.radio("Period (by ship date)", ["Last 4 weeks", "Last 12 weeks", "All"], horizontal=True, key="op_kpi_span")
    start, end = kpi_window(d.settings.as_of_date, {"Last 4 weeks": 4, "Last 12 weeks": 12}.get(span))
    k = delivery_kpis(d, t["sales_orders"], t["order_lines"], t["promise_log"], t["order_events"], d.wo_actuals, start, end)

    def card(col, label, val, target=None, unit="%", help_=None):
        if val is None:
            col.metric(label, "–", help=help_)
            return
        delta = None if target is None else f"{val - target:+.1f} vs target {target:g}{unit}"
        col.metric(label, f"{val:.1f}{unit}", delta, delta_color="normal", help=help_)

    c = st.columns(6)
    card(c[0], "On time to promise", k.otd_promise, KPI_TARGETS["otd_promise"], help_="Lines shipped on or before the promise date ÷ lines shipped")
    card(c[1], "On time to request", k.otd_request, KPI_TARGETS["otd_request"], help_="Lines shipped on or before the requested date ÷ lines shipped")
    card(c[2], "Production lead time", k.lead_time_days, unit=" wd", help_="Average of completion − release, working days")
    card(c[3], "Promise accuracy", k.promise_accuracy, KPI_TARGETS["promise_accuracy"],
         help_="Lines never re-promised for an internal reason ÷ lines confirmed")
    card(c[4], "Order entry accuracy", k.entry_accuracy, KPI_TARGETS["entry_accuracy"],
         help_="Orders with no validation error on first entry ÷ orders entered")
    card(c[5], "Quoted lead time", k.quoted_lead_days, unit=" d", help_="Average of promise date − order date (track only)")
    st.caption(f"{k.lines_shipped} lines shipped in the period. Targets from the Order Promise spec.")
    left, right = st.columns([1.3, 1])
    with left:
        if len(k.weekly):
            w = k.weekly.melt(id_vars=["week", "lines"], value_vars=["otd_promise", "otd_request"], var_name="kpi", value_name="pct")
            w["kpi"] = w["kpi"].map({"otd_promise": "To promise", "otd_request": "To request"})
            fig = px.line(w, x="week", y="pct", color="kpi", markers=True, color_discrete_sequence=[ui.NAVY, ui.AMBER],
                          labels={"week": "Ship week", "pct": "On-time delivery (%)", "kpi": ""})
            fig.add_hline(y=KPI_TARGETS["otd_promise"], line_dash="dot", line_color=ui.NAVY,
                          annotation_text=f"Target to promise {KPI_TARGETS['otd_promise']:g}%")
            fig.update_yaxes(range=[0, 105])
            st.plotly_chart(ui.style_fig(fig, height=340, title="On-time delivery by ship week"), **_WP)
    with right:
        if len(k.pareto):
            fig = px.bar(k.pareto, x="cause", y="lines", color_discrete_sequence=[ui.RED], text="lines",
                         labels={"cause": "", "lines": "Late lines"})
            fig.add_scatter(x=k.pareto["cause"], y=k.pareto["cum_pct"], yaxis="y2", mode="lines+markers", name="Cumulative %",
                            line=dict(color=ui.INK))
            fig.update_layout(yaxis2=dict(overlaying="y", side="right", range=[0, 105], title="Cumulative %"), showlegend=False)
            st.plotly_chart(ui.style_fig(fig, height=340, title="Lines shipped after the requested date, by cause"), **_WP)
    st.markdown("**Production lead time by item family** (working days, release to completion)")
    _table(k.lead_time_by_family.rename(columns={"product_family": "Family", "work_orders": "Work orders", "avg_days": "Average"}))
    with st.expander(f"Late lines ({len(k.late_lines)})"):
        ll = k.late_lines[["order_id", "line_no", "item_id", "requested_date", "promise_date", "shipped_date", "days_late", "cause"]]
        _table(ll.sort_values("days_late", ascending=False).rename(
            columns={"shipped_date": "Shipped", "days_late": "Days late", "cause": "Cause"}))
