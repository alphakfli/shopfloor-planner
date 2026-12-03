"""Home: the plant leader's one-minute view.

The plan headline numbers first, coloured by status. Then seven cards in sidebar order, one per objective group: the
headline KPI, a small chart of its trend, a green / amber / red status and up to three open alerts, each linking to the
page that fixes it with the right filter already set; the eighth slot lists the critical alerts of every group. A
dismissible panel explains how the app is organized.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from datetime import timedelta

import kaizen_tab
import money_tab
import navigation as nav
import order_promise_tab
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import ui_common as ui

from shopfloor.engine import fmt_money
from shopfloor.models import COMPLETED_STATUS
from shopfloor.plant_kpis import crew_coverage

STATUS_COLOR = {"Green": ui.GREEN, "Amber": ui.AMBER, "Red": ui.RED, "Not set up": ui.NEUTRAL}
BLOCKED = ("Material delay", "Design hold")


@dataclass
class Alert:
    text: str
    page: str
    state: dict = field(default_factory=dict)
    severity: str = "Warning"   # Critical / Warning / Info


@dataclass
class Card:
    group: str
    kpi: str
    kpi_label: str
    trend: str
    status: str
    alerts: list[Alert]
    chart: go.Figure | None = None
    chart_title: str = ""


_PL_KW = {"width": "stretch"} if "width" in inspect.signature(st.plotly_chart).parameters else {"use_container_width": True}
_CHART_KW = {"config": {"displayModeBar": False, "staticPlot": True}}


def _spark(fig: go.Figure, height: int = 118, **kw) -> go.Figure:
    """A small chart for a card: no legend, little margin, light axes."""
    ui.style_fig(fig, height, showlegend=False, **kw)
    fig.update_layout(margin=dict(l=4, r=6, t=6, b=4), font=dict(size=10), bargap=0.25)
    fig.update_xaxes(showgrid=False, tickfont=dict(size=9))
    fig.update_yaxes(tickfont=dict(size=9), nticks=4)
    return fig


def _line_chart(x, y, color: str, target: float | None = None, y2=None, suffix: str = "%") -> go.Figure:
    fig = go.Figure(go.Scatter(x=x, y=y, mode="lines+markers", line=dict(color=color, width=2.2), marker=dict(size=4),
                               hovertemplate="%{x}: %{y:.1f}" + suffix + "<extra></extra>"))
    if y2 is not None:
        fig.add_scatter(x=x, y=y2, mode="lines", line=dict(color=ui.INK2, width=1.4, dash="dot"))
    if target is not None:
        fig.add_hline(y=target, line=dict(color=ui.INK2, width=1, dash="dot"))
    return _spark(fig)


def _bar_chart(x, y, colors, horizontal: bool = False) -> go.Figure:
    b = (go.Bar(y=x, x=y, orientation="h", marker_color=colors, text=y, textposition="auto") if horizontal else
         go.Bar(x=x, y=y, marker_color=colors, text=[f"{v:,.0f}" for v in y], textposition="auto"))
    fig = _spark(go.Figure(b))
    if horizontal:
        fig.update_layout(height=34 + 24 * len(x))
        fig.update_yaxes(autorange="reversed", tickmode="array", tickvals=list(x), tickfont=dict(size=10))
        fig.update_xaxes(visible=False)
    return fig


def _rag(value: float, green_if, amber_if) -> str:
    return "Green" if green_if(value) else ("Amber" if amber_if(value) else "Red")


def _engine_alerts(res, areas: tuple[str, ...], page: str, n: int = 3) -> list[Alert]:
    """Critical and warning alerts from the planner for these areas, worst first."""
    al = res.alerts
    if al is None or al.empty:
        return []
    a = al[al["area"].isin(areas) & al["severity"].isin(["Critical", "Warning"])].copy()
    a["rank"] = a["severity"].map({"Critical": 0, "Warning": 1})
    a = a.sort_values(["rank", "financial_impact"], ascending=[True, False]).head(n)
    return [Alert(r.message, page, severity=r.severity) for r in a.itertuples()]


# --------------------------------------------------------------------------- one builder per group
def _orders(data, res, store, dkey) -> Card:
    o = order_promise_tab.home_summary(data=data, res=res, store=store, dkey=dkey)
    if not o:
        return Card("orders", "–", "no customer orders in this data", "", "Not set up", [])
    otd = o["otd_promise"]
    status = "Green" if otd is None else _rag(otd, lambda v: v >= o["target"], lambda v: v >= o["target"] - 5)
    if o["at_risk"] and status == "Green":
        status = "Amber"
    trend = ""
    if o["last_week"] is not None and o["prev_week"] is not None:
        d = o["last_week"] - o["prev_week"]
        trend = f"{'▲' if d >= 0 else '▼'} {d:+.1f} pts last ship week vs the week before ({o['last_week']:.0f}%)"
    alerts = []
    if o["at_risk_confirmed"]:
        alerts.append(Alert(f"{o['at_risk_confirmed']} confirmed line(s) at risk", "order_book", {"op_ob_r": True}, "Critical"))
    elif o["at_risk"]:
        alerts.append(Alert(f"{o['at_risk']} open line(s) at risk", "order_book", {"op_ob_r": True}))
    if o["to_confirm"]:
        alerts.append(Alert(f"{o['to_confirm']} confirmation(s) to send", "confirmations"))
    if o["awaiting"]:
        alerts.append(Alert(f"{o['awaiting']} promise(s) awaiting approval in the workbench", "workbench"))
    wk = o.get("weekly")
    chart = None
    if wk is not None and len(wk) > 1:
        wk = wk.tail(10)
        chart = _line_chart(pd.to_datetime(wk["week"]).dt.strftime("%d %b"), wk["otd_promise"], nav.GROUP["orders"].color,
                            target=o["target"])
    return Card("orders", "–" if otd is None else f"{otd:.1f}%",
                f"on time to promise, last 4 weeks · {o['at_risk']} line(s) at risk", trend, status, alerts[:3],
                chart, f"On time to promise by ship week (target {o['target']:.0f}%)")


def _plan(data, res, S) -> Card:
    s = data.settings
    peak, wc = float(S["peak_util_pct"]), str(S["peak_bottleneck"])
    status = _rag(peak, lambda v: v <= s.max_util_pct, lambda v: v <= 100)
    if S["orders_beyond_horizon"]:
        status = "Red"
    wk = res.schedule.weekly_wc_load
    trend, alerts = "", []
    if wk is not None and not wk.empty:
        weeks = sorted(pd.to_datetime(wk["week_start"]).unique())
        if len(weeks) > 1:
            this_w, next_w = weeks[0], weeks[1]
            pw = wk[(pd.to_datetime(wk["week_start"]) == next_w)].sort_values("utilization_vs_eff_pct", ascending=False)
            tw = wk[(pd.to_datetime(wk["week_start"]) == this_w)].set_index("wc_id")["utilization_vs_eff_pct"]
            top = pw.iloc[0]
            d = float(top["utilization_vs_eff_pct"]) - float(tw.get(top["wc_id"], 0.0))
            trend = f"{'▲' if d >= 0 else '▼'} next week {top['wc_id']} {top['utilization_vs_eff_pct']:.0f}% ({d:+.0f} pts vs this week)"
            for r in pw[pw["utilization_vs_eff_pct"] > s.max_util_pct].head(2).itertuples():
                alerts.append(Alert(f"{r.wc_id} loaded at {r.utilization_vs_eff_pct:.0f}% next week", "levers",
                                    {}, "Critical" if r.utilization_vs_eff_pct > 100 else "Warning"))
    if S["orders_beyond_horizon"]:
        alerts.insert(0, Alert(f"{S['orders_beyond_horizon']} order(s) beyond the planning horizon", "capacity", severity="Critical"))
    if S["orders_late"]:
        alerts.append(Alert(f"{S['orders_late']} order(s) late in the plan ({S['total_late_days']} days)", "workbench"))
    chart = None
    if wk is not None and not wk.empty:
        pk = (wk.assign(week_start=pd.to_datetime(wk["week_start"])).groupby("week_start")["utilization_vs_eff_pct"].max()
              .sort_index().head(8))
        colors = [ui.RED if v > 100 else (ui.AMBER if v > s.max_util_pct else nav.GROUP["plan"].color) for v in pk.values]
        chart = _bar_chart(pk.index.strftime("%d %b"), pk.values.round(0), colors)
        chart.add_hline(y=100, line=dict(color=ui.RED, width=1, dash="dot"))
    return Card("plan", f"{peak:.0f}%", f"peak load vs capacity, next 4 weeks ({wc})", trend, status, alerts[:3],
                chart, "Busiest work centre load by week (%)")


def _execute(res) -> Card:
    rd = res.mrp.order_readiness
    rd = rd[rd["status"] != COMPLETED_STATUS]
    ready = int(rd["ctb_status"].isin(["Ready now", "Ready by release"]).sum())
    blocked = int(rd["ctb_status"].isin(BLOCKED).sum())
    to_release = ready + blocked
    status = "Green" if blocked == 0 else ("Amber" if blocked <= 0.2 * max(1, to_release) else "Red")
    alerts = []
    if blocked:
        by = rd[rd["ctb_status"].isin(BLOCKED)]["ctb_status"].value_counts()
        alerts.append(Alert(f"{blocked} job(s) blocked: " + ", ".join(f"{v} {k.lower()}" for k, v in by.items()), "release",
                            {"rel_gate": list(BLOCKED)}, "Critical" if status == "Red" else "Warning"))
    alerts += _engine_alerts(res, ("Materials", "Release Gate"), "release", 3 - len(alerts))
    now = int((rd["ctb_status"] == "Ready now").sum())
    cnt = rd["ctb_status"].value_counts()
    order = [k for k in ("Ready now", "Ready by release", "Material delay", "Design hold", "In build", "In progress") if cnt.get(k, 0)]
    chart = _bar_chart(order, [int(cnt[k]) for k in order], [ui.STATUS_COLOR.get(k, ui.NEUTRAL) for k in order],
                       horizontal=True) if order else None
    return Card("execute", f"{ready} ready · {blocked} blocked", "jobs to release (gate status)",
                f"{now} clear to start now", status, alerts[:3], chart, "Open jobs by release status")


def _daily(res) -> Card:
    ops = res.shop_ops
    b = ops.sqdcc_board
    red, amber = int((b["status"] == "Red").sum()), int((b["status"] == "Amber").sum())
    status = "Red" if red else ("Amber" if amber else "Green")
    trend = ""
    h = ops.daily_history.dropna(subset=["attainment_pct"]) if not ops.daily_history.empty else ops.daily_history
    if len(h) > 1:
        last = h.iloc[-1]
        prev = h[h["date"] <= last["date"] - timedelta(days=7)]
        prev = prev.iloc[-1] if len(prev) else h.iloc[0]
        d = float(last["attainment_pct"]) - float(prev["attainment_pct"])
        trend = f"{'▲' if d >= 0 else '▼'} attainment {last['attainment_pct']:.0f}% ({d:+.1f} pts vs {prev['date']:%d %b})"
    alerts = [Alert(f"{r.pillar}: {r.highlight}", "sqdcc" if r.status == "Red" else "countermeasures",
                    severity="Critical" if r.status == "Red" else "Warning")
              for r in b[b["status"] != "Green"].sort_values("status", key=lambda x: x.map({"Red": 0, "Amber": 1})).itertuples()]
    chart = None
    if len(h) > 1:
        hh = h.tail(14)
        chart = _line_chart(pd.to_datetime(hh["date"]).dt.strftime("%d %b"), hh["attainment_pct"], nav.GROUP["daily"].color,
                            target=100)
    return Card("daily", f"{red} red · {amber} amber", "SQDCC items open today", trend, status, alerts[:3],
                chart, "Schedule attainment by day (%)")


def _improve(data, store, dkey, cur) -> Card:
    k = kaizen_tab.home_summary(data=data, store=store, dkey=dkey)
    if not k["events"]:
        return Card("improve", "0", "Kaizen events", "", "Not set up", [])
    due = k["due"]
    status = "Amber" if len(due) else "Green"
    alerts = [Alert(f"{r.event_id} {r.title}: {r.check} sustain check due", "kaizen", {"kz_ev_pick": r.event_id})
              for r in due.head(3).itertuples()]
    pf, chart = k.get("portfolio"), None
    if pf is not None and len(pf):
        pf = pf.sort_values("annual_savings", ascending=False).head(5)
        chart = _bar_chart(pf["event_id"], (pf["annual_savings"] / 1000).round(1),
                           [nav.GROUP["improve"].color if x == "Sustain" else nav.tint(nav.GROUP["improve"].color, .45)
                            for x in pf["status"]])
    return Card("improve", f"{k['active']} active", f"Kaizen events running or in sustain, of {k['events']}",
                f"{fmt_money(k['savings'], cur)} a year estimated savings", status, alerts, chart,
                "Estimated savings by event (thousand a year; dark = in sustain)")


def _people(data, res) -> Card:
    cc = crew_coverage(data)
    gaps = cc[cc["gap"] > 0] if len(cc) else cc
    sc = res.shop_ops.shift_coverage
    short = sc[sc["shortfall"] > 0] if len(sc) else sc
    n = len(gaps) + len(short)
    status = "Green" if n == 0 else ("Amber" if n <= 2 else "Red")
    alerts = [Alert(f"No setup-qualified operator on {r.shift.lower()} shift {r.wc_id}", "skills", {"g_shift": [r.shift]}, "Critical")
              for r in gaps.head(2).itertuples()]
    if len(short):
        by_shift = short.groupby("shift")["shortfall"].sum()
        for sh, v in by_shift.items():
            alerts.append(Alert(f"{int(v)} operator(s) short of the minimum crew on {sh.lower()} shift", "coverage", {"g_shift": [sh]}))
    per_shift = ", ".join(f"{sh} {int(v)}" for sh, v in (short.groupby("shift")["shortfall"].sum().items() if len(short) else []))
    chart = None
    if len(sc):
        by = sc.groupby("shift")[["home_assigned", "min_required"]].sum()
        by = by.reindex([x for x in ("Day", "Afternoon", "Night") if x in by.index] + [x for x in by.index if x not in
                                                                                       ("Day", "Afternoon", "Night")])
        chart = go.Figure()
        chart.add_bar(x=by.index, y=by["home_assigned"], marker_color=nav.GROUP["people"].color, name="Assigned",
                      text=by["home_assigned"], textposition="auto")
        chart.add_scatter(x=by.index, y=by["min_required"], mode="markers", name="Minimum crew",
                          marker=dict(symbol="line-ew", size=26, line=dict(width=3, color=ui.INK)))
        chart = _spark(chart)
    return Card("people", str(n), "coverage gaps (no qualified setter, or below minimum crew)",
                f"short by shift: {per_shift}" if per_shift else "every shift at minimum crew", status, alerts[:3],
                chart, "Operators assigned by shift (bar) vs minimum crew (line)")


def _money(data, store, dkey) -> Card:
    k = money_tab.home_summary(data=data, store=store, dkey=dkey)
    if not k:
        return Card("money", "–", "gross margin vs budget", "no budget or month-end figures in this data", "Not set up", [])
    gap = k["gap"]
    status = "Green" if gap >= 0 else ("Amber" if gap >= -1.0 else "Red")
    trend = ""
    if k["prev_gap"] is not None:
        d = gap - k["prev_gap"]
        trend = f"{'▲' if d >= 0 else '▼'} {d:+.1f} pts vs the month before"
    alerts = []
    for name, amt, wc in k["worst"]:
        where = f" on {wc}" if wc else ""
        alerts.append(Alert(f"{name} variance {fmt_money(amt, k['cur'])}{where} in {k['month']:%b}", "variance",
                            {"pnl_var": name}, "Critical" if status == "Red" else "Warning"))
    for m, load in k["capacity"][:1]:
        alerts.append(Alert(f"Budget needs {load:.0f}% of regular crew hours in {m:%b %Y}", "budget", severity="Warning"))
    tr, chart = k.get("trend"), None
    if tr is not None and len(tr) > 1:
        chart = _line_chart(pd.to_datetime(tr["month"]).dt.strftime("%b %y"), tr["margin_pct"], nav.GROUP["money"].color,
                            y2=tr["budget_margin_pct"])
    return Card("money", f"{k['margin_pct']:.1f}% ({gap:+.1f} pts)",
                f"gross margin vs budget {k['budget_pct']:.1f}%, {k['month']:%B %Y}", trend, status, alerts[:3],
                chart, "Gross margin % by month (dotted = budget)")


# --------------------------------------------------------------------------- drawing
def _alert_button(a: Alert, key: str) -> None:
    icon = ui.SEVERITY_ICON.get(a.severity, "🔵")
    with st.container(key=f"sfalert_{a.severity}_{key}"):
        if st.button(f"{icon} {a.text}", key=key, help=f"Open {nav.PAGE[a.page].title}", type="tertiary"):
            nav.go(a.page, **a.state)


def _draw(card: Card, pages: dict) -> None:
    g = nav.GROUP[card.group]
    color = STATUS_COLOR[card.status]
    with st.container(border=True):
        st.markdown(
            f"<div class='sf-card' style='border-top-color:{g.color}'>"
            f"<span class='sf-badge' style='background:{color}'>{card.status}</span>"
            f"<div class='t' style='color:{g.color}'>{g.title}</div><div class='q'>{g.question}</div>"
            f"<div class='k' style='color:{color if card.status in ('Red', 'Amber') else ui.INK}'>{card.kpi}</div>"
            f"<div class='kl'>{card.kpi_label}</div>"
            f"<div class='tr'>{card.trend or '&nbsp;'}</div></div>",
            unsafe_allow_html=True,
        )
        if card.chart is not None:
            st.caption(card.chart_title)
            st.plotly_chart(card.chart, key=f"home_chart_{card.group}", **_PL_KW, **_CHART_KW)
        for i, a in enumerate(card.alerts):
            _alert_button(a, f"home_{card.group}_{i}")
        if not card.alerts and card.status != "Not set up":
            st.caption("✓ Nothing open")
        first = nav.pages_in(card.group)[0]
        st.page_link(pages[first.key], label=f"Open {g.title.split('· ')[-1]}", icon=":material/arrow_forward:")


def _top_alerts(cards: list[Card]) -> None:
    """The eighth slot: every critical alert, then warnings, across the groups."""
    with st.container(border=True):
        st.markdown(f"<div class='sf-card' style='border-top-color:{ui.RED}'><div class='t' style='color:{ui.RED}'>"
                    "Top alerts today</div><div class='q'>The most urgent item of each group, worst first.</div></div>",
                    unsafe_allow_html=True)
        rank = {"Critical": 0, "Warning": 1, "Info": 2}
        top = sorted(((rank.get(c.alerts[0].severity, 2), i, c) for i, c in enumerate(cards) if c.alerts),
                     key=lambda t: (t[0], t[1]))
        if not top:
            st.caption("✓ Nothing open in any group")
        for _, _, c in top[:7]:
            st.markdown(f"<span class='sf-chip' style='background:{nav.GROUP[c.group].color};font-size:.68rem'>"
                        f"{nav.GROUP[c.group].title}</span>", unsafe_allow_html=True)
            _alert_button(c.alerts[0], f"home_top_{c.group}")


def render(*, data, res, store, dkey: str, S: dict, pages: dict, active: list[dict], glance=None) -> None:
    ss = st.session_state
    if not ss.get("home_guide_hidden"):
        with st.container(border=True):
            c1, c2 = st.columns([12, 1.4])
            c1.markdown("**How this app is organized.** The sidebar follows a plant leader's week: promise the order, plan "
                        "it, run it, improve it, develop people, check the P&L. Each group answers one question:")
            if c2.button("Got it", key="home_guide_hide"):
                ss["home_guide_hidden"] = True
                st.rerun()
            cols = st.columns(4)
            for i, g in enumerate(nav.GROUPS):
                cols[i % 4].markdown(f"**{g.title}**  \n<span style='font-size:.85rem;color:{ui.INK2}'>{g.question}</span>",
                                     unsafe_allow_html=True)
            st.caption("Plant, shift and date range sit in the bar at the top and apply across the pages. "
                       "Every page ends with links to the pages you usually open next.")

    if glance is not None:
        st.markdown("<div class='sf-h'>Plan at a glance</div>", unsafe_allow_html=True)
        glance()
    st.markdown("<div class='sf-h'>The seven areas</div>", unsafe_allow_html=True)
    cur = data.settings.currency
    cards = [_orders(data, res, store, dkey), _plan(data, res, S), _execute(res), _daily(res),
             _improve(data, store, dkey, cur), _people(data, res), _money(data, store, dkey)]
    for row in (cards[:4], cards[4:]):
        cols = st.columns(4)
        for col, card in zip(cols, row, strict=False):
            with col:
                _draw(card, pages)
        if len(row) == 3:
            with cols[3]:
                _top_alerts(cards)
    if not ss.get("home_guide_hidden"):
        return
    with st.expander("Show the guide again"):
        if st.button("Show the guide", key="home_guide_show"):
            ss["home_guide_hidden"] = False
            st.rerun()
