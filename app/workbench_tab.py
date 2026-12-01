"""Planning workbench tab: plan status, draft and compare, propose and approve, urgent order check.

Kept apart from streamlit_app.py so the main file stays readable. ``render`` is called inside the tab.
"""

from __future__ import annotations

import inspect
from datetime import date, timedelta

import pandas as pd
import plotly.express as px
import streamlit as st
import ui_common as ui

from shopfloor.engine import Scenario, fmt_money, run
from shopfloor.models import COMPLETED_STATUS
from shopfloor.workbench import (
    ACTION_LABELS,
    Action,
    apply_actions,
    compare,
    describe,
    evaluate,
    frozen_moves,
    movers,
    urgent_order_check,
    validate,
)

LABEL_TO_KIND = {v: k for k, v in ACTION_LABELS.items() if k != "urgent_order"}
# width="stretch" on newer Streamlit, use_container_width on older ones
_W = {"width": "stretch"} if "width" in inspect.signature(st.button).parameters else {"use_container_width": True}
_WD = {"width": "stretch"} if "width" in inspect.signature(st.dataframe).parameters else {"use_container_width": True}
_WP = {"width": "stretch"} if "width" in inspect.signature(st.plotly_chart).parameters else {"use_container_width": True}


def _acts(dicts: list[dict]) -> list[Action]:
    return [Action.from_dict(d) for d in dicts]


HEADERS = {
    "order_id": "Order", "customer": "Customer", "priority": "Priority", "due_date": "Due", "scheduled_finish": "Finish",
    "days_late": "Days late", "schedule_status": "Status", "bottleneck_wc": "Bottleneck", "gating_factor": "Waiting for",
    "penalty_per_day": "Penalty / day", "week_start": "Week", "wc_id": "WC", "work_center": "Work centre",
    "utilization_vs_eff_pct": "Load %", "finish_published": "Finish (in force)", "finish_draft": "Finish (draft)",
    "shift_days": "Shift (days)", "status_published": "Status (in force)", "status_draft": "Status (draft)", "change": "Change",
    "seq": "Op", "published_start": "Published start", "draft_start": "Draft start", "draft_id": "#", "name": "Draft",
    "status": "Status", "proposed_by": "Proposed by", "proposed_at": "Proposed", "decided_by": "Decided by",
    "decided_at": "Decided", "decision_note": "Note", "version_id": "Plan version", "changes": "Changes", "kpi": "",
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


def render(*, data, scen: Scenario, res, store, dkey: str, frozen_ops, lock_fz: bool, active: list[dict],
           latest_vid: int | None, cur: str) -> None:
    s = data.settings
    ss = st.session_state
    ss.setdefault("wb_actions", [])        # the draft being edited (list of action dicts)
    ss.setdefault("wb_draft_id", None)
    ss.setdefault("wb_name", "")
    ss.setdefault("wb_slots", {})          # saved drafts to compare side by side: name -> actions
    fz = frozen_ops if lock_fz else None

    # ------------------------------------------------------------------ 1. Plan status
    st.subheader("1. Status of the plan in force")
    act = res.schedule.orders[res.schedule.orders["status"] != COMPLETED_STATUS]
    stt = act["schedule_status"].astype(str)
    n_late = int(stt.isin(["Late", "Beyond horizon"]).sum())
    n_risk = int(stt.str.startswith("At risk").sum())
    n_ok = int(len(act) - n_late - n_risk)
    fz_moved = int((res.alerts["area"] == "Frozen Zone").sum()) if not res.alerts.empty else 0
    comp = store.compare_schedule(res.schedule, latest_vid) if latest_vid is not None else None
    m = st.columns(6)
    m[0].metric("On track", n_ok)
    m[1].metric("At risk", n_risk)
    m[2].metric("Late or beyond horizon", n_late)
    m[3].metric("Frozen jobs moved", fz_moved)
    m[4].metric("Stable vs published", f"{comp.stability_pct:.0f}%" if comp else "–",
                help=(f"Orders finishing within ±1 day of {comp.baseline_label}" if comp else "No plan published yet."))
    m[5].metric("Decisions in force", len(active))

    need = act[stt.isin(["Late", "Beyond horizon"]) | stt.str.startswith("At risk")].copy()
    c1, c2 = st.columns([1.6, 1.0])
    with c1:
        st.markdown("**Needs a decision**: late and at-risk orders, worst first")
        if need.empty:
            st.success("Every open order is on track.")
        else:
            need["days_late"] = need["variance_days"].clip(lower=0)
            need = need.sort_values(["days_late", "priority"], ascending=[False, True])
            _table(need[["order_id", "customer", "priority", "due_date", "scheduled_finish", "days_late", "schedule_status",
                         "bottleneck_wc", "gating_factor", "penalty_per_day"]], height=min(320, 40 + 35 * len(need)))
    with c2:
        st.markdown(f"**Work centres over {s.max_util_pct:.0f}% load**, next 2 weeks")
        wk = res.schedule.weekly_wc_load
        if wk is not None and not wk.empty:
            soon = wk[pd.to_datetime(wk["week_start"]) < pd.Timestamp(s.as_of_date + timedelta(days=14))]
            hot = soon[soon["utilization_vs_eff_pct"] > s.max_util_pct]
            if hot.empty:
                st.success("No work centre over the limit.")
            else:
                _table(hot[["week_start", "wc_id", "work_center", "utilization_vs_eff_pct"]].sort_values(
                    "utilization_vs_eff_pct", ascending=False), height=min(320, 40 + 35 * len(hot)))
    if active:
        with st.expander(f"Decisions in force ({len(active)})"):
            for i, a in enumerate(active):
                a1, a2 = st.columns([6, 1])
                a1.markdown(f"- {describe(Action.from_dict(a))}  \n  <span style='color:{ui.INK2};font-size:.82rem'>"
                            f"{a.get('approved', '')}</span>", unsafe_allow_html=True)
                if a2.button("Remove", key=f"wb_rm_active_{i}"):
                    ss["wb_confirm_rm"] = i
            if ss.get("wb_confirm_rm") is not None and ss["wb_confirm_rm"] < len(active):
                i = ss["wb_confirm_rm"]
                st.warning(f"Remove '{describe(Action.from_dict(active[i]))}'? The plan re-runs without it.")
                y, n = st.columns(2)
                if y.button("Yes, remove it", key="wb_rm_yes"):
                    store.save_plan_actions(dkey, [a for j, a in enumerate(active) if j != i])
                    ss["wb_confirm_rm"] = None
                    st.rerun()
                if n.button("Keep it", key="wb_rm_no"):
                    ss["wb_confirm_rm"] = None
                    st.rerun()
    for w in res.plan_action_warnings:
        st.warning(w + " Remove it under Decisions in force if it is no longer needed.")

    st.divider()

    # ------------------------------------------------------------------ 2. Urgent order check
    st.subheader("2. Urgent order: can we take it, and by when?")
    fams = sorted(data.routings["product_family"].unique())
    colours = sorted(set(data.orders["colour_group"].astype(str)) | {"Standard White"})
    with st.form("wb_urgent_form"):
        u = st.columns(4)
        u_id = u[0].text_input("Order number", value=f"CO-NEW-{len(data.orders) + 1}")
        u_cust = u[1].text_input("Customer", value="")
        u_fam = u[2].selectbox("Product family (must have a routing)", fams)
        u_qty = u[3].number_input("Quantity", min_value=0.0, value=1.0, step=1.0)
        v = st.columns(4)
        u_due = v[0].date_input("Requested date", value=s.as_of_date + timedelta(days=14))
        u_pen = v[1].number_input(f"Penalty per day late ({cur})", min_value=0.0, value=0.0, step=50.0)
        u_val = v[2].number_input(f"Sell value ({cur})", min_value=0.0, value=0.0, step=500.0)
        u_col = v[3].selectbox("Colour group", colours, index=colours.index("Standard White"))
        w = st.columns([1.2, 1.0, 1.8])
        u_mat_mode = w[0].radio("Material", ["From MRP / FlowLine", "Ready on a date"], horizontal=True)
        u_mat = w[1].date_input("Material ready", value=s.as_of_date)
        w[2].caption("From MRP uses the family's usual item and its BOM. If the parts are special, give the date they "
                     "will be here.")
        go_check = st.form_submit_button("Check feasibility", type="primary")
    if go_check:
        order = dict(order_id=u_id.strip(), customer=u_cust.strip() or "Urgent customer", product_family=u_fam, qty=u_qty,
                     due_date=u_due.isoformat(), penalty_per_day=u_pen, sell_price=u_val, colour_group=u_col,
                     material_ready=u_mat.isoformat() if u_mat_mode == "Ready on a date" else None)
        with st.spinner("Scheduling three options..."):
            ss["wb_urgent"] = dict(order=order, result=urgent_order_check(data, scen, order, _acts(active) + _acts(ss["wb_actions"]), fz))
    ur = ss.get("wb_urgent")
    if ur:
        r = ur["result"]
        if r.get("error"):
            st.error(r["error"])
        else:
            o = ur["order"]
            q = r["quote_date"]
            (st.success if q and pd.Timestamp(q) <= pd.Timestamp(o["due_date"]) else st.warning)(
                f"**{o['order_id']}**: quote **{q:%a %d %b %Y}**. {r['basis']}" if q else f"**{o['order_id']}**: {r['basis']}")
            rows = []
            for opt in r["options"]:
                rows.append({"Option": opt["name"], "Start": opt["start"], "Finish": opt["finish"],
                             "Meets requested date": "Yes" if opt["meets_due"] else "No",
                             "Other orders later": opt["others_later"], "Their extra days": opt["others_late_days"],
                             f"Extra spend ({cur})": opt["extra_cost"], f"Penalty change ({cur})": opt["penalty_change"],
                             "How": opt["note"]})
            _table(pd.DataFrame(rows))
            b = st.columns(len(r["options"]))
            for i, opt in enumerate(r["options"]):
                if b[i].button(f"Add '{opt['name']}' to the draft", key=f"wb_add_urgent_{i}", **_W):
                    keep = [a for a in ss["wb_actions"] if a["params"].get("order_id") != o["order_id"]]
                    ss["wb_actions"] = keep + [a.to_dict() for a in opt["actions"]]
                    st.rerun()
            with st.expander("Which orders move in each option"):
                for opt in r["options"]:
                    st.markdown(f"**{opt['name']}**")
                    _table(opt["movers"])

    st.divider()

    # ------------------------------------------------------------------ 3. Draft and compare
    st.subheader("3. Draft: try changes and compare")
    drafts = store.list_drafts(dkey)
    editable = drafts[drafts["status"] == "Draft"] if not drafts.empty else drafts
    d1, d2, d3 = st.columns([2.0, 1.4, 1.0])
    ss["wb_name"] = d1.text_input("Draft name", value=ss["wb_name"] or f"Draft {date.today():%d %b}")
    opts = ["(new draft)"] + [f"#{r.draft_id} {r.name}" for r in editable.itertuples()] if not editable.empty else ["(new draft)"]
    pick = d2.selectbox("Open a saved draft", opts)
    if d3.button("Open", **_W) and pick != "(new draft)":
        did = int(pick.split()[0][1:])
        dr = store.get_draft(did)
        ss["wb_actions"], ss["wb_draft_id"], ss["wb_name"] = dr["actions"], did, dr["name"]
        st.rerun()

    with st.expander("Add a change", expanded=not ss["wb_actions"]):
        kind_label = st.selectbox("Change", list(LABEL_TO_KIND), key="wb_kind")
        kind = LABEL_TO_KIND[kind_label]
        # orders as the draft sees them: the data plus urgent orders approved or added in this draft
        draft_data = apply_actions(data, _acts(active) + _acts(ss["wb_actions"]))[0]
        open_ids = list(draft_data.orders.loc[draft_data.orders["status"] != COMPLETED_STATUS, "order_id"])
        p: dict = {}
        f = st.columns(4)
        if kind in ("rank", "pin", "hold", "allow_ot", "subcontract"):
            p["order_id"] = f[0].selectbox("Order", open_ids, key="wb_ord")
        if kind == "rank":
            p["rank"] = int(f[1].number_input("Rank (1 = first)", min_value=1, value=1, step=1, key="wb_rank"))
        if kind in ("pin", "hold"):
            p["date"] = f[1].date_input("Date", value=s.as_of_date + timedelta(days=1), key="wb_date").isoformat()
        if kind == "pin":
            p["wc_id"] = f[2].selectbox("Work centre (blank = whole order)", [""] + list(data.work_centers["wc_id"]), key="wb_pin_wc")
        if kind == "overtime":
            p["wc_id"] = f[0].selectbox("Work centre", list(data.work_centers["wc_id"]), key="wb_ot_wc")
            p["date_from"] = f[1].date_input("From", value=s.as_of_date, key="wb_ot_from").isoformat()
            p["date_to"] = f[2].date_input("To", value=s.as_of_date + timedelta(days=4), key="wb_ot_to").isoformat()
            p["hours_per_day"] = float(f[3].number_input("Hours a day", min_value=0.5, value=4.0, step=0.5, key="wb_ot_h"))
            p["weekdays_only"] = st.checkbox("Weekdays only", value=True, key="wb_ot_wd")
        if kind == "move_wc":
            p["order_id"] = f[0].selectbox("Order", open_ids, key="wb_mv_ord")
            fam = draft_data.orders.set_index("order_id")["product_family"].get(p["order_id"])
            src_wcs = list(draft_data.routings.loc[draft_data.routings["product_family"] == fam, "wc_id"])
            p["from_wc"] = f[1].selectbox("From", src_wcs, key="wb_mv_from") if src_wcs else ""
            dep = data.work_centers.set_index("wc_id")["department"]
            alts = [w for w in data.work_centers["wc_id"] if w != p["from_wc"] and dep.get(w) == dep.get(p["from_wc"])]
            p["to_wc"] = f[2].selectbox("To", alts or [""], key="wb_mv_to")
        if kind == "downtime":
            p["wc_id"] = f[0].selectbox("Work centre", list(data.work_centers["wc_id"]), key="wb_dt_wc")
            p["date_from"] = f[1].date_input("From", value=s.as_of_date + timedelta(days=1), key="wb_dt_from").isoformat()
            p["date_to"] = f[2].date_input("To", value=s.as_of_date + timedelta(days=2), key="wb_dt_to").isoformat()
            p["available_pct"] = float(f[3].number_input("Capacity left (%)", min_value=0, max_value=99, value=0, step=10, key="wb_dt_pct"))
            p["reason"] = st.text_input("Reason", value="Breakdown", key="wb_dt_reason")
        if kind == "subcontract":
            fam = draft_data.orders.set_index("order_id")["product_family"].get(p["order_id"])
            rt = data.routings[data.routings["product_family"] == fam].merge(
                data.work_centers[["wc_id", "subcontract_capable"]], on="wc_id")
            labels = {int(r.seq): f"{int(r.seq)} {r.operation} ({r.wc_id}{'' if r.subcontract_capable else ', not subcontract-capable'})"
                      for r in rt.itertuples()}
            p["seq"] = f[1].selectbox("Operation", list(labels), format_func=lambda k: labels[k], key="wb_sub_seq") if labels else 0
        a_new = Action(kind, p)
        msg = validate(a_new, apply_actions(data, _acts(active) + _acts(ss["wb_actions"]))[0])
        st.caption(describe(a_new))
        if st.button("Add to the draft", type="primary", disabled=bool(msg), key="wb_add"):
            ss["wb_actions"] = ss["wb_actions"] + [a_new.to_dict()]
            st.rerun()
        if msg:
            st.warning(msg)

    if not ss["wb_actions"]:
        st.info("The draft is empty. Add a change above, or take an option from the urgent order check.")
    else:
        st.markdown("**Changes in this draft**")
        for i, a in enumerate(ss["wb_actions"]):
            x1, x2 = st.columns([8, 1])
            x1.markdown(f"{i + 1}. {describe(Action.from_dict(a))}")
            if x2.button("✕", key=f"wb_rm_{i}", help="Remove this change"):
                ss["wb_actions"] = [b for j, b in enumerate(ss["wb_actions"]) if j != i]
                st.rerun()

        base = evaluate(data, scen, _acts(active), fz, lock_fz)
        draft = evaluate(data, scen, _acts(active) + _acts(ss["wb_actions"]), fz, lock_fz)
        others = {"This draft": draft}
        for nm, acts in ss["wb_slots"].items():
            others[nm] = evaluate(data, scen, _acts(active) + _acts(acts), fz, lock_fz)
        cmp = compare(base, others).rename(columns={"Published": "Plan in force"})
        money = ("Penalty exposure", "Extra spend (overtime, subcontract, expedite)", "Penalty + extra spend")
        show = cmp.drop(columns=["better"]).copy()
        for col in show.columns[1:]:
            show[col] = [fmt_money(v, cur) if k in money else (f"{v:.1f}" if isinstance(v, float) else v)
                         for k, v in zip(show["kpi"], show[col], strict=False)]
        cc1, cc2 = st.columns([1.3, 1.0])
        with cc1:
            st.markdown("**Plan in force vs draft**")
            _table(show)
        with cc2:
            gain = base.kpis["total_cost"] - draft.kpis["total_cost"]
            (st.success if gain > 0 else st.warning)(
                f"Net effect of this draft: **{fmt_money(gain, cur)}** "
                f"({'saves' if gain > 0 else 'costs'} penalty + extra spend), OTD {base.kpis['otd_pct']:.1f}% → "
                f"{draft.kpis['otd_pct']:.1f}%, late orders {base.kpis['orders_late']} → {draft.kpis['orders_late']}.")
            for w in draft.warnings:
                st.warning(w)
            fm = frozen_moves(draft, fz, data)
            if not fm.empty:
                st.error(f"This draft moves {len(fm)} frozen operation(s). Tell the floor before the shift if it is approved.")
                _table(fm)
            k1, k2 = st.columns(2)
            slot = k1.text_input("Keep as", value=f"Option {chr(65 + len(ss['wb_slots']) % 26)}", key="wb_slot_name")
            if k2.button("Keep to compare", **_W):
                ss["wb_slots"][slot] = list(ss["wb_actions"])
                st.rerun()
            if ss["wb_slots"] and st.button("Clear kept options", **_W):
                ss["wb_slots"] = {}
                st.rerun()

        mv = movers(base, draft)
        st.markdown(f"**Orders that move** ({len(mv)})")
        _table(mv)
        if not mv.empty:
            ops = draft.schedule.operations
            ops = ops[ops["order_id"].isin(mv["order_id"]) & ops["start_date"].notna()].copy()
            if not ops.empty:
                fig = px.timeline(ops, x_start="start_date", x_end="finish_date", y="order_id", color="work_center",
                                  hover_data=["operation", "overtime_hours", "subcontract_hours"],
                                  color_discrete_sequence=px.colors.qualitative.Safe)
                rows = list(ops.groupby("order_id")["start_date"].min().sort_values().index)
                due = draft.schedule.orders.set_index("order_id")["due_date"]
                ui.add_due_lines(fig, rows, [due.get(r) for r in rows])
                ui.add_today(fig, s.as_of_date)
                st.plotly_chart(ui.style_fig(fig, max(260, 80 + 28 * len(rows))), **_WP)
                st.caption("Draft schedule of the orders that move. Red line: due date. Dotted line: today.")

    st.divider()

    # ------------------------------------------------------------------ 4. Propose and approve
    st.subheader("4. Propose and approve")
    p1, p2, p3 = st.columns([1.2, 1.2, 1.0])
    who = p1.text_input("Your name", key="wb_who")
    if p2.button("Save draft", disabled=not ss["wb_actions"], **_W):
        ss["wb_draft_id"] = store.save_draft(dkey, ss["wb_name"], ss["wb_actions"], ss["wb_draft_id"])
        st.toast(f"Saved draft #{ss['wb_draft_id']}")
        st.rerun()
    if p3.button("Propose for approval", type="primary", disabled=not ss["wb_actions"] or not who.strip(), **_W):
        did = store.save_draft(dkey, ss["wb_name"], ss["wb_actions"], ss["wb_draft_id"])
        store.propose_draft(did, who)
        ss["wb_actions"], ss["wb_draft_id"], ss["wb_name"] = [], None, ""
        st.toast(f"Draft #{did} proposed by {who}")
        st.rerun()
    if not who.strip():
        st.caption("Enter your name to propose a draft or to approve one. The approver must be someone other than the proposer.")

    drafts = store.list_drafts(dkey)
    if drafts.empty:
        st.caption("No drafts saved yet.")
        return
    _table(drafts.rename(columns={"actions": "changes"}))
    pending = drafts[drafts["status"] == "Proposed"]
    if pending.empty:
        return
    sel = st.selectbox("Review a proposed draft", [f"#{r.draft_id} {r.name} (proposed by {r.proposed_by})" for r in pending.itertuples()])
    did = int(sel.split()[0][1:])
    dr = store.get_draft(did)
    for i, a in enumerate(dr["actions"]):
        st.markdown(f"{i + 1}. {describe(Action.from_dict(a))}")
    rev = evaluate(data, scen, _acts(active) + _acts(dr["actions"]), fz, lock_fz)
    base = evaluate(data, scen, _acts(active), fz, lock_fz)
    gain = base.kpis["total_cost"] - rev.kpis["total_cost"]
    st.info(f"Against the plan in force: OTD {base.kpis['otd_pct']:.1f}% → {rev.kpis['otd_pct']:.1f}%, late orders "
            f"{base.kpis['orders_late']} → {rev.kpis['orders_late']}, net {fmt_money(gain, cur)}."
            + (f" Moves {len(frozen_moves(rev, fz, data))} frozen operation(s)." if not frozen_moves(rev, fz, data).empty else ""))
    note = st.text_input("Decision note", key="wb_note")
    a1, a2 = st.columns(2)
    if a1.button("Approve and publish", type="primary", disabled=not who.strip(), **_W):
        try:
            if who.strip().lower() == dr["proposed_by"].strip().lower():
                raise ValueError("The approver must be someone other than the person who proposed it.")
            stamp = f"proposed by {dr['proposed_by']}, approved by {who.strip()}"
            new_active = active + [dict(a, approved=f"Draft #{did}: {stamp}") for a in dr["actions"]]
            plan = run(data, Scenario(**{**vars(scen), "plan_actions": new_active}))
            vid = store.publish_plan(dkey, scen.name, plan.summary(), plan.schedule, label=f"Draft #{did}: {dr['name']}",
                                     notes=f"{stamp}. {note}".strip())
            store.decide_draft(did, True, who, note, vid)
            store.save_plan_actions(dkey, new_active)
            st.toast(f"Approved and published as plan version v{vid}")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
    if a2.button("Reject", disabled=not who.strip(), **_W):
        try:
            store.decide_draft(did, False, who, note)
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))

