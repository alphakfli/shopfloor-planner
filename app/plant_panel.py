"""Plant KPIs panel (shown in Shop floor (SQDCC) when the data has a job log, e.g. the sheet plant sample)."""

from __future__ import annotations

import inspect
from datetime import timedelta

import pandas as pd
import plotly.express as px
import streamlit as st
import ui_common as ui

from shopfloor.plant_kpis import PLANT_TARGETS, crew_coverage, plant_kpis

_WD = {"width": "stretch"} if "width" in inspect.signature(st.dataframe).parameters else {"use_container_width": True}
_WP = {"width": "stretch"} if "width" in inspect.signature(st.plotly_chart).parameters else {"use_container_width": True}

TREND = {"otif": ("OTIF (%)", PLANT_TARGETS["otif"]), "lead_days": ("Lead time (working days)", PLANT_TARGETS["lead_time"]),
         "setup_min": ("Average setup (min)", None), "uptime_pct": ("Uptime (%)", PLANT_TARGETS["uptime"]),
         "waste_pct": ("Waste (%)", PLANT_TARGETS["waste"]), "productivity": ("Good pieces per labour hour", None),
         "overtime_pct": ("Overtime (%)", PLANT_TARGETS["overtime"])}


def _table(df: pd.DataFrame, **kw) -> None:
    d = df.copy()
    for c in d.columns:
        if pd.api.types.is_datetime64_any_dtype(d[c]):
            d[c] = d[c].dt.strftime("%Y-%m-%d")
    st.dataframe(d, hide_index=True, **_WD, **kw)


def render_plant_kpis(data) -> None:
    s = data.settings
    st.markdown("#### Plant KPIs (converting)")
    span = st.radio("Period", ["Last 4 weeks", "Last 12 weeks"], horizontal=True, key="pk_span")
    weeks = 4 if span == "Last 4 weeks" else 12
    k = plant_kpis(data, start=s.as_of_date - timedelta(weeks=weeks), end=s.as_of_date)

    def card(col, label, val, unit, target, lower_better=False, help_=None):
        if val is None:
            col.metric(label, "–")
            return
        delta = None
        if target is not None:
            gap = val - target
            delta = f"{gap:+.1f} vs target {'≤' if lower_better else ''}{target:g}{unit}"
        col.metric(label, f"{val:,.1f}{unit}" if unit != "" else f"{val:,.0f}", delta,
                   delta_color="inverse" if lower_better else "normal", help=help_)

    c = st.columns(7)
    card(c[0], "OTIF", k.otif, "%", PLANT_TARGETS["otif"], help_=f"On time {k.on_time}% · in full {k.in_full}% · {k.orders_shipped} orders")
    card(c[1], "Lead time", k.lead_time_days, " wd", PLANT_TARGETS["lead_time"], True, "Ship date − order date, working days")
    avg_setup = float(k.setup_by_wc[k.setup_by_wc["wc_id"] != "BND-1"]["avg_setup_min"].mean()) if len(k.setup_by_wc) else None
    card(c[2], "Average setup", avg_setup, " min", None, help_="Setup minutes ÷ setups (all machines but bundling)")
    card(c[3], "Uptime", k.uptime, "%", PLANT_TARGETS["uptime"], help_="(Scheduled − downtime) ÷ scheduled minutes")
    card(c[4], "Waste", k.waste_pct, "%", PLANT_TARGETS["waste"], True, "Waste ÷ (good + waste) pieces")
    card(c[5], "Labour productivity", k.productivity, "", None, help_="Good pieces per direct labour hour (trend up)")
    card(c[6], "Overtime", k.overtime_pct, "%", PLANT_TARGETS["overtime"], True, "Overtime ÷ regular hours")

    left, right = st.columns([1.3, 1])
    with left:
        pick = st.selectbox("Weekly trend", list(TREND), format_func=lambda x: TREND[x][0], key="pk_trend")
        if len(k.weekly):
            fig = px.line(k.weekly, x="week", y=pick, markers=True, color_discrete_sequence=[ui.NAVY],
                          labels={"week": "Week", pick: TREND[pick][0]})
            if TREND[pick][1] is not None:
                fig.add_hline(y=TREND[pick][1], line_dash="dot", line_color=ui.GREEN, annotation_text="Target")
            st.plotly_chart(ui.style_fig(fig, height=300), **_WP)
    with right:
        st.markdown("**Setup time by machine** (target FFG 25 min, RDC 35 min)")
        sb = k.setup_by_wc.merge(k.uptime_by_wc[["wc_id", "uptime_pct"]], on="wc_id", how="left")
        _table(sb.rename(columns={"wc_id": "WC", "setups": "Setups", "avg_setup_min": "Avg setup (min)", "target_min": "Target (min)",
                                  "uptime_pct": "Uptime %"}))

    st.markdown("**Downtime by week and cause**")
    dw = k.downtime_weekly if weeks == 12 else plant_kpis(data, start=s.as_of_date - timedelta(weeks=12), end=s.as_of_date).downtime_weekly
    if len(dw):
        wcs = ["All"] + sorted(dw["wc_id"].unique())
        wsel = st.selectbox("Work centre", wcs, index=wcs.index("FFG-2") if "FFG-2" in wcs else 0, key="pk_dt_wc")
        v = dw if wsel == "All" else dw[dw["wc_id"] == wsel]
        v = v.groupby(["week", "downtime_reason"], as_index=False)["downtime_min"].sum()
        fig = px.bar(v, x="week", y="downtime_min", color="downtime_reason", labels={"week": "Week", "downtime_min": "Minutes",
                                                                                  "downtime_reason": "Cause"})
        st.plotly_chart(ui.style_fig(fig, height=300, barmode="stack"), **_WP)
        top = v.groupby("downtime_reason")["downtime_min"].sum().sort_values(ascending=False)
        st.caption(f"Top cause over 12 weeks on {wsel}: {top.index[0]} ({top.iloc[0]:,.0f} min, "
                   f"{top.iloc[0] / top.sum() * 100:.0f}% of downtime). Record the countermeasure in the tracker below.")


def render_crew_coverage(data) -> None:
    cc = crew_coverage(data)
    if cc.empty:
        return
    st.subheader("Setup-qualified operators per shift")
    gaps = cc[cc["gap"] > 0]
    if len(gaps):
        st.warning("No setup-qualified operator (skill 3 or 4) on: " +
                   ", ".join(f"{r.wc_id} {r.shift.lower()} shift" for r in gaps.itertuples()) + ". Plan cross-training or move a qualified operator.")
    else:
        st.success("Every running machine has a setup-qualified operator on every shift.")
    _table(cc.rename(columns={"shift": "Shift", "wc_id": "WC", "work_center": "Work centre", "machines": "Machines",
                              "setup_qualified": "Setup-qualified", "gap": "Gap"}))
