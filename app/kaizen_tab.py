"""Improve pages (Kaizen & standard work): Run Kaizen (A3), Time study, Line balance, Labour standards and Standard work.

The study, standard and line tables start from the loaded data and are then kept in SQLite per company, like actions.
Submitting a study proposes a Planning workbench draft with the new standard; when someone else approves it there, the
routing changes in every schedule run and the standard is marked Approved here.
"""

from __future__ import annotations

from dataclasses import replace

import kaizen_page
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import time_study_page
import ui_common as ui
from kaizen_common import WD as _WD
from kaizen_common import WP as _WP
from kaizen_common import W as _W
from kaizen_common import save as _save
from kaizen_common import table as _table

from shopfloor import crew_options as co
from shopfloor import kaizen as kz
from shopfloor import standard_work as sw
from shopfloor.line_balance import precedence_violations, takt_seconds
from shopfloor.models import normalize

TABLES = ("work_elements", "time_studies", "observations", "standards", "line_balance", "crew_options", "kaizen_events", "a3", "doc_revisions")
VA_COLOR = {"VA": ui.GREEN, "NVA-required": ui.AMBER, "waste": ui.RED}


def home_summary(*, data, store, dkey: str) -> dict:
    """Headline numbers for the Home card: active events, their estimated savings and sustain checks due."""
    ev = store.load_table(dkey, "kaizen_events", fallback=data.kaizen_events)
    if ev.empty:
        return dict(events=0, active=0, savings=0.0, due=pd.DataFrame(), portfolio=pd.DataFrame())
    d = replace(data, kaizen_events=ev)
    pf = kz.portfolio(d)
    act = pf[pf["status"].isin(["Running", "Sustain"])] if len(pf) else pf
    return dict(events=len(pf), active=len(act), savings=float(act["annual_savings"].sum()) if len(act) else 0.0,
                due=kz.sustain_due(ev, data.settings.as_of_date), portfolio=act)


SECTIONS = ("kaizen", "time_study", "line_balance", "labour", "standard_work")


def render(*, data, scen, store, dkey: str, frozen_ops, lock_fz: bool, active: list[dict], section: str = "kaizen") -> None:
    """One Improve page: ``section`` is one of SECTIONS (each is its own page in the navigation)."""
    t = {n: store.load_table(dkey, n, fallback=getattr(data, n)) for n in TABLES}
    drafts = store.list_drafts(dkey)
    info = {int(r.draft_id): (str(r.status), str(r.decided_by or ""), r.decided_at) for r in drafts.itertuples()} if len(drafts) else {}
    stds, studies, changed = sw.sync_standards(t["standards"], t["time_studies"], info, data.settings.as_of_date)
    if changed:
        t["standards"], t["time_studies"] = stds, studies
        _save(store, dkey, standards=stds, time_studies=studies)
    d = replace(data, **t)
    d_live = sw.with_actions(d, active)   # routings with the standards and crews in force
    fz = frozen_ops if lock_fz else None

    events, notes = kz.apply_sustain(d.kaizen_events, data.settings.as_of_date)
    if notes:
        _save(store, dkey, kaizen_events=events)
        d = replace(d, kaizen_events=events)
        for n in notes:
            st.toast(n)

    if section == "kaizen":
        kaizen_page.render(d, d_live, store, dkey)
    elif section == "time_study":
        time_study_page.render(d, d_live, store, dkey, scen, fz, active)
    elif section == "line_balance":
        _line_balance(d, d_live, store, dkey)
    elif section == "labour":
        _labour(d, d_live, store, dkey)
    elif section == "standard_work":
        kaizen_page.standard_work(d, store, dkey)
    else:
        raise ValueError(f"unknown Improve section {section!r}")


# ------------------------------------------------------------------ Line balance
def _line_balance(d, d_live, store, dkey: str) -> None:
    st.subheader("Line balance")
    st.caption("Takt = available time / demand. Elements go to stations in precedence order, largest first, never over takt. "
               "Efficiency = work content / (stations x takt).")
    ln = sw.lines(d)
    if ln.empty:
        st.info("No line defined (table line_balance).")
        return
    lid = st.selectbox("Line", list(ln["line_id"]), key="kz_lb_line",
                       format_func=lambda x: f"{x} · {sw.step_label(*ln.set_index('line_id').loc[x, ['product_family', 'seq', 'wc_id']])}")
    info = sw.line_setup(d, lid)
    if info["elements"]["seconds"].sum() <= 0:
        st.info("This line has no timed elements yet: run a time study of its routing step first.")
        return
    c = st.columns(4)
    avail = c[0].number_input("Available minutes per shift", min_value=1.0, value=info["available_min"], step=10.0, key=f"kz_lb_av_{lid}")
    demand = c[1].number_input("Demand per shift", min_value=1.0, value=info["demand"], step=10.0, key=f"kz_lb_dm_{lid}",
                               help="Raise it to see what a demand change does to takt and the stations.")
    n_st = info["stations"]
    use_auto = c[2].toggle("Show the suggested balance", key=f"kz_lb_auto_{lid}")
    c[3].metric("Takt", f"{takt_seconds(avail, demand):.1f} s")
    el = info["elements"]
    if use_auto:
        ev = sw.evaluate_line(el, avail, demand, use="auto")
    else:
        stations = list(range(1, n_st + 2))
        ed = st.data_editor(el[["element_id", "description", "value_add", "predecessors", "seconds", "station"]], hide_index=True,
                            disabled=["element_id", "description", "value_add", "predecessors", "seconds"], key=f"kz_lb_ed_{lid}",
                            column_config={"station": st.column_config.SelectboxColumn("Station", options=stations),
                                           "seconds": st.column_config.NumberColumn("Standard (s)", format="%.2f")}, **_WD)
        moved = {r.element_id: int(r.station) for r in ed.itertuples()}
        ev = sw.evaluate_line(el, avail, demand, overrides=moved)
    m = ev["metrics"]
    k = st.columns(5)
    k[0].metric("Stations", m["stations"], help=f"Theoretical minimum {m['theoretical_min']}")
    k[1].metric("Work content", f"{m['work_content_sec']:.0f} s")
    k[2].metric("Efficiency", f"{m['efficiency_pct']:.1f}%")
    k[3].metric("Balance delay", f"{m['balance_delay_pct']:.1f}%")
    k[4].metric("Stations over takt", m["over_takt"])
    if m["over_takt"]:
        st.error("A station is loaded beyond takt: it cannot keep up with demand. Move elements or show the suggested balance.")
    viol = precedence_violations(ev["elements"])
    for v in viol:
        st.warning("Precedence: " + v)
    if ev["elements"]["overridden"].any():
        st.caption("Moved by hand: " + ", ".join(ev["elements"].loc[ev["elements"]["overridden"], "element_id"]))
    st.plotly_chart(_loading_chart(ev, el), **_WP)
    opt = co.chosen_option(d.crew_options, lid)
    if opt is not None:
        st.info(f"The crew of this line comes from the crew option **{opt['name']}** ({opt['people'].replace('|', '+')} people), chosen on "
                "Time study › Crew comparison. This page plans one person per station: approving a balance here replaces that choice.")
    _table(ev["stations"])
    who = st.text_input("Approved by", key=f"kz_lb_who_{lid}")
    if st.button("Approve this balance", type="primary", disabled=not who.strip() or bool(viol), key=f"kz_lb_ok_{lid}", **_W):
        lb = sw.save_balance(d.line_balance, lid, dict(info, available_min=avail), ev["elements"], demand, who.strip())
        _save(store, dkey, line_balance=lb, crew_options=co.clear_choice(d.crew_options, lid))
        crew_now = sw.crew_of(d_live, info["product_family"], info["seq"], info["wc_id"])
        if m["stations"] != crew_now:
            act = dict(kind="crew", params=dict(product_family=info["product_family"], seq=info["seq"], crew_size=m["stations"]))
            did = store.save_draft(dkey, f"Line {lid}: crew {m['stations']}", [act])
            store.propose_draft(did, who.strip())
            st.toast(f"Balance saved; draft #{did} changes the crew to {m['stations']} once approved in the Planning workbench")
        else:
            st.toast(f"Balance saved (crew stays at {crew_now})")
        st.rerun()


def _loading_chart(ev: dict, el: pd.DataFrame) -> go.Figure:
    e = ev["elements"].merge(el[["element_id", "value_add"]], on="element_id", how="left", suffixes=("", "_el"))
    va = e["value_add"].fillna(e.get("value_add_el", "VA"))
    fig = go.Figure()
    for i, r in enumerate(e.sort_values(["station"]).itertuples()):
        v = va.loc[r.Index] if r.Index in va.index else "VA"
        fig.add_trace(go.Bar(x=[f"Station {int(r.station)}"], y=[r.seconds], name=v, marker_color=VA_COLOR.get(v, ui.NEUTRAL),
                             marker_line=dict(color="white", width=1), text=r.element_id, textposition="inside",
                             hovertemplate=f"{r.element_id}: {r.description}<br>%{{y:.1f}} s<extra>{v}</extra>",
                             legendgroup=v, showlegend=v not in {t.name for t in fig.data[:i]}))
    fig.add_hline(y=ev["takt_sec"], line=dict(color=ui.RED, width=2), annotation_text=f"Takt {ev['takt_sec']:.1f} s",
                  annotation_position="top left")
    fig.update_layout(barmode="stack", yaxis_title="Seconds per cycle", title="Operator loading chart")
    return ui.style_fig(fig, height=360)


# ------------------------------------------------------------------ Labour standards
def _labour(d, d_live, store, dkey: str) -> None:
    st.subheader("Labour standards and productivity")
    st.caption("Earned hours = good units x standard labour hours per unit. Efficiency = earned / hours on standard work. "
               "Utilization = hours on standard work / hours paid.")
    perf = sw.labour_performance(d_live)
    if perf.empty:
        st.info("No clocked hours (table labour_log).")
        return
    weeks = sorted(perf["week"].unique())
    k = st.columns(4)
    tot = sw.labour_summary(perf.assign(all="Plant"), ["all"]).iloc[0]
    k[0].metric("Labour efficiency", f"{tot['efficiency_pct']:.1f}%", help=f"Target {d.settings.target_productivity_pct:.0f}%")
    k[1].metric("Labour utilization", f"{tot['utilization_pct']:.1f}%")
    k[2].metric("Earned hours", f"{tot['earned_hours']:,.0f}")
    k[3].metric("Weeks of data", len(weeks))
    by = sw.labour_summary(perf, ["wc_id", "shift"])
    target = float(d.settings.target_productivity_pct)
    c1, c2 = st.columns([1, 1.2])
    with c1:
        st.markdown("**By work centre and shift**")
        _table(by)
        low = by[by["efficiency_pct"] < target - 5].sort_values("efficiency_pct")
        if len(low):
            st.warning("Below target: " + ", ".join(f"{r.wc_id} {r.shift} {r.efficiency_pct:.0f}%" for r in low.itertuples()))
    with c2:
        tr = sw.labour_summary(perf, ["week", "wc_id"])
        fig = go.Figure()
        for wc, g in tr.groupby("wc_id"):
            fig.add_trace(go.Scatter(x=g["week"], y=g["efficiency_pct"], mode="lines+markers", name=wc))
        fig.add_hline(y=target, line=dict(color=ui.INK2, dash="dash"), annotation_text=f"Target {target:.0f}%")
        fig.update_layout(title="Weekly labour efficiency by work centre", yaxis_title="%")
        st.plotly_chart(ui.style_fig(fig, height=330), **_WP)

    st.markdown("**Drill down**: who worked the shift, and are they trained?")
    worst = low.iloc[0] if len(low) else by.sort_values("efficiency_pct").iloc[0]
    c = st.columns(3)
    wcs = sorted(by["wc_id"].unique())
    wc = c[0].selectbox("Work centre", wcs, index=wcs.index(worst["wc_id"]), key="kz_lab_wc")
    shs = sorted(by.loc[by["wc_id"] == wc, "shift"].unique())
    sh = c[1].selectbox("Shift", shs, index=shs.index(worst["shift"]) if worst["shift"] in shs else 0, key="kz_lab_sh")
    drill = sw.operator_drilldown(d_live, perf, wc, sh)
    _table(drill)
    untrained = drill[~drill["trained"]] if len(drill) else drill
    if len(untrained):
        st.caption(f"{len(untrained)} operator(s) on this shift are not yet independent on {wc} (skill below 3).")
        owner = c[2].text_input("Training owner", value="Shift supervisor", key="kz_lab_owner")
        if st.button("Assign training (adds actions)", key="kz_lab_train", **_W):
            new = sw.training_actions(d, drill, wc, sh, owner=owner)
            if new.empty:
                st.info("Training is already assigned for these operators.")
            else:
                acts = normalize("actions", pd.concat([d.actions, new], ignore_index=True))
                store.save_table(dkey, "actions", acts)
                st.toast(f"{len(new)} training action(s) added to Alerts & actions")
                st.rerun()
    with st.expander(f"Skills matrix for {wc} (0 untrained · 1 trainee · 2 assisted · 3 independent · 4 trainer)"):
        sk = d.skills[d.skills["wc_id"] == wc].merge(d.operators[["operator_id", "name", "shift"]], on="operator_id")
        acts = d.actions[(d.actions["area"] == "Training") & (d.actions["order_id"] == wc) & (d.actions["status"] != "Done")]
        sk["training_assigned"] = sk["operator_id"].map(lambda o: any(o in a for a in acts["action"]))
        _table(sk.sort_values(["shift", "skill_level"]))
    rt = sw.retraining_needed(d)
    if len(rt):
        st.markdown("**Retrain on a new method**: operators qualified on a work centre whose standard changed in the last 30 days")
        _table(rt)

