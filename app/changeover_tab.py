"""Changeovers tab: sequencing levers per machine-week (with a due-date guard) and moving jobs to an alternate machine.

Meant for plants with SKU specs and a changeover matrix (the sheet plant sample). Proposals go into the Planning
workbench draft, so they are compared, proposed and approved like any other plan change.
"""

from __future__ import annotations

import inspect
from datetime import timedelta

import pandas as pd
import streamlit as st

from shopfloor.engine import fmt_money
from shopfloor.sequencing import (
    LEVERS,
    alternates,
    history_sequence_gap,
    lever_actions,
    lever_options,
    move_candidates,
)
from shopfloor.workbench import Action, evaluate

_W = {"width": "stretch"} if "width" in inspect.signature(st.button).parameters else {"use_container_width": True}
_WD = {"width": "stretch"} if "width" in inspect.signature(st.dataframe).parameters else {"use_container_width": True}


def _table(df: pd.DataFrame, **kw) -> None:
    if df is None or df.empty:
        st.caption("Nothing to show.")
        return
    d = df.copy()
    for c in d.columns:
        if pd.api.types.is_datetime64_any_dtype(d[c]):
            d[c] = d[c].dt.strftime("%Y-%m-%d")
    st.dataframe(d, hide_index=True, **_WD, **kw)


def _acts(dicts: list[dict]) -> list[Action]:
    return [Action.from_dict(x) for x in dicts]


def _add_to_draft(actions: list[dict], label: str) -> None:
    ss = st.session_state
    ss.setdefault("wb_actions", [])
    ss["wb_actions"] = ss["wb_actions"] + actions
    st.toast(f"{label}: {len(actions)} change(s) added to the draft. Compare and propose it in Planning workbench → 3 and 4.")


def render(*, data, scen, active: list[dict], frozen_ops, lock_fz: bool, cur: str) -> None:
    if data.sku_specs.empty or data.changeover_matrix.empty:
        st.info("Changeovers needs SKU specs and a changeover matrix (tables sku_specs and changeover_matrix), as in the "
                "Cedarline Box Co. sample. Pick it under Sample company in the sidebar.")
        return
    s = data.settings
    fz = frozen_ops if lock_fz else None
    plan = evaluate(data, scen, _acts(active), fz, lock_fz)
    monday = s.as_of_date - timedelta(days=s.as_of_date.weekday())
    weeks = [monday + timedelta(weeks=k) for k in range(0, 4)]
    mx_wcs = sorted(set(data.changeover_matrix["wc_id"]))

    # ------------------------------------------------------------------ 1. sequencing levers
    st.subheader("1. Cut setup time: sequence a machine's week")
    st.caption("Setup minutes come from the changeover matrix: the sum of what changes between one job and the next (size, "
               "flute, wall, plates, ink wash-ups, die). Each lever re-orders the machine's jobs for the week; the due-date guard "
               "checks the day each job must leave the machine (its due date minus one day per later operation).")
    c1, c2 = st.columns(2)
    wc = c1.selectbox("Machine", mx_wcs, index=mx_wcs.index("RDC-1") if "RDC-1" in mx_wcs else 0, key="co_wc")
    wk = c2.selectbox("Week", weeks, index=1 if len(weeks) > 1 else 0, key="co_week", format_func=lambda d: f"Week of {d:%a %d %b}")
    gap = history_sequence_gap(data, wc)
    if gap["days"]:
        st.caption(f"History on {wc} ({gap['days']} days of the job log): the actual run order cost {gap['actual']:,.0f} setup minutes; "
                   f"the combined sequence would have cost {gap['lever']:,.0f} ({gap['gap_pct']:+.1f}% more as run).")
    res = lever_options(data, plan, wc, wk)
    if res["summary"].empty:
        st.info(f"The plan runs no jobs on {wc} that week.")
    else:
        sm = res["summary"].copy()
        sm["Due-date guard"] = ["✓ no job made late" if x else "⚠ makes jobs late" for x in sm["safe"]]
        _table(sm[["name", "jobs", "setup_min", "saved_min", "saved_pct", "avg_setup", "last_finish", "newly_late", "Due-date guard"]].rename(
            columns={"name": "Lever", "jobs": "Jobs", "setup_min": "Setup min", "saved_min": "Saved min", "saved_pct": "Saved %",
                     "avg_setup": "Avg setup", "last_finish": "Last job finishes", "newly_late": "Jobs made late"}))
        best_safe = sm[(sm["lever"] != "current") & sm["safe"]].sort_values("saved_min", ascending=False)
        default = best_safe["lever"].iloc[0] if len(best_safe) else "guarded"
        levers = [x for x in LEVERS if x != "current"]
        pick = st.radio("Look at", levers, index=levers.index(default), key="co_lever", format_func=lambda x: LEVERS[x], horizontal=True)
        row = sm.set_index("lever").loc[pick]
        run = res["runs"][pick].merge(data.sku_specs[["item_id", "inks", "flute", "wall", "length_in", "width_in", "die_id"]],
                                      on="item_id", how="left")
        _table(run[["order_id", "item_id", "inks", "flute", "wall", "length_in", "width_in", "die_id", "qty", "setup_min", "run_min",
                    "start_day", "finish_day", "latest_day", "late"]].rename(columns={"late": "Late"}), height=min(460, 40 + 35 * len(run)))
        accept = True
        if not bool(row["safe"]):
            st.warning(f"Trade-off: {LEVERS[pick]} saves {row['saved_min']:,.0f} setup minutes but makes {int(row['newly_late'])} job(s) "
                       f"late: {row['newly_late_orders']}.")
            accept = st.checkbox("Accept this trade-off", key="co_accept")
        if st.button(f"Add this sequence to the workbench draft ({len(run)} pins on {wc})", type="primary", key="co_add",
                     disabled=pick == "current" or not accept or float(row["saved_min"]) <= 0):
            _add_to_draft(lever_actions(res["runs"][pick], wc, pick), LEVERS[pick])

    st.divider()

    # ------------------------------------------------------------------ 2. alternate machine
    st.subheader("2. Overloaded machine: move jobs to an alternate, or pay for overtime")
    load_wcs = [w for w in data.work_centers["wc_id"] if alternates(data, w)]
    if not load_wcs:
        st.caption("No machine has an alternate in the same department.")
        return
    c1, c2, c3 = st.columns(3)
    src = c1.selectbox("Overloaded machine", load_wcs, index=load_wcs.index("FFG-1") if "FFG-1" in load_wcs else 0, key="co_src")
    wk2 = c2.selectbox("Week", weeks, key="co_week2", format_func=lambda d: f"Week of {d:%a %d %b}")
    ot_h = c3.number_input("Overtime alternative: extra hours a day (incl. Saturday)", min_value=0.0, max_value=12.0, value=4.0, step=1.0,
                           key="co_ot_h")
    mc = move_candidates(data, plan, src, wk2)
    if mc.empty:
        st.info(f"No jobs on {src} that week.")
        return
    _table(mc.rename(columns={"to_wc": "Could move to", "can_run": "Can run", "reason": "Why not"}), height=min(380, 40 + 35 * len(mc)))
    ok = mc[mc["can_run"]]
    default = ok[ok["status"].isin(["Late"])]["order_id"].tolist()
    keys = list(dict.fromkeys(ok["order_id"]))
    sel = st.multiselect("Jobs to move", keys, default=[k for k in default if k in keys], key="co_sel")
    if not sel:
        return
    to = {o: ok[ok["order_id"] == o]["to_wc"].iloc[0] for o in sel}
    move_acts = [Action("move_wc", dict(order_id=o, from_wc=src, to_wc=to[o])) for o in sel]
    ot_acts = [Action("overtime", dict(wc_id=src, date_from=wk2.isoformat(), date_to=(wk2 + timedelta(days=5)).isoformat(),
                                       hours_per_day=float(ot_h), weekdays_only=False))] if ot_h > 0 else []
    base = plan
    mv = evaluate(data, scen, _acts(active) + move_acts, fz, lock_fz)
    rows = [dict(Option="Plan in force", **{"Late orders": base.kpis["orders_late"], "Late days": base.kpis["total_late_days"],
                                           "Extra spend": fmt_money(base.kpis["extra_cost"], cur), "Penalty exposure": fmt_money(base.kpis["penalty_exposure"], cur)}),
            dict(Option=f"Move {len(sel)} job(s) to {', '.join(sorted(set(to.values())))}",
                 **{"Late orders": mv.kpis["orders_late"], "Late days": mv.kpis["total_late_days"],
                    "Extra spend": fmt_money(mv.kpis["extra_cost"] - base.kpis["extra_cost"], cur),
                    "Penalty exposure": fmt_money(mv.kpis["penalty_exposure"], cur)})]
    if ot_acts:
        ot = evaluate(data, scen, _acts(active) + ot_acts, fz, lock_fz)
        rows.append(dict(Option=f"Overtime on {src}: {ot_h:g} h a day, Mon to Sat",
                         **{"Late orders": ot.kpis["orders_late"], "Late days": ot.kpis["total_late_days"],
                            "Extra spend": fmt_money(ot.kpis["extra_cost"] - base.kpis["extra_cost"], cur),
                            "Penalty exposure": fmt_money(ot.kpis["penalty_exposure"], cur)}))
    _table(pd.DataFrame(rows))
    st.caption("A moved job runs at the alternate machine's speed and setup; it needs that machine's print stations and blank size.")
    b1, b2 = st.columns(2)
    if b1.button("Add the moves to the workbench draft", key="co_add_moves", **_W):
        _add_to_draft([a.to_dict() for a in move_acts], "Move to alternate machine")
    if ot_acts and b2.button("Add the overtime to the workbench draft", key="co_add_ot", **_W):
        _add_to_draft([a.to_dict() for a in ot_acts], "Overtime")
