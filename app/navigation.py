"""Navigation by objective: seven groups, each answering one question a plant leader asks, plus Settings & Data.

The sidebar reads like a plant leader's week: promise the order, plan it, run it, improve it, develop people, check the
money. Every page belongs to exactly one group. Pages are registered here (key, title, group, icon, URL) and the app
binds each key to the function that draws it; the sidebar, the page header and the "Related" line all come from this
registry, so a page added here shows up everywhere at once.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import streamlit as st


@dataclass(frozen=True)
class Group:
    key: str
    title: str
    question: str
    icon: str
    color: str = "#4A5568"   # the group's colour: sidebar heading, page buttons, Home card stripe


@dataclass(frozen=True)
class PageDef:
    key: str
    title: str
    group: str        # Group.key, or "" for Home
    icon: str
    url: str
    replaces: str = ""   # the tab (and sub-tab) it came from, for the migration note


GROUPS: tuple[Group, ...] = (
    Group("orders", "1 · Orders & Promise", "Can we commit to this order, and are we keeping our promises?", ":material/handshake:",
          "#1F4E79"),
    Group("plan", "2 · Plan & Schedule", "Is the plan feasible against capacity and materials?", ":material/calendar_month:",
          "#3E5C7E"),
    Group("execute", "3 · Release & Execute", "What runs today, and is it ready?", ":material/play_circle:", "#2D6A73"),
    Group("daily", "4 · Daily Performance", "How did yesterday go, and what are we doing about it?", ":material/monitoring:",
          "#4F6475"),
    Group("improve", "5 · Improve", "What are we making better, and by how much?", ":material/trending_up:", "#3B6B5C"),
    Group("people", "6 · People", "Do we have the right skills on each shift?", ":material/groups:", "#5E5A7A"),
    Group("money", "7 · P&L", "Are we making the plan financially, and why not?", ":material/payments:", "#7A6648"),
    Group("settings", "Settings & Data", "Data source, data fixes, imports and exports.", ":material/settings:", "#4A5568"),
)
GROUP = {g.key: g for g in GROUPS}

PAGES: tuple[PageDef, ...] = (
    PageDef("home", "Home", "", ":material/home:", "home", "Overview"),
    # 1 Orders & Promise
    PageDef("enter_orders", "Enter orders", "orders", ":material/edit_note:", "enter-orders", "Order promise › Order intake"),
    PageDef("promise", "Promise an order", "orders", ":material/event_available:", "promise-an-order", "Order promise › Promise desk"),
    PageDef("order_book", "Order book", "orders", ":material/menu_book:", "order-book", "Order promise › Order book"),
    PageDef("confirmations", "Send confirmations", "orders", ":material/mail:", "confirmations", "Order promise › Confirmations"),
    PageDef("delivery_kpis", "Delivery KPIs", "orders", ":material/local_shipping:", "delivery-kpis", "Order promise › Delivery KPIs"),
    # 2 Plan & Schedule
    PageDef("workbench", "Change the plan", "plan", ":material/edit_calendar:", "workbench", "Planning workbench"),
    PageDef("capacity", "Check capacity load", "plan", ":material/stacked_bar_chart:", "capacity-load",
            "Overview (load) + Levelling & trade-offs (capacity)"),
    PageDef("schedule", "View the schedule", "plan", ":material/view_timeline:", "schedule", "Schedule"),
    PageDef("levers", "Levers & scenarios", "plan", ":material/tune:", "levers-and-scenarios",
            "Sidebar levers + Levelling & trade-offs"),
    PageDef("changeovers", "Sequence changeovers", "plan", ":material/swap_horiz:", "changeovers", "Changeovers"),
    PageDef("versions", "Publish plan versions", "plan", ":material/history:", "plan-versions", "Plan versions"),
    # 3 Release & Execute
    PageDef("release", "Release jobs", "execute", ":material/rocket_launch:", "release-jobs", "Material & sub-assemblies"),
    PageDef("dispatch", "Dispatch lists", "execute", ":material/list_alt:", "dispatch-lists", "Dispatch list"),
    PageDef("closeout", "Close out work orders", "execute", ":material/task_alt:", "close-out", "Order promise › Close-out"),
    # 4 Daily Performance
    PageDef("sqdcc", "SQDCC board", "daily", ":material/dashboard:", "sqdcc-board", "Shop floor (SQDCC)"),
    PageDef("downtime", "Downtime & scrap", "daily", ":material/build:", "downtime-and-scrap",
            "Shop floor (SQDCC): downtime, plant KPIs, quality"),
    PageDef("countermeasures", "Countermeasure log", "daily", ":material/checklist:", "countermeasure-log",
            "Shop floor (SQDCC) tracker + Alerts & actions › Action log"),
    PageDef("alerts", "Review alerts", "daily", ":material/notifications:", "alerts", "Alerts & actions"),
    # 5 Improve
    PageDef("kaizen", "Run Kaizen", "improve", ":material/lightbulb:", "kaizen", "Kaizen & standard work › Kaizen"),
    PageDef("time_study", "Time study", "improve", ":material/timer:", "time-study", "Kaizen & standard work › Time study"),
    PageDef("line_balance", "Balance the line", "improve", ":material/balance:", "line-balance",
            "Kaizen & standard work › Line balance"),
    PageDef("standard_work", "Standard work", "improve", ":material/description:", "standard-work",
            "Kaizen & standard work › Standard work"),
    PageDef("labour", "Labour standards", "improve", ":material/engineering:", "labour-standards",
            "Kaizen & standard work › Labour standards"),
    # 6 People
    PageDef("skills", "Skills matrix", "people", ":material/grid_on:", "skills-matrix", "Workforce & ERP (skills matrix)"),
    PageDef("training", "Training plan", "people", ":material/school:", "training-plan", "Workforce & ERP (cross-training)"),
    PageDef("coverage", "Shift coverage", "people", ":material/schedule:", "shift-coverage", "Workforce & ERP (staffing)"),
    # 7 P&L
    PageDef("pnl", "Plant P&L", "money", ":material/account_balance:", "plant-pnl", "(new)"),
    PageDef("variance", "Variance analysis", "money", ":material/waterfall_chart:", "variance-analysis", "(new)"),
    PageDef("cpu", "Cost per unit", "money", ":material/price_change:", "cost-per-unit", "(new)"),
    PageDef("budget", "Budget setup", "money", ":material/request_quote:", "budget-setup", "(new)"),
    PageDef("savings", "Improvement savings", "money", ":material/savings:", "improvement-savings", "(new)"),
    # Settings & Data
    PageDef("fix_data", "Fix data", "settings", ":material/rule:", "fix-data", "Fix data"),
    PageDef("exports", "Import & export", "settings", ":material/download:", "import-export", "Data & exports"),
    PageDef("erp", "ERP items to clear", "settings", ":material/receipt_long:", "erp-items", "Workforce & ERP (ERP items)"),
)
PAGE = {p.key: p for p in PAGES}

# The two or three pages a user usually opens next, so the groups read as one connected flow
RELATED: dict[str, tuple[str, ...]] = {
    "home": ("order_book", "capacity", "sqdcc"),
    "enter_orders": ("promise", "order_book"),
    "promise": ("order_book", "workbench", "capacity"),
    "order_book": ("promise", "confirmations", "delivery_kpis"),
    "confirmations": ("order_book", "closeout"),
    "delivery_kpis": ("order_book", "closeout", "downtime"),
    "workbench": ("capacity", "schedule", "versions"),
    "capacity": ("levers", "workbench", "coverage"),
    "schedule": ("dispatch", "release", "versions"),
    "levers": ("capacity", "workbench", "changeovers"),
    "changeovers": ("workbench", "schedule", "line_balance"),
    "versions": ("schedule", "dispatch"),
    "release": ("dispatch", "order_book", "schedule"),
    "dispatch": ("release", "sqdcc", "closeout"),
    "closeout": ("delivery_kpis", "labour"),
    "sqdcc": ("downtime", "countermeasures", "alerts"),
    "downtime": ("countermeasures", "kaizen", "labour"),
    "countermeasures": ("sqdcc", "kaizen"),
    "alerts": ("countermeasures", "order_book", "release"),
    "kaizen": ("countermeasures", "savings", "standard_work"),
    "time_study": ("standard_work", "line_balance", "workbench"),
    "line_balance": ("time_study", "labour", "standard_work"),
    "standard_work": ("time_study", "training"),
    "labour": ("downtime", "training", "variance"),
    "skills": ("training", "coverage"),
    "training": ("skills", "coverage", "labour"),
    "coverage": ("skills", "capacity", "dispatch"),
    "pnl": ("variance", "cpu", "savings"),
    "variance": ("labour", "downtime", "countermeasures"),
    "cpu": ("labour", "changeovers", "budget"),
    "budget": ("pnl", "capacity", "coverage"),
    "savings": ("kaizen", "countermeasures", "variance"),
    "fix_data": ("exports", "home"),
    "exports": ("fix_data", "versions"),
    "erp": ("closeout", "countermeasures"),
}

GOTO = "_nav_goto"   # session key: a page key to open on the next run (Home links, tests)


def pages_in(group: str) -> list[PageDef]:
    return [p for p in PAGES if p.group == group]


PENDING = "_nav_state"   # session key: filters to set before any widget is drawn on the next run


def go(key: str, **state) -> None:
    """Open page ``key`` on the next run, with ``state`` set first (the filters the target page should start with).

    The state is applied at the top of the next run, before any widget exists, because a widget's value cannot be
    changed once the widget has been drawn in the current run (the sidebar filters always have been).
    """
    st.session_state[PENDING] = state
    st.session_state[GOTO] = key
    st.rerun()


def apply_pending() -> None:
    st.session_state.update(st.session_state.pop(PENDING, {}))


def tint(color: str, alpha: float) -> str:
    """``color`` (#RRGGBB) mixed with white: a light background in the same hue."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#{:02X}{:02X}{:02X}".format(*(round(255 - (255 - c) * alpha) for c in (r, g, b)))


def sidebar_nav(pages: dict, current: str) -> None:
    """Home, then one coloured, collapsible heading per group; the current group is open and the current page marked."""
    cur_group = PAGE[current].group if current in PAGE else ""
    with st.container(key="sfnav_home" + ("_cur" if current == "home" else "")):
        st.page_link(pages["home"], label="Home", icon=PAGE["home"].icon)
    for g in GROUPS:
        with st.container(key=f"sfnav_{g.key}"), st.expander(g.title, expanded=g.key == cur_group, icon=g.icon):
            st.caption(g.question)
            for p in pages_in(g.key):
                with st.container(key=f"sfpg_{p.key}" + ("_cur" if p.key == current else "")):
                    st.page_link(pages[p.key], label=p.title, icon=p.icon)


def header(current: str, company: str, as_of, scenario: str, extras: list[str] | None = None) -> None:
    """Breadcrumb (group), the page title and one context line."""
    p = PAGE[current]
    if p.group:
        g = GROUP[p.group]
        st.markdown(f'<div class="sf-crumb"><span class="sf-chip" style="background:{g.color}">{g.title}</span>'
                    f'&nbsp; <i>{g.question}</i></div>', unsafe_allow_html=True)
    st.title(p.title if p.key != "home" else "ShopFloor Planner")
    parts = [f"**{company}**", f"as of {pd.Timestamp(as_of):%a %d %b %Y}", *[e for e in (extras or []) if e], f"**{scenario}**"]
    st.caption(" · ".join(parts))


def related(pages: dict, current: str) -> None:
    keys = RELATED.get(current, ())
    if not keys:
        return
    st.divider()
    cols = st.columns([0.6] + [1.0] * len(keys) + [max(0.1, 3.0 - len(keys))])
    cols[0].markdown('<div class="sf-related">Related</div>', unsafe_allow_html=True)
    for c, k in zip(cols[1:], keys, strict=False):
        c.page_link(pages[k], label=PAGE[k].title, icon=PAGE[k].icon)


_BASE_CSS = """
.stMainBlockContainer{padding-top:1.1rem}
.sf-crumb{font-size:.8rem;color:#5B6770;margin-bottom:-.4rem;padding-top:.5rem}
.sf-chip{display:inline-block;color:#FFFFFF;font-weight:700;border-radius:10px;padding:1px 10px;font-style:normal}
.sf-related{font-size:.85rem;color:#5B6770;padding-top:.45rem;font-weight:600}
.sf-card{border-top:5px solid #A0AEC0;border-radius:4px;padding:8px 2px 4px 2px;margin-top:-6px}
.sf-card .t{font-weight:700;font-size:.95rem}
.sf-card .q{font-size:.76rem;color:#5B6770;min-height:2.1em}
.sf-card .k{font-size:1.45rem;font-weight:700;margin:4px 0 0 0;color:#16212B}
.sf-card .kl{font-size:.78rem;color:#5B6770}
.sf-card .tr{font-size:.8rem;margin-top:4px}
.sf-badge{display:inline-block;font-size:.72rem;font-weight:700;border-radius:10px;padding:1px 8px;color:#FFFFFF;float:right}
.sf-h{font-size:1.05rem;font-weight:700;color:#1F3A5F;margin:.4rem 0 .2rem 0}

/* top bar: data source, plant, filters, scenario */
.st-key-sf_topbar{background:#1F3A5F;border-radius:8px;padding:12px 12px 8px 12px;gap:0}
.st-key-sf_topbar [data-testid="stHorizontalBlock"]{align-items:center;gap:.6rem}
.st-key-sf_topbar [data-testid="stElementContainer"]{margin-bottom:0}
.st-key-sf_topbar .sf-tb-label{color:#C9D6E5;font-size:.72rem;font-weight:700;text-transform:uppercase;letter-spacing:.04em;
  line-height:1;margin:0 0 2px 2px}
.st-key-sf_topbar [data-testid="stPageLink-NavLink"]{background:#FFFFFF22;border:1px solid #FFFFFF55}
.st-key-sf_topbar [data-testid="stPageLink-NavLink"] p,.st-key-sf_topbar [data-testid="stPageLink-NavLink"] span{color:#FFFFFF}
.st-key-sf_topbar [data-testid="stCaptionContainer"]{color:#E2E8F0}

/* everything clickable in the page looks like a button */
.stMainBlockContainer [data-testid="stPageLink-NavLink"]{background:#F4F6F9;border:1px solid #AAB7C6;border-radius:6px;
  padding:4px 12px;margin:2px 0}
.stMainBlockContainer [data-testid="stPageLink-NavLink"]:hover{background:#E4E9F0;border-color:#1F3A5F}
.stMainBlockContainer [data-testid="stPageLink-NavLink"] p{font-weight:600;color:#1F3A5F}
.stMainBlockContainer button[data-testid="stBaseButton-secondary"],
.stMainBlockContainer [data-testid="stDownloadButton"] button{background:#EEF2F7;border:1px solid #9FB3CB;font-weight:600}
.stMainBlockContainer button[data-testid="stBaseButton-secondary"]:hover,
.stMainBlockContainer [data-testid="stDownloadButton"] button:hover{background:#DCE6F2;border-color:#1F3A5F}
.stMainBlockContainer button[data-testid="stBaseButton-tertiary"]{justify-content:flex-start;text-align:left;width:100%;
  background:#F1F4F8;border:1px solid #D5DDE6;border-left:4px solid #1F4E79;border-radius:4px;padding:3px 8px;min-height:1.8rem}
.stMainBlockContainer button[data-testid="stBaseButton-tertiary"]:hover{background:#E2E8F0}
.stMainBlockContainer button[data-testid="stBaseButton-tertiary"] div{justify-content:flex-start;text-align:left}
.stMainBlockContainer button[data-testid="stBaseButton-tertiary"] p{text-align:left;font-size:.84rem;color:#16212B}
[class*="st-key-sfalert_Critical"] button[data-testid="stBaseButton-tertiary"]{background:#FDECEC;border-color:#F3C1C1;
  border-left-color:#C53030}
[class*="st-key-sfalert_Warning"] button[data-testid="stBaseButton-tertiary"]{background:#FDF3E3;border-color:#F0D9B0;
  border-left-color:#C9861A}
.stMainBlockContainer [data-testid="stExpander"] summary{background:#F1F4F8;border-radius:6px}
.stMainBlockContainer [data-testid="stExpander"] summary:hover{background:#E2E8F0}
.stMainBlockContainer button[data-baseweb="tab"]{background:#EEF2F7;border-radius:8px 8px 0 0;padding:4px 14px;margin-right:4px}
.stMainBlockContainer button[data-baseweb="tab"][aria-selected="true"]{background:#1F3A5F}
.stMainBlockContainer button[data-baseweb="tab"][aria-selected="true"] p{color:#FFFFFF;font-weight:700}

/* plan at a glance tiles */
[class*="st-key-glance_"]{border-radius:8px;padding:6px 10px 4px 10px;border-left:6px solid #A0AEC0;background:#F1F4F8}
[class*="st-key-glance_"] [data-testid="stMetric"]{background:transparent;border:none;box-shadow:none;padding:0}
[class*="st-key-glance_Green"]{background:#E6F4EA;border-left-color:#1E8449}
[class*="st-key-glance_Amber"]{background:#FDF3E3;border-left-color:#C9861A}
[class*="st-key-glance_Red"]{background:#FDECEC;border-left-color:#C53030}
[class*="st-key-glance_Info"]{background:#EEF2F6;border-left-color:#4F6475}

/* sidebar: one colour per group */
section[data-testid="stSidebar"] div[data-testid="stExpander"] details{border:none}
section[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"]{border-radius:6px;padding:2px 8px;margin:1px 0}
section[data-testid="stSidebar"] [class*="st-key-sfnav_home"] [data-testid="stPageLink-NavLink"]{background:#1F3A5F}
section[data-testid="stSidebar"] [class*="st-key-sfnav_home"] [data-testid="stPageLink-NavLink"] p,
section[data-testid="stSidebar"] [class*="st-key-sfnav_home"] [data-testid="stPageLink-NavLink"] span{color:#FFFFFF;font-weight:700}
"""


def _group_css() -> str:
    rows = []
    for g in GROUPS:
        k, c = g.key, g.color
        rows.append(
            f".st-key-sfnav_{k} summary{{background:{tint(c, .09)};border-left:4px solid {c};border-radius:4px}}"
            f".st-key-sfnav_{k} summary:hover{{background:{tint(c, .18)}}}"
            f".st-key-sfnav_{k} summary p{{font-weight:700;color:{c}}}"
            f".st-key-sfnav_{k} summary [data-testid='stIconMaterial']{{color:{c}}}"
            f".st-key-sfnav_{k} [data-testid='stPageLink-NavLink']{{background:#FFFFFF;border:1px solid {tint(c, .2)}}}"
            f".st-key-sfnav_{k} [data-testid='stPageLink-NavLink']:hover{{background:{tint(c, .12)};border-color:{c}}}"
        )
        for p in pages_in(k):
            rows.append(f".st-key-sfpg_{p.key}_cur [data-testid='stPageLink-NavLink']{{background:{c};border-color:{c}}}"
                        f".st-key-sfpg_{p.key}_cur [data-testid='stPageLink-NavLink'] p,"
                        f".st-key-sfpg_{p.key}_cur [data-testid='stPageLink-NavLink'] span{{color:#FFFFFF;font-weight:700}}")
    return "\n".join(rows)


CSS = "<style>" + _BASE_CSS + _group_css() + "</style>"


def apply_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
