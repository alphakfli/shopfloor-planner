"""Kaizen (event list, portfolio and A3) and Standard work (documents and revisions) pages of the Kaizen tab."""

from __future__ import annotations

import inspect
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import ui_common as ui

from shopfloor import kaizen as kz
from shopfloor import standard_docs as sd
from shopfloor import standard_work as sw
from shopfloor.engine import fmt_money
from shopfloor.reports.standard_work import PDF_BUILDERS

_W = {"width": "stretch"} if "width" in inspect.signature(st.button).parameters else {"use_container_width": True}
_WD = {"width": "stretch"} if "width" in inspect.signature(st.dataframe).parameters else {"use_container_width": True}
_WP = {"width": "stretch"} if "width" in inspect.signature(st.plotly_chart).parameters else {"use_container_width": True}

HEADERS = {
    "event_id": "Event", "title": "Title", "event_type": "Type", "area": "Area", "status": "Status", "leader": "Owner",
    "kpi": "KPI", "kpi_unit": "Unit", "baseline": "Baseline", "target": "Target", "achieved": "Achieved",
    "target_date": "Target date", "annual_savings": "Savings a year", "countermeasures_open": "Open actions",
    "cm_id": "ID", "countermeasure": "Countermeasure", "owner": "Owner", "due_date": "Due", "expected_effect": "Expected effect",
    "root_cause": "Cause", "check": "Check", "due": "Due", "value": "KPI", "state": "State", "slipped": "Slipped back",
    "method": "Method", "element_id": "Element", "description": "Description", "smed": "Internal / external",
    "minutes": "Minutes", "cause": "Cause", "cum_pct": "Cumulative %", "ctb_status": "Material status", "orders": "Orders",
    "doc_id": "Document", "doc_type": "Type", "revision": "Rev", "revision_date": "Effective", "approved_by": "Approved by",
    "change_note": "Change", "standard_id": "Standard", "study_id": "Study", "step_no": "#", "type": "Type",
    "value_add": "Value", "standard_sec": "Std time (s)", "key_point": "Key point", "tools": "Tools", "std_wip": "Std WIP",
    "start_sec": "Start (s)", "end_sec": "End (s)",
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


def _d(v) -> date | None:
    return None if v is None or pd.isna(v) else pd.Timestamp(v).date()


# ------------------------------------------------------------------ Kaizen
def render(d, d_live, store, dkey: str) -> None:
    cur = d.settings.currency
    st.subheader("Kaizen events")
    pf = kz.portfolio(d)
    k = st.columns(4)
    k[0].metric("Events", len(pf))
    k[1].metric("Running or in sustain", int(pf["status"].isin(["Running", "Sustain"]).sum()) if len(pf) else 0)
    k[2].metric("Estimated savings a year", fmt_money(float(pf["annual_savings"].sum()) if len(pf) else 0.0, cur),
                help="KPI improvement x times a year x rate (hours saved x labour rate, or waste reduced x material cost).")
    due = kz.sustain_due(d.kaizen_events, d.settings.as_of_date)
    k[3].metric("Sustain checks due", len(due))
    _table(pf)
    if len(due):
        st.warning("Sustain checks due: " + ", ".join(f"{r.event_id} {r.check}" for r in due.itertuples()))

    if "kz_ev_next" in st.session_state:   # an event just created: open it
        st.session_state["kz_ev_pick"] = st.session_state.pop("kz_ev_next")
    ids = list(d.kaizen_events["event_id"])
    labels = {r.event_id: f"{r.event_id} · {r.title} · {r.status}" for r in d.kaizen_events.itertuples()}
    c1, c2 = st.columns([3, 1])
    pick = c1.selectbox("Open an event", ["(new event)", *ids], index=1 if ids else 0, format_func=lambda x: labels.get(x, x),
                        key="kz_ev_pick")
    if pick == "(new event)":
        _new_event(d, store, dkey)
        return
    ev = d.kaizen_events.set_index("event_id").loc[pick]
    ev = pd.concat([pd.Series({"event_id": pick}), ev])
    a3 = d.a3.set_index("event_id").loc[pick] if pick in set(d.a3["event_id"]) else pd.Series(dtype=object)
    _a3(d, d_live, ev, a3, store, dkey)


def _new_event(d, store, dkey: str) -> None:
    with st.form("kz_new_event"):
        c = st.columns(3)
        title = c[0].text_input("Title")
        etype = c[1].selectbox("Event type", kz.EVENT_TYPES)
        area = c[2].selectbox("Work centre", list(d.work_centers["wc_id"]))
        c = st.columns(3)
        leader = c[0].text_input("Leader")
        sponsor = c[1].text_input("Sponsor")
        team = c[2].text_input("Team")
        c = st.columns(4)
        start = c[0].date_input("Start", value=d.settings.as_of_date)
        end = c[1].date_input("End", value=d.settings.as_of_date)
        kpi = c[2].selectbox("Linked KPI", list(kz.KPI_LABELS), format_func=kz.KPI_LABELS.get)
        kfilter = c[3].text_input("KPI filter (downtime reason or defect type)")
        ok = st.form_submit_button("Create event", type="primary")
    if ok:
        if not title.strip() or not leader.strip():
            st.error("A title and a leader are needed.")
            return
        eid = kz.new_event_id(d.kaizen_events)
        tmp = pd.Series(dict(kpi=kpi, area=area, kpi_filter=kfilter, start_date=pd.Timestamp(start)))
        base = kz.current_state_kpi(d, tmp)
        row = dict(event_id=eid, title=title.strip(), event_type=etype, area=area, sponsor=sponsor, leader=leader.strip(), team=team,
                   start_date=pd.Timestamp(start), end_date=pd.Timestamp(end), status="Planned", kpi=kpi, kpi_filter=kfilter,
                   kpi_unit=kz.KPI_LABELS[kpi], baseline=round(float(base["value"].mean()), 2) if len(base) else 0.0)
        _save(store, dkey, kaizen_events=kz.upsert(d.kaizen_events, "kaizen_events", "event_id", row),
              a3=kz.upsert(d.a3, "a3", "event_id", dict(event_id=eid)))
        st.session_state["kz_ev_next"] = eid
        st.toast(f"Event {eid} created")
        st.rerun()


def _save(store, dkey: str, **tables) -> None:
    for name, df in tables.items():
        store.save_table(dkey, name, df)


def _a3(d, d_live, ev: pd.Series, a3: pd.Series, store, dkey: str) -> None:
    g = lambda k: str(a3.get(k, "") or "")   # noqa: E731
    eid = ev["event_id"]
    st.markdown(f"### A3 · {ev['title']}")
    st.caption(f"{ev['event_type']} on {ev['area']} · sponsor {ev['sponsor']} · leader {ev['leader']} · team {ev['team']} · "
               f"{pd.Timestamp(ev['start_date']):%d %b} to {pd.Timestamp(ev['end_date']):%d %b %Y} · status **{ev['status']}**")
    left, right = st.columns(2)
    with left:
        st.markdown("**1. Background**")
        background = st.text_area("Background", g("background"), key=f"kz_bg_{eid}", label_visibility="collapsed")
        st.markdown(f"Linked KPI: **{kz.KPI_LABELS.get(ev['kpi'], ev['kpi'])}**"
                    + (f" ({ev['kpi_filter']})" if ev["kpi_filter"] else "") + f" on {ev['area']}")

        st.markdown("**2. Current state** (from shop-floor data)")
        cs = kz.current_state_kpi(d, ev)
        if len(cs):
            fig = go.Figure(go.Bar(x=cs["week"], y=cs["value"], marker_color=ui.NAVY, name="Weekly"))
            fig.add_hline(y=float(cs["value"].mean()), line=dict(color=ui.INK2, dash="dash"),
                          annotation_text=f"Average {cs['value'].mean():.1f}")
            fig.update_layout(title=f"Last {len(cs)} weeks before the event", yaxis_title=kz.KPI_LABELS.get(ev["kpi"], ""))
            st.plotly_chart(ui.style_fig(fig, height=260), **_WP)
            if len(cs) < 8:
                st.caption(f"The data holds {len(cs)} week(s) before the event.")
        else:
            st.caption("No history for this KPI in the data.")
        kind = "defects" if ev["kpi"] in ("defects", "waste_pct") else "downtime"
        pa = kz.pareto(d, ev["area"], kind)
        if len(pa):
            fig = go.Figure(go.Bar(x=pa["cause"], y=pa["value"], marker_color=ui.BLUE, name=kind.title()))
            fig.add_trace(go.Scatter(x=pa["cause"], y=pa["cum_pct"], yaxis="y2", mode="lines+markers", line=dict(color=ui.RED),
                                     name="Cumulative %"))
            fig.update_layout(title=f"{'Defect' if kind == 'defects' else 'Downtime'} Pareto, {ev['area']}, last 8 weeks",
                              yaxis2=dict(overlaying="y", side="right", range=[0, 105], showgrid=False))
            st.plotly_chart(ui.style_fig(fig, height=260), **_WP)
        ln = sw.lines(d)
        line = ev["line_id"] or (str(ln.loc[ln["wc_id"] == ev["area"], "line_id"].iloc[0]) if (ln["wc_id"] == ev["area"]).any() else "")
        if line:
            info = sw.line_setup(d, line)
            evl = sw.evaluate_line(info["elements"], info["available_min"], info["demand"])
            st.caption(f"Line {line}: {evl['metrics']['stations']} stations, takt {evl['takt_sec']:.0f} s, "
                       f"bottleneck {evl['metrics']['bottleneck_sec']:.0f} s, efficiency {evl['metrics']['efficiency_pct']:.0f}% "
                       "(operator loading chart on the Line balance page)")
        ms = kz.material_state(d, ev["area"])
        st.caption("FlowLine material status of open orders on this work centre: "
                   + (", ".join(f"{r.ctb_status} {r.orders}" for r in ms.itertuples()) if len(ms) else "no material status loaded"))
        current = st.text_area("Current state notes", g("current_state"), key=f"kz_cs_{eid}")

        st.markdown("**3. Target**")
        c = st.columns(3)
        baseline = c[0].number_input(f"Baseline ({ev['kpi_unit']})", value=float(ev["baseline"]), key=f"kz_base_{eid}")
        target = c[1].number_input("Target", value=float(ev["target"]), key=f"kz_tgt_{eid}")
        tdate = c[2].date_input("By", value=_d(ev["target_date"]) or d.settings.as_of_date, key=f"kz_td_{eid}")
        target_stmt = st.text_input("Target statement", g("target_statement"), key=f"kz_ts_{eid}")

        st.markdown("**4. Root cause**")
        whys = [st.text_input(f"Why {i}", g(f"why_{i}"), key=f"kz_why{i}_{eid}") for i in range(1, 6)]
        st.caption("Fishbone (6M): causes separated by ;")
        fc = st.columns(2)
        fish = {cat: fc[i % 2].text_input(cat.title(), g(f"fish_{cat}"), key=f"kz_f{cat}_{eid}") for i, cat in enumerate(kz.FISHBONE)}
        causes = sorted({c.strip() for v in fish.values() for c in v.split(";") if c.strip()})
        verified = st.multiselect("Causes verified with data", causes,
                                  default=[c for c in g("verified_causes").split("; ") if c in causes], key=f"kz_ver_{eid}")
    with right:
        st.markdown("**5. Countermeasures** (each one is an action in the countermeasure log and on the SQDCC board)")
        cms = kz.event_countermeasures(d, eid)[["cm_id", "countermeasure", "root_cause", "owner", "due_date", "status", "expected_effect"]]
        if cms.empty:
            cms = pd.DataFrame([dict(cm_id="", countermeasure="", root_cause="", owner=ev["leader"], due_date=None, status="Open",
                                     expected_effect="")])
        cfg = {"status": st.column_config.SelectboxColumn("Status", options=["Open", "In progress", "Done"]),
               "due_date": st.column_config.DateColumn("Due")}
        if causes:
            cfg["root_cause"] = st.column_config.SelectboxColumn("Cause", options=sorted({"", *causes, *cms["root_cause"]}))
        cm_ed = st.data_editor(cms.reset_index(drop=True), num_rows="dynamic", hide_index=True, key=f"kz_cm_{eid}", **_WD,
                               disabled=["cm_id"], column_config=cfg)
        plan = st.text_area("Plan", g("plan"), key=f"kz_plan_{eid}")

        st.markdown("**6. Results**")
        ba = kz.before_after(d, ev)
        ser = ba["series"]
        if len(ser):
            fig = go.Figure(go.Scatter(x=ser["week"], y=ser["value"], mode="lines+markers", line=dict(color=ui.NAVY), name="KPI"))
            fig.add_vrect(x0=pd.Timestamp(ev["start_date"]), x1=pd.Timestamp(ev["end_date"]) + pd.Timedelta(days=1),
                          fillcolor=ui.AMBER, opacity=0.18, line_width=0, annotation_text="Event", annotation_position="top left")
            if ba["before_avg"] is not None:
                fig.add_hline(y=ba["before_avg"], line=dict(color=ui.RED, dash="dot"), annotation_text=f"Before {ba['before_avg']:g}")
            if ba["after_avg"] is not None:
                fig.add_hline(y=ba["after_avg"], line=dict(color=ui.GREEN, dash="dot"), annotation_text=f"After {ba['after_avg']:g}",
                              annotation_position="bottom right")
            fig.update_layout(title="KPI before and after the event", yaxis_title=kz.KPI_LABELS.get(ev["kpi"], ""))
            st.plotly_chart(ui.style_fig(fig, height=260), **_WP)
            if ba["after_avg"] is None:
                st.caption("No weeks after the event in the data yet.")
        if ev["study_before"] or ev["study_after"]:
            split = kz.smed_split(d, ev["study_before"], ev["study_after"])
            if len(split):
                tot = split.groupby(["method", "smed"])["minutes"].sum().unstack(fill_value=0.0)
                st.markdown("Time studies, old and new method (standard minutes):")
                st.dataframe(tot.round(1), **_WD)
                with st.expander("SMED split element by element"):
                    _table(split)
            if ev["study_after"] in set(d.time_studies["study_id"]):
                s_after = d.time_studies.set_index("study_id").loc[ev["study_after"], "status"]
                res = sw.study_result(d, ev["study_after"])
                st.info(f"Proposed standard from {ev['study_after']}: {res['standard_sec'] / 60:.1f} min ({s_after}). "
                        "Submit or follow it on the Time study page; approval in the Planning workbench frees the capacity.")
        achieved = st.number_input("Achieved", value=float(ev["achieved"]), key=f"kz_ach_{eid}", help="0 = not yet measured")
        results = st.text_area("Results notes", g("results"), key=f"kz_res_{eid}")

        st.markdown("**7. Sustain** (checks at 30, 60 and 90 days; a check that slips back reopens the event)")
        ss_ = kz.sustain_status(ev, d.settings.as_of_date)
        _table(ss_["checks"])
        sc = st.columns(3)
        sus = {n: sc[i].number_input(f"{n}-day KPI", value=float(ev[f"sustain_{n}"]), key=f"kz_s{n}_{eid}")
               for i, n in enumerate(kz.SUSTAIN_DAYS)}
        follow = st.text_area("Follow-up", g("follow_up"), key=f"kz_fu_{eid}")
        c = st.columns(2)
        status = c[0].selectbox("Status", kz.STATUSES, index=kz.STATUSES.index(ev["status"]) if ev["status"] in kz.STATUSES else 0,
                                key=f"kz_st_{eid}")
        st.metric("Estimated savings a year", fmt_money(kz.savings(pd.Series({**ev.to_dict(), "baseline": baseline, "achieved": achieved})),
                                                       d.settings.currency))

    if st.button("Save the A3", type="primary", key=f"kz_save_{eid}", **_W):
        row = {**ev.to_dict(), "baseline": baseline, "target": target, "target_date": pd.Timestamp(tdate), "achieved": achieved,
               "status": status, **{f"sustain_{n}": v for n, v in sus.items()}}
        a3row = dict(event_id=eid, background=background, current_state=current, target_statement=target_stmt,
                     **{f"why_{i + 1}": w for i, w in enumerate(whys)}, **{f"fish_{k}": v for k, v in fish.items()},
                     verified_causes="; ".join(verified), plan=plan, results=results, follow_up=follow)
        events = kz.upsert(d.kaizen_events, "kaizen_events", "event_id", row)
        events, notes = kz.apply_sustain(events, d.settings.as_of_date)
        log = kz.add_countermeasures(d.countermeasures, pd.Series(row), cm_ed, d.settings.as_of_date)
        _save(store, dkey, kaizen_events=events, a3=kz.upsert(d.a3, "a3", "event_id", a3row), countermeasures=log)
        st.toast("A3 saved; countermeasures are in the countermeasure log" + (". " + " ".join(notes) if notes else ""))
        st.rerun()


# ------------------------------------------------------------------ Standard work
def standard_work(d, store, dkey: str) -> None:
    st.subheader("Standard work documents")
    st.caption("Generated from the elements and the approved time study of each routing step. Every approved change adds a "
               "revision with its date and approver, so the document current on any date can be shown again.")
    steps = sd.doc_steps(d)
    if steps.empty:
        st.info("No routing step has elements and a time study yet.")
        return
    opts = [tuple(r) for r in steps.itertuples(index=False)]
    c = st.columns([2.2, 1.2, 1])
    key = c[0].selectbox("Routing step", opts, format_func=lambda k: sw.step_label(k[0], k[1], k[2], k[3]), key="kz_sw_step")
    dtype = c[1].selectbox("Document", sd.DOC_TYPES, key="kz_sw_type")
    on = c[2].date_input("Current on", value=d.settings.as_of_date, key="kz_sw_on")
    con = sd.content(d, *key, doc_type=dtype, on=on)
    m = st.columns(4)
    m[0].metric("Revision", con["revision"] or "none")
    m[1].metric("Work content", f"{con['total_sec'] / 60:.1f} min" if con["total_sec"] >= 120 else f"{con['total_sec']:.1f} s")
    m[2].metric("Takt", f"{con['takt_sec']:.1f} s" if con["takt_sec"] else "–")
    m[3].metric("Time study", con["study_id"] or "–")
    if not con["revision"]:
        st.warning("No approved revision of this document on that date: it would print as a draft.")
    cols = {"Standard work sheet": ["step_no", "description", "type", "value_add", "standard_sec", "key_point", "std_wip"],
            "Work instruction": ["step_no", "description", "tools", "key_point"],
            "Combination sheet": ["step_no", "description", "type", "standard_sec", "start_sec", "end_sec"]}[dtype]
    _table(con["elements"][cols])
    if dtype == "Combination sheet" and len(con["elements"]):
        e = con["elements"]
        colors = {"manual": ui.BLUE, "machine": ui.NEUTRAL, "walk": ui.AMBER, "wait": ui.RED}
        fig = go.Figure()
        for t_, gdf in e.groupby("type"):
            fig.add_trace(go.Bar(y=[f"{r.step_no}. {r.description[:40]}" for r in gdf.itertuples()], x=gdf["standard_sec"],
                                 base=gdf["start_sec"], orientation="h", marker_color=colors.get(t_, ui.NEUTRAL), name=t_))
        if con["takt_sec"]:
            fig.add_vline(x=con["takt_sec"], line=dict(color=ui.RED, width=2), annotation_text=f"Takt {con['takt_sec']:.0f} s")
        fig.update_yaxes(categoryorder="array", categoryarray=[f"{r.step_no}. {r.description[:40]}" for r in e.itertuples()],
                         autorange="reversed")
        fig.update_layout(title="Combination sheet", xaxis_title="Seconds")
        st.plotly_chart(ui.style_fig(fig, height=80 + 26 * len(e)), **_WP)
    st.download_button(f"Download {dtype} (PDF, rev {con['revision'] or 'draft'})", PDF_BUILDERS[dtype](con),
                       file_name=f"{con['doc_id']}_rev{con['revision']}.pdf", mime="application/pdf", key="kz_sw_pdf", **_W)
    st.markdown("**Revision history**")
    _table(sd.revisions(d, *key))
    with st.expander("Approve a new revision"):
        c = st.columns(3)
        types = c[0].multiselect("Documents", sd.DOC_TYPES, default=sd.DOC_TYPES, key="kz_sw_rev_types")
        who = c[1].text_input("Approved by", key="kz_sw_rev_who")
        note = c[2].text_input("What changed", key="kz_sw_rev_note")
        live = sw.live_standard(d, key[0], key[1], key[2], key[3])
        if st.button("Approve revision", disabled=not (who.strip() and note.strip() and types), key="kz_sw_rev_ok", **_W):
            dr = sd.new_revision(d.doc_revisions, *key, types, who, note, d.settings.as_of_date,
                                 str(live["standard_id"]) if live is not None else "", con["study_id"])
            _save(store, dkey, doc_revisions=dr)
            st.toast("New revision saved")
            st.rerun()
