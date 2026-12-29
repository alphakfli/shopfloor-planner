"""Time study page: studies, live stopwatch, crew comparison and line trial (one page of the Improve group).

The stopwatch runs in the browser (app/stopwatch): the server only receives finished laps when the observer presses Stop.
Nothing on this page changes the plan by itself. A standard goes out as a Planning workbench draft and reaches the
routing when someone else approves it there.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from kaizen_common import WD, W, fmt_sec, save, send_for_approval, table

from shopfloor import crew_options as co
from shopfloor import standard_work as sw
from shopfloor.line_balance import assign_stations, takt_seconds
from shopfloor.time_study import ABNORMAL_REASONS, default_allowance_pct
from shopfloor.workbench import Action, evaluate

VIEWS = ("Studies", "Stopwatch", "Crew comparison", "Line trial")
_PICK = {"Stopwatch": "kz_sw_pick", "Crew comparison": "kz_cc_pick"}   # the study picker of a view, kept in the address
_stopwatch = components.declare_component("shopfloor_stopwatch", path=str(Path(__file__).resolve().parent / "stopwatch"))


def _go(view: str, **state) -> None:
    """Open another view on the next run, with its pickers set."""
    st.session_state["kz_ts_goto"] = dict(state, kz_ts_view=view)


def render(d, d_live, store, dkey: str, scen, fz, active: list[dict]) -> None:
    ss, qp = st.session_state, st.query_params
    if "kz_ts_view" not in ss and qp.get("view") in VIEWS:   # the page was refreshed: come back to the same view and study
        ss["kz_ts_view"] = qp["view"]
        if qp.get("study") and ss["kz_ts_view"] in _PICK:
            ss[_PICK[ss["kz_ts_view"]]] = qp["study"]
    for k, v in ss.pop("kz_ts_goto", {}).items():
        ss[k] = v
    st.subheader("Time study")
    view = st.radio("View", VIEWS, horizontal=True, key="kz_ts_view", label_visibility="collapsed")
    if view == "Stopwatch":
        _stopwatch_view(d, store, dkey)
    elif view == "Crew comparison":
        _crew_view(d, store, dkey)
    elif view == "Line trial":
        _trial_view(d, store, dkey, scen, fz, active)
    else:
        _studies(d, d_live, store, dkey, scen, fz, active)
    here = {"view": view, "study": (ss.get(_PICK[view]) if view in _PICK else "") or "", "plant": ss.get("sf_sample") or "", "source": ss.get("sf_src") or ""}
    for k, v in here.items():   # a refresh starts a new session: the address is what brings the observer back here
        if qp.get(k, "") != v:
            if v:
                qp[k] = v
            else:
                del qp[k]


def _step_elements(d, fam: str, seq: int, wc: str, kind: str = "run") -> pd.DataFrame:
    el = d.work_elements
    return el[(el["product_family"] == fam) & (el["seq"] == int(seq)) & (el["wc_id"] == wc) & (el["kind"] == kind)].sort_values("element_no")


def _study_label(r) -> str:
    return f"{r.study_id} · {sw.step_label(r.product_family, r.seq, r.wc_id, r.kind)} · {r.status}"


def _pick_study(label: str, studies: pd.DataFrame, key: str) -> str:
    labels = {r.study_id: _study_label(r) for r in studies.sort_values("date", ascending=False).itertuples()}
    if st.session_state.get(key) not in labels:
        st.session_state.pop(key, None)
    return st.selectbox(label, list(labels), format_func=labels.get, key=key)


# ------------------------------------------------------------------ Studies
def _studies(d, d_live, store, dkey: str, scen, fz, active: list[dict]) -> None:
    ss = st.session_state
    if "kz_ts_next" in ss:   # a study just saved: open it
        ss["kz_ts_pick"] = ss.pop("kz_ts_next")
    st.caption("Observed time = mean of the valid cycles; normal = observed x rating / 100; standard = normal x (1 + allowance). "
               "A study needs enough cycles for +/-5% accuracy at 95% confidence.")
    ts = d.time_studies.sort_values("date", ascending=False)
    labels = {r.study_id: _study_label(r) for r in ts.itertuples()}
    c1, c2 = st.columns([2.2, 1])
    pick = c1.selectbox("Study", ["(new study)", *labels], format_func=lambda k: labels.get(k, k), key="kz_ts_pick")
    if pick == "(new study)":
        _new_study(d, store, dkey)
    else:
        _show_study(d, d_live, pick, store, dkey, scen, fz, active)
    st.divider()
    st.markdown("**Standards register**: the standard in force for each routing step. *Provisional* = no approved study "
                "yet, so the routing's own time is used (new items start here).")
    reg = sw.standards_register(d_live)
    only = c2.toggle("Studied steps only", value=True, key="kz_reg_only")
    if only and len(reg):
        studied = set(zip(d.time_studies["product_family"], d.time_studies["seq"], d.time_studies["wc_id"], strict=False))
        reg = reg[[(r.product_family, r.seq, r.wc_id) in studied for r in reg.itertuples()]]
    table(reg.drop(columns=["product_family", "seq", "kind"], errors="ignore"))
    hist = d.standards.sort_values(["wc_id", "product_family", "seq", "version"])
    with st.expander(f"All standard versions ({len(hist)})"):
        table(hist)


def _new_study(d, store, dkey: str) -> None:
    rt = d.routings[~d.routings["product_family"].str.contains(" @ ")]
    steps = {f"{r.product_family}|{r.seq}|{r.wc_id}|run": sw.step_label(r.product_family, r.seq, r.wc_id)
             for r in rt.itertuples()}
    for wc in sorted(rt["wc_id"].unique()):
        steps[f"|0|{wc}|setup"] = sw.step_label("", 0, wc, "setup")
    ss = st.session_state
    for k in ("kz_new_step", "kz_new_type"):   # asked for by the Line trial view
        if f"{k}_next" in ss:
            ss[k] = ss.pop(f"{k}_next")
    key = st.selectbox("Routing step to study", list(steps), format_func=steps.get, key="kz_new_step")
    fam, seq, wc, kind = key.split("|")
    seq = int(seq)
    el = _step_elements(d, fam, seq, wc, kind)
    c = st.columns(6)
    observer = c[0].text_input("Observer", key="kz_new_obs")
    ops = d.operators[d.operators["active"]]
    operator = c[1].selectbox("Operator", list(ops["operator_id"]),
                              format_func=lambda o: f"{o} {ops.set_index('operator_id').loc[o, 'name']}", key="kz_new_op")
    method = c[2].selectbox("Timing", ["snapback", "continuous"], key="kz_new_method",
                            help="Continuous: enter the running stopwatch readings; the cycles are the differences.")
    units = c[3].number_input("Units per cycle", min_value=1.0, value=1.0, step=1.0, key="kz_new_units", disabled=kind == "setup")
    rating = c[4].number_input("Rating %", min_value=50.0, max_value=150.0, value=100.0, step=5.0, key="kz_new_rating")
    allowance = c[5].number_input("Allowance %", min_value=0.0, max_value=40.0, value=default_allowance_pct(), step=1.0,
                                  key="kz_new_allow", help="Defaults: 5% personal, 4% fatigue, 3% delay.")
    c = st.columns([1, 1, 2])
    study_type = c[0].selectbox("Study type", [sw.REGULAR, sw.LINE_TRIAL], key="kz_new_type", format_func=str.capitalize,
                                help="Line trial: the first timing of a new product, compared with its estimate.")
    source = c[1].selectbox("Cycles below are", ["typed", "pasted"], key="kz_new_source", format_func=str.capitalize,
                            help="Kept with each cycle. Cycles from the live stopwatch are marked stopwatch.")
    base = (el[["element_id", "description", "type", "value_add"]] if len(el)
            else pd.DataFrame([dict(element_id="", description="", type="manual", value_add="VA")]))
    base = base.assign(rating=pd.Series(dtype=float), cycles="", abnormal="")
    st.caption("Paste the seconds of each cycle (spaces, commas or new lines), or leave them blank and time them with the stopwatch. "
               "Abnormal cycles: `cycle: reason; cycle: reason`. Add rows for new elements.")
    grid = st.data_editor(base, num_rows="dynamic", hide_index=True, key=f"kz_new_grid_{key}", **WD, column_config={
        "type": st.column_config.SelectboxColumn("Type", options=["manual", "machine", "walk", "wait"]),
        "value_add": st.column_config.SelectboxColumn("Value", options=["VA", "NVA-required", "waste"]),
        "rating": st.column_config.NumberColumn("Rating %", min_value=50, max_value=150, help="Blank = the rating above."),
        "cycles": st.column_config.TextColumn("Cycles (s)", width="large"),
        "abnormal": st.column_config.TextColumn("Abnormal cycles"),
    })
    notes = st.text_input("Notes (method studied)", key="kz_new_notes")
    b = st.columns(2)
    typed = b[0].button("Save study", type="primary", disabled=not observer.strip(), key="kz_new_save", **W)
    timed = b[1].button("Save and time with the stopwatch", icon=":material/timer:", disabled=not observer.strip(),
                        key="kz_new_watch", **W)
    if typed or timed:
        header = dict(product_family=fam, seq=seq, wc_id=wc, kind=kind, item_id="", operator_id=operator, observer=observer.strip(),
                      date=pd.Timestamp(d.settings.as_of_date), method=method, units_observed=1.0 if kind == "setup" else units,
                      rating_pct=rating, allowance_pct=allowance, notes=notes, study_type=study_type, source=source)
        try:
            ts, ob, we, sid = sw.new_study_tables(d, header, grid, need_cycles=not timed)
        except ValueError as exc:
            st.error(str(exc))
            return
        save(store, dkey, time_studies=ts, observations=ob, work_elements=we)
        if timed:
            _go("Stopwatch", kz_sw_pick=sid)
        else:
            ss["kz_ts_next"] = sid
        st.toast(f"Study {sid} saved")
        st.rerun()


def _show_study(d, d_live, sid: str, store, dkey: str, scen, fz, active: list[dict]) -> None:
    res = sw.study_result(d, sid)
    s = res["study"]
    if res["elements"].empty:
        st.info(f"{sid} has no cycles yet.")
        if st.button("Time it with the stopwatch", icon=":material/timer:", key=f"kz_go_sw_{sid}"):
            _go("Stopwatch", kz_sw_pick=sid)
            st.rerun()
        return
    cmp_ = sw.compare_with_current(d, sid)
    unit = "per setup" if s["kind"] == "setup" else "per unit"
    m = st.columns(5)
    m[0].metric("Standard " + unit, fmt_sec(res["standard_sec"]))
    m[1].metric("Normal " + unit, fmt_sec(res["normal_sec"]))
    m[2].metric("In force now", fmt_sec(cmp_["current_sec"]), help=f"From the {cmp_['current_source']}.")
    m[3].metric("Change", f"{cmp_['change_pct']:+.1f}%", delta_color="inverse",
                delta=f"{(res['standard_sec'] - cmp_['current_sec']):+.2f} s" if s["kind"] != "setup"
                else f"{(res['standard_sec'] - cmp_['current_sec']) / 60:+.1f} min")
    rated = res["elements"]["rating_pct"]
    span = f"{rated.min():.0f}%" if rated.min() == rated.max() else f"{rated.min():.0f}-{rated.max():.0f}%"
    m[4].metric("Rating / allowance", f"{span} / {s['allowance_pct']:.0f}%")
    st.caption(f"{sw.step_label(s['product_family'], s['seq'], s['wc_id'], s['kind'])} · operator {s['operator_id']} · "
               f"observer {s['observer']} · {pd.Timestamp(s['date']):%d %b %Y} · {s['units_observed']:g} unit(s) per cycle · {s['study_type']}"
               + (f" · {s['notes']}" if s["notes"] else ""))
    for w in res["warnings"]:
        st.warning(w, icon=":material/timer:")
    table(res["elements"])
    if len(res["abnormal"]):
        st.markdown("**Cycles left out**")
        table(res["abnormal"])
    if s["status"] in ("Approved", "Rejected", "Submitted"):
        st.info(f"This study is {s['status'].lower()}." + (" Its draft waits for approval in the Planning workbench."
                                                           if s["status"] == "Submitted" else ""))
        return
    _submit(d, sid, store, dkey, scen, fz, active)


def _submit(d, sid: str, store, dkey: str, scen, fz, active: list[dict]) -> None:
    """What the plan would gain, then the button that proposes the study's standard to someone else."""
    s = sw.study_row(d, sid)
    waiting = sw.waiting_standard(d, s["product_family"], s["seq"], s["wc_id"], s["kind"])
    if waiting is not None:
        st.info(f"{waiting['standard_id']} for this step already waits for approval in the Planning workbench (draft "
                f"#{waiting['draft_id']}).")
        return
    left = sw.untimed_elements(d, sid)
    if left:
        st.warning("Time every element before sending the standard for approval. Not timed yet: " + ", ".join(left) + ".")
        return
    try:
        row, act = sw.standard_action(d, sid)
    except ValueError as exc:
        st.error(f"The chosen crew option does not fit this study: {exc}")
        return
    if s["kind"] == "run" and sw.line_for_step(d, s["product_family"], s["seq"]):
        st.caption(f"In the plan: {act['params']['run_hours_per_unit'] * 3600:.2f} s per unit with a crew of {row['crew_size']} "
                   f"({row['note']}).")
    with st.expander("What the plan would gain: hours used on the work centre, plan in force vs new standard"):
        if st.button("Work it out", key=f"kz_gain_{sid}"):
            base = evaluate(d, scen, [Action.from_dict(a) for a in active], frozen_ops=fz)
            new = evaluate(d, scen, [*(Action.from_dict(a) for a in active), Action.from_dict(act)], frozen_ops=fz)
            st.session_state[f"kz_gain_res_{sid}"] = sw.freed_capacity(base.schedule.daily_wc_load, new.schedule.daily_wc_load,
                                                                       s["wc_id"], d.settings.as_of_date)
        if f"kz_gain_res_{sid}" in st.session_state:
            table(st.session_state[f"kz_gain_res_{sid}"])
    who = st.text_input("Submitted by", key=f"kz_sub_who_{sid}")
    if st.button("Submit for approval (propose a workbench draft)", type="primary", disabled=not who.strip(),
                 key=f"kz_sub_{sid}", **W):
        did = send_for_approval(d, sid, who, store, dkey)
        st.toast(f"Draft #{did} proposed: someone else approves it in the Planning workbench")
        st.rerun()


# ------------------------------------------------------------------ Live stopwatch
def save_batch(d, store, dkey: str, batch: list[dict]) -> tuple[list[str], dict[str, str]]:
    """Save the runs the stopwatch sent. Returns the run ids saved (or already saved) and those refused, with the reason."""
    saved, refused = [], {}
    for run in batch:
        rid = str(run["run_id"])
        try:
            obs = sw.add_laps(d, run["study"], run["element"], run["laps"])
        except (KeyError, ValueError) as exc:
            refused[rid] = str(exc).strip("'\"")
            continue
        if obs is not d.observations:
            save(store, dkey, observations=obs)
            d = replace(d, observations=obs)
        saved.append(rid)
    return saved, refused


def _stopwatch_view(d, store, dkey: str) -> None:
    ss = st.session_state
    open_ = d.time_studies[d.time_studies["status"] == "Open"]
    if open_.empty:
        st.info("No open study to time. Create one first: pick the routing step, describe its elements and save it.")
        if st.button("New study", key="kz_sw_new"):
            _go("Studies", kz_ts_pick="(new study)")
            st.rerun()
        return
    sid = _pick_study("Open study", open_, "kz_sw_pick")
    el = sw.study_elements(d, sid)
    if el.empty:
        st.info("This study's routing step has no work elements yet. Add them with a new study under Studies.")
        return
    obs = d.observations[d.observations["study_id"] == sid]
    elements = [dict(id=r.element_id, description=r.description,
                     valid=obs.loc[(obs["element_id"] == r.element_id) & ~obs["abnormal"], "seconds"].tolist(),
                     abnormal=int(obs.loc[obs["element_id"] == r.element_id, "abnormal"].sum())) for r in el.itertuples()]
    st.caption("Timing runs in this browser, so a refresh or a slow connection does not change the times. Laps are saved when you press "
               "Stop. Mark a lap abnormal to keep it on record but out of the average.")
    ack, refused = ss.setdefault("kz_sw_saved", []), ss.setdefault("kz_sw_refused", {})
    sent = _stopwatch(context=f"{dkey}|{sid}", study=sid, elements=elements, reasons=list(ABNORMAL_REASONS), saved=ack[-50:],
                      rejected=refused, key=f"kz_sw_{sid}", default=None)
    new = [r for r in (sent or {}).get("batch", []) if r["run_id"] not in ack and r["run_id"] not in refused]
    if new:
        ok, bad = save_batch(d, store, dkey, new)
        ack.extend(ok)
        refused.update(bad)
        if ok:
            st.toast(f"{sum(len(r['laps']) for r in new if r['run_id'] in ok)} cycle(s) saved on {sid}")
        st.rerun()
    res = sw.study_result(d, sid)
    if len(res["elements"]):
        st.markdown("**This study so far**")
        table(res["elements"][["element_id", "description", "cycles_valid", "cycles_abnormal", "observed_sec", "rating_pct",
                               "standard_sec", "cycles_needed", "cycles_more"]])
    if len(obs):
        with st.expander("Saved cycles: mark one abnormal afterwards, or valid again"):
            _edit_cycles(d, sid, obs, store, dkey)


def _edit_cycles(d, sid: str, obs: pd.DataFrame, store, dkey: str) -> None:
    show = obs[["element_id", "cycle_no", "seconds", "abnormal_reason", "source", "recorded_at"]].reset_index(drop=True)
    reasons = ["", *dict.fromkeys([*ABNORMAL_REASONS, *[r for r in show["abnormal_reason"] if r]])]
    ed = st.data_editor(show, hide_index=True, key=f"kz_sw_ed_{sid}_{len(obs)}", **WD,
                        disabled=["element_id", "cycle_no", "seconds", "source", "recorded_at"], column_config={
                            "element_id": "Element", "cycle_no": "Cycle", "source": "Source", "recorded_at": "Recorded (UTC)",
                            "seconds": st.column_config.NumberColumn("Seconds", format="%.2f"),
                            "abnormal_reason": st.column_config.SelectboxColumn("Abnormal because", options=reasons,
                                                                                help="Blank = valid cycle")})
    reason = ed["abnormal_reason"].fillna("").astype(str)
    changed = ed[reason != show["abnormal_reason"]]
    if st.button("Save changes to the cycles", disabled=changed.empty, key=f"kz_sw_ed_ok_{sid}"):
        for r in changed.itertuples():
            d = replace(d, observations=sw.flag_cycle(d, sid, r.element_id, r.cycle_no, reason[r.Index]))
        save(store, dkey, observations=d.observations)
        st.rerun()


# ------------------------------------------------------------------ Crew comparison
MEASURES = [  # label, value of one evaluated option
    ("Stations", lambda e: " | ".join(f"{r.elements} ({r.people})" for r in e["station_table"].itertuples())),
    ("People", lambda e: f"{e['people']}"),
    ("Line cycle (s)", lambda e: f"{e['line_cycle_sec']:.2f}"),
    ("Units per hour", lambda e: f"{e['units_per_hour']:,.0f}"),
    ("Units per shift", lambda e: f"{e['units_per_shift']:,}"),
    ("Units per labour hour", lambda e: f"{e['units_per_labour_hour']:,.1f}"),
    ("Balance efficiency", lambda e: f"{e['balance_efficiency_pct']:.1f}%"),
]


def _comparison(evals: dict[str, dict], demand: float, cur: str) -> pd.DataFrame:
    rows = [dict(Measure=label, **{n: f(e) for n, e in evals.items()}) for label, f in MEASURES]
    rows.append(dict(Measure="Labour cost per unit", **{n: f"{cur}{e['labour_cost_per_unit']:.3f}" for n, e in evals.items()}))
    rows.append(dict(Measure=f"Meets demand of {demand:,.0f}", **{
        n: "✅ Yes" if e["meets_demand"] else f"❌ No, {demand - e['units_per_shift']:,.0f} short" for n, e in evals.items()}))
    return pd.DataFrame(rows)


def _start_line(d, s: pd.Series, store, dkey: str) -> None:
    st.info("This routing step is not a line yet. Give it the available time and demand per shift to compare crews.")
    c = st.columns(3)
    avail = c[0].number_input("Available minutes per shift", min_value=1.0, value=450.0, step=10.0, key="kz_cc_new_av")
    demand = c[1].number_input("Demand per shift", min_value=1.0, value=100.0, step=10.0, key="kz_cc_new_dm")
    who = c[2].text_input("Your name", key="kz_cc_new_who")
    st.caption("A line's standard sets the plan to the pace of its slowest station once approved, instead of the sum of all elements.")
    if st.button("Make this step a line", disabled=not who.strip(), key="kz_cc_new_ok"):
        save(store, dkey, line_balance=sw.new_line(d, s["product_family"], s["seq"], s["wc_id"], avail, demand, who.strip()))
        st.rerun()


def _labour_rate(d) -> float:
    r = d.cost_rates[d.cost_rates["rate_type"] == "labour"]
    return float(r.sort_values("effective_date")["rate"].iloc[-1]) if len(r) else 25.0


def _default_options(el: pd.DataFrame, takt: float, rate: float) -> list[dict]:
    auto = assign_stations(el, takt)
    grouped = co.stations_from_assignment(dict(zip(auto["element_id"], auto["station"], strict=True)), {})
    return [dict(name="One person per element", labour_rate=rate, stations=[([e], 1) for e in el["element_id"]]),
            dict(name="Suggested balance", labour_rate=rate, stations=grouped)]


def _crew_view(d, store, dkey: str) -> None:
    runs = d.time_studies[(d.time_studies["kind"] == "run") & (d.time_studies["status"] != "Rejected")]
    if runs.empty:
        st.info("Crew comparison uses the standard times of a run study: record one under Studies first.")
        return
    on_line = [bool(sw.line_for_step(d, r.product_family, r.seq)) for r in runs.itertuples()]
    if st.session_state.get("kz_cc_pick") not in set(runs["study_id"]) and any(on_line):   # open on a study of a line
        st.session_state["kz_cc_pick"] = str(runs[on_line].sort_values("date").iloc[-1]["study_id"])
    sid = _pick_study("Study (its standard times are used)", runs, "kz_cc_pick")
    s = sw.study_row(d, sid)
    lid = sw.line_for_step(d, s["product_family"], s["seq"])
    if not lid:
        _start_line(d, s, store, dkey)
        return
    left = sw.untimed_elements(d, sid)
    res = sw.study_result(d, sid)
    if left or res["elements"].empty:
        st.warning("Time every element of the line first. Not timed yet: " + ", ".join(left) + ".")
        return
    info = sw.line_setup(d, lid)
    secs = dict(zip(res["elements"]["element_id"], res["elements"]["standard_sec"], strict=True))
    el = sw.study_elements(d, sid)
    el = el[el["element_id"].isin(secs)].assign(seconds=lambda x: x["element_id"].map(secs))
    ids = list(el["element_id"])
    secs = {e: secs[e] for e in ids}

    saved = [dict(name=o["name"], labour_rate=o["labour_rate"], stations=co.parse_stations(o["elements"], o["people"]))
             for _, o in co.options_for(d.crew_options, lid).iterrows()]
    saved = [o for o in saved if not co.problems(o["stations"], ids)]
    c = st.columns(4)
    avail = c[0].number_input("Available minutes per shift", min_value=1.0, value=info["available_min"], step=10.0, key=f"kz_cc_av_{lid}")
    demand = c[1].number_input("Demand per shift", min_value=1.0, value=info["demand"], step=10.0, key=f"kz_cc_dm_{lid}",
                               help="Change it to see which options still meet demand. The line's own demand is not changed.")
    rate = c[2].number_input("Labour rate per hour", min_value=0.0, value=float(saved[0]["labour_rate"]) if saved else _labour_rate(d),
                             step=1.0, key=f"kz_cc_rate_{lid}")
    takt = takt_seconds(avail, demand)
    start = saved or _default_options(el, takt_seconds(info["available_min"], info["demand"]), rate)
    n = int(c[3].number_input("Options to compare", min_value=1, max_value=co.MAX_OPTIONS, value=len(start), key=f"kz_cc_n_{lid}"))
    start = [*start, *[dict(start[-1], name=f"Option {co.LETTERS[k]}") for k in range(len(start), n)]][:n]
    letters = list(co.LETTERS[:n])
    m = st.columns(3)
    m[0].metric("Takt", f"{takt:.2f} s")
    m[1].metric("Total standard time", f"{sum(secs.values()):.2f} s")
    m[2].metric("Minimum people", co.minimum_people(sum(secs.values()), takt), help="Total standard time / takt, rounded up.")

    names = [col.text_input(f"Option {x}", value=o["name"], key=f"kz_cc_name_{lid}_{x}")
             for col, x, o in zip(st.columns(n), letters, start, strict=True)]
    names = [nm.strip() or f"Option {x}" for nm, x in zip(names, letters, strict=True)]
    names = [nm if names.count(nm) == 1 else f"{x}: {nm}" for nm, x in zip(names, letters, strict=True)]
    where = pd.DataFrame(dict(element_id=ids, description=el["description"].tolist(), seconds=list(secs.values())))
    people = pd.DataFrame(dict(station=range(1, len(ids) + 1)))
    for x, o in zip(letters, start, strict=True):
        at = {e: k + 1 for k, (els, _) in enumerate(o["stations"]) for e in els}
        where[x] = [at[e] for e in ids]
        people[x] = [o["stations"][k][1] if k < len(o["stations"]) else 1 for k in range(len(ids))]
    g1, g2 = st.columns([1.7, 1])
    with g1:
        st.markdown("**Station of each element**")
        w = st.data_editor(where, hide_index=True, disabled=["element_id", "description", "seconds"], key=f"kz_cc_where_{sid}_{n}", **WD,
                           column_config={"element_id": "Element", "description": "Description",
                                          "seconds": st.column_config.NumberColumn("Standard (s)", format="%.2f"),
                                          **{x: st.column_config.SelectboxColumn(x, options=list(people["station"]), required=True)
                                             for x in letters}})
    with g2:
        st.markdown("**People at each station**")
        p = st.data_editor(people, hide_index=True, disabled=["station"], key=f"kz_cc_people_{sid}_{n}", **WD,
                           column_config={"station": "Station", **{x: st.column_config.NumberColumn(x, min_value=1, max_value=20, step=1,
                                                                                                    required=True) for x in letters}})
    options, evals = [], {}
    for x, name in zip(letters, names, strict=True):
        stations = co.stations_from_assignment(dict(zip(w["element_id"], w[x].astype(int), strict=True)),
                                               dict(zip(p["station"], p[x].astype(int), strict=True)))
        options.append(dict(name=name, labour_rate=rate, stations=stations))
        evals[name] = co.evaluate_option(stations, secs, avail * 60.0, demand, rate)
        for v in co.order_warnings(stations, el):
            st.warning(f"{name}: {v}")
    st.dataframe(_comparison(evals, demand, d.settings.currency), hide_index=True, **WD)
    st.caption("People at a station not used by an option are ignored. A unit is one cycle of the study"
               + (f" ({s['units_observed']:g} pieces)." if s["units_observed"] != 1 else "."))
    for warning in res["warnings"]:
        st.warning(warning, icon=":material/timer:")

    current = co.chosen_option(d.crew_options, lid)
    ids_ = [f"{lid}-{x}" for x in letters]
    if st.button("Save these options", key=f"kz_cc_save_{lid}"):
        save(store, dkey, crew_options=co.save_options(d.crew_options, lid, options,
                                                       chosen=str(current["option_id"]) if current is not None else ""))
        st.toast("Crew options saved")
        st.rerun()

    st.markdown("**Choose an option**")
    waiting = sw.waiting_standard(d, s["product_family"], s["seq"], s["wc_id"], "run")
    if waiting is not None:
        st.info(f"{waiting['standard_id']} (crew {waiting['crew_size']}) waits for approval in the Planning workbench, draft "
                f"#{waiting['draft_id']}. The plan changes only once someone else approves it.")
        return
    best = next((k for k, e in enumerate(evals.values()) if e["meets_demand"]), 0)
    if current is not None and current["option_id"] in ids_:
        best = ids_.index(current["option_id"])
    pick = st.radio("Option", names, index=best, horizontal=True, key=f"kz_cc_choice_{lid}", label_visibility="collapsed")
    k, ev = names.index(pick), evals[pick]
    if not ev["meets_demand"]:
        st.warning(f"{pick} makes {ev['units_per_shift']:,} a shift, below the demand of {demand:,.0f}.")
    shared = [r.station for r in ev["station_table"].itertuples() if r.people > 1]
    ok = not shared or st.checkbox(
        f"There is space and tooling for more than one person to do the same work in parallel at station {', '.join(map(str, shared))}.",
        key=f"kz_cc_space_{lid}_{k}")
    who = st.text_input("Submitted by", key=f"kz_cc_who_{lid}")
    if st.button(f"Send {pick} for approval: crew {ev['people']}, line cycle {ev['line_cycle_sec']:.2f} s", type="primary",
                 disabled=not (ok and who.strip()), key=f"kz_cc_send_{lid}", **W):
        chosen = replace(d, crew_options=co.save_options(d.crew_options, lid, options, chosen=ids_[k]))
        did = send_for_approval(chosen, sid, who, store, dkey, crew_options=chosen.crew_options)
        st.toast(f"Draft #{did} proposed: someone else approves it in the Planning workbench")
        st.rerun()


# ------------------------------------------------------------------ Line trial
def _new_estimate(d, store, dkey: str) -> None:
    have = {(r.product_family, int(r.seq), r.wc_id) for r in d.standards.itertuples()
            if r.kind == "run" and r.status in ("Approved", "Provisional", "Proposed")}
    steps = {f"{r.product_family}|{r.seq}|{r.wc_id}": sw.step_label(r.product_family, r.seq, r.wc_id)
             for r in d.routings.itertuples() if " @ " not in r.product_family and (r.product_family, int(r.seq), r.wc_id) not in have}
    if not steps:
        st.caption("Every routing step already has a standard. Add the new product's routing under Settings & Data › Fix data.")
        return
    key = st.selectbox("Routing step of the new product", list(steps), format_func=steps.get, key="kz_lt_step")
    fam, seq, wc = key.split("|")
    el = _step_elements(d, fam, int(seq), wc)
    base = (el[["element_id", "description", "type", "value_add"]] if len(el)
            else pd.DataFrame([dict(element_id="", description="", type="manual", value_add="VA")])).assign(estimate=pd.Series(dtype=float))
    grid = st.data_editor(base, num_rows="dynamic", hide_index=True, key=f"kz_lt_grid_{key}", **WD, column_config={
        "element_id": "Element", "description": "Description",
        "type": st.column_config.SelectboxColumn("Type", options=["manual", "machine", "walk", "wait"]),
        "value_add": st.column_config.SelectboxColumn("Value", options=["VA", "NVA-required", "waste"]),
        "estimate": st.column_config.NumberColumn("Estimated standard (s)", min_value=0.0, help="Per unit, allowance included.")})
    who = st.text_input("Estimated by", key="kz_lt_who")
    if st.button("Save the provisional standard", disabled=not who.strip(), key="kz_lt_save"):
        try:
            we, ids = sw.elements_from_grid(d, fam, int(seq), wc, "run", grid)
            est = {e: float(v) for e, v in zip(ids, pd.to_numeric(grid["estimate"], errors="coerce").fillna(0.0), strict=True) if e}
            row = sw.provisional_standard(d, fam, int(seq), wc, est, who.strip())
        except ValueError as exc:
            st.error(str(exc))
            return
        save(store, dkey, work_elements=we, standards=sw.add_standard(d.standards, row))
        _go("Line trial", kz_lt_pick=key)
        st.rerun()


def _trial_view(d, store, dkey: str, scen, fz, active: list[dict]) -> None:
    st.caption("A new product starts with an estimated standard, shown as Provisional. It does not change the plan. After the trial the "
               "estimate is compared with the timed result; approval replaces it and the schedule then uses the new time.")
    est = d.standards[(d.standards["estimate_sec"] > 0) & (d.standards["study_id"] == "")].drop_duplicates(
        ["product_family", "seq", "wc_id"], keep="last")
    labels = {f"{r.product_family}|{r.seq}|{r.wc_id}": f"{sw.step_label(r.product_family, r.seq, r.wc_id)} · {r.status}" for r in est.itertuples()}
    with st.expander("New product: enter an estimated standard", expanded=not labels):
        _new_estimate(d, store, dkey)
    if not labels:
        return
    if st.session_state.get("kz_lt_pick") not in labels:
        st.session_state.pop("kz_lt_pick", None)
    key = st.selectbox("New product", list(labels), format_func=labels.get, key="kz_lt_pick")
    fam, seq, wc = key.split("|")
    row, by_element = sw.estimate_for_step(d, fam, int(seq), wc)
    ts = d.time_studies
    trials = ts[(ts["product_family"] == fam) & (ts["seq"] == int(seq)) & (ts["wc_id"] == wc) & (ts["study_type"] == sw.LINE_TRIAL)]
    if trials.empty:
        st.metric("Provisional standard", fmt_sec(row["estimate_sec"]))
        table(pd.DataFrame(dict(element_id=list(by_element), estimate_sec=list(by_element.values()))))
        if st.button("Set up the line trial", type="primary", icon=":material/timer:", key="kz_lt_start"):
            _go("Studies", kz_ts_pick="(new study)", kz_new_step_next=f"{key}|run", kz_new_type_next=sw.LINE_TRIAL)
            st.rerun()
        return
    sid = str(trials.sort_values("date").iloc[-1]["study_id"])
    s = sw.study_row(d, sid)
    res = sw.study_result(d, sid)
    cmp_ = sw.trial_comparison(d, sid)
    tot = cmp_[cmp_["element_id"] == "Total"]
    m = st.columns(4)
    m[0].metric("Estimate", fmt_sec(tot["estimate_sec"].iloc[0] if len(tot) else row["estimate_sec"]))
    if len(tot):
        t = tot.iloc[0]
        m[1].metric("Timed standard", fmt_sec(t["standard_sec"]))
        m[2].metric("Difference", f"{t['diff_sec']:+.2f} s")
        m[3].metric("Difference %", f"{t['diff_pct']:+.1f}%")
    st.caption(f"Line trial {sid} · {pd.Timestamp(s['date']):%d %b %Y} · observer {s['observer']} · study {s['status'].lower()}. "
               "A positive difference is slower than estimated.")
    table(cmp_)
    for warning in res["warnings"]:
        st.warning(warning, icon=":material/timer:")
    if s["status"] == "Open":
        if st.button("Time more cycles with the stopwatch", icon=":material/timer:", key=f"kz_lt_sw_{sid}"):
            _go("Stopwatch", kz_sw_pick=sid)
            st.rerun()
        _submit(d, sid, store, dkey, scen, fz, active)
    elif s["status"] == "Submitted":
        st.info("The timed standard waits for approval in the Planning workbench. The plan still runs at the routing's own time.")
    elif s["status"] == "Approved":
        st.success("Approved: the provisional standard is retired and the schedule uses the timed one.")
    else:
        st.info("The timed standard was rejected. Run a new line trial under Studies.")
