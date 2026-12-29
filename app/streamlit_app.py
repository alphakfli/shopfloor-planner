"""ShopFloor Planner APS dashboard.  Run:  streamlit run app/streamlit_app.py

Pages are grouped by objective (see app/navigation.py): Home, then 1 Orders & Promise, 2 Plan & Schedule,
3 Release & Execute, 4 Daily Performance, 5 Improve, 6 People, 7 Money, and Settings & Data. The data load,
scenario and plan run happen once per run, above the page; each page is a function below.
"""

from __future__ import annotations

import hmac
import inspect
import os
import sys
from dataclasses import replace as _replace
from pathlib import Path

# Allow running directly on Streamlit Community Cloud without prior pip install -e .
_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import changeover_tab  # noqa: E402  sequencing levers and alternate machines
import home_page  # noqa: E402  Home: one status card per group
import kaizen_tab  # noqa: E402  kaizen and standard work
import money_tab  # noqa: E402  plant P&L and budget
import navigation as nav  # noqa: E402  pages grouped by objective
import order_promise_tab  # noqa: E402  order promise tab
import plant_panel  # noqa: E402  plant KPIs and crew coverage
import ui_common as ui  # noqa: E402  shared look with FlowLine
import workbench_tab  # noqa: E402  planning workbench tab

from shopfloor.db import PlanStore, company_state_key
from shopfloor.engine import Scenario, fmt_money, run
from shopfloor.exchange import production_schedule_csv
from shopfloor.io import apply_fixes, fixable_tables, load_files, load_path, table_frame, template_bytes, workbook_bytes
from shopfloor.models import COMPLETED_STATUS, OVERTIME_TRIGGERS, normalize
from shopfloor.plant_kpis import has_plant_data
from shopfloor.reports import (
    dispatch_list_pdf,
    excel_report,
    pdf_schedule_pack,
    powerquery_workbook,
    tier_board_pdf,
)
from shopfloor.sample import build_sample
from shopfloor.sample_boxplant import build_box_sample
from shopfloor.sample_fillpack import build_fillpack_sample
from shopfloor.scheduler import DISPATCH_RULES

st.set_page_config(page_title="ShopFloor Planner — MTO APS & Shop Floor", page_icon="🏭", layout="wide")

_DF_KW = {"width": "stretch"} if "width" in inspect.signature(st.dataframe).parameters else {"use_container_width": True}
_PL_KW = {"width": "stretch"} if "width" in inspect.signature(st.plotly_chart).parameters else {"use_container_width": True}
# Exports are built when the button is clicked (newer Streamlit), not on every rerun
_DL_LAZY = "callable" in (st.download_button.__doc__ or "")


def _dl(fn):
    return fn if _DL_LAZY else fn()


_BT_KW = {"width": "stretch"} if "width" in inspect.signature(st.download_button).parameters else {"use_container_width": True}

# ---------------- Optional Password Authentication Gate ----------------
def _required_password() -> str:
    env_pw = os.environ.get("SHOPFLOOR_APP_PASSWORD", "").strip()
    if env_pw:
        return env_pw
    try:
        return str(st.secrets.get("app_password", "")).strip()
    except Exception:
        return ""


_REQ_PW = _required_password()
if _REQ_PW and not st.session_state.get("sf_authed"):
    st.title("🔒 ShopFloor Planner — Sign In")
    st.caption("Authentication is enabled to protect customer orders, pricing, and shop schedules.")
    pw_in = st.text_input("Access password", type="password")
    if st.button("Sign in") and hmac.compare_digest(pw_in, _REQ_PW):
        st.session_state["sf_authed"] = True
        st.rerun()
    elif pw_in:
        st.error("Incorrect password.")
    st.stop()

NAVY, BLUE, TEAL, ORANGE, AMBER, RED, DARK_RED, GREEN, MUTED, GRID = (
    ui.NAVY, ui.BLUE, "#189AB4", "#DD6B20", ui.AMBER, ui.RED, "#7B1F1F", ui.GREEN, ui.INK2, ui.GRID
)
SCHED_COLOR = {
    "On time": GREEN,
    "At risk (<=2d buffer)": AMBER,
    "Late": RED,
    "Beyond horizon": DARK_RED,
    "Completed": "#94A3B8",
    "Completed (Late)": "#64748B",
}
SEV_ICON = {"Critical": "🔴", "Warning": "🟠", "Info": "🔵"}
RAG_BADGE = {"Green": "🟢 Green", "Amber": "🟠 Amber", "Red": "🔴 Red"}

ui.apply_css()


@st.cache_resource
def _get_store() -> PlanStore:
    db_env = os.environ.get("SHOPFLOOR_DB_PATH", "").strip()
    return PlanStore(db_env if db_env else None)


SAMPLES = {
    "Northstar Custom Signs & Graphics (sign shop)": build_sample,
    "Cedarline Box Co. (corrugated sheet plant)": build_box_sample,
    "Filling & Packing Demo Line (simulated data)": build_fillpack_sample,
}


@st.cache_data(show_spinner=False)
def _get_sample(which: str = next(iter(SAMPLES))):
    return SAMPLES[which]()


@st.cache_data(show_spinner=False)
def _parse_uploads(files: tuple[tuple[str, bytes], ...]):
    return load_files(dict(files))


def _style_fig(fig: go.Figure, height: int = 340, **kw) -> go.Figure:
    return ui.style_fig(fig, height, **kw)


def show_table(df: pd.DataFrame, config: dict | None = None, **kw) -> None:
    if df is None or df.empty:
        st.caption("No records to display.")
        return
    disp = df.copy()
    for col in disp.columns:
        if pd.api.types.is_datetime64_any_dtype(disp[col].dtype):
            disp[col] = disp[col].dt.strftime("%Y-%m-%d").fillna("")
    cfg = {
        c: st.column_config.Column(
            c.replace("_", " ")
            .capitalize()
            .replace(" pct", " %")
            .replace("Wc ", "WC ")
            .replace("Po ", "PO ")
            .replace("Otd", "OTD")
            .replace("Fpy", "FPY")
            .replace("Ctb", "Gate")
            .replace("Erp", "ERP")
        )
        for c in disp.columns
    }
    if config:
        cfg.update(config)
    st.dataframe(disp, hide_index=True, column_config=cfg, **_DF_KW, **kw)


store = _get_store()
_DROP_DIR = _ROOT / "data" / "erp_drop"
_HAS_DROP = _DROP_DIR.is_dir() and (any(_DROP_DIR.glob("*.xlsx")) or any(_DROP_DIR.glob("*.csv")))

# ---------------- Scenario state (kept across pages) ----------------
# The scenario levers are drawn on the "Levers & scenarios" page only, but every page plans with them. Streamlit drops a
# widget's value when its page is not shown, so the values are re-stored at the top of every run.
_LEVER_DEFAULTS = {
    "sf_rule": "Priority then Due Date", "sf_level": False, "sf_batch": False, "sf_rebal": False, "sf_ot": 0,
    "sf_ot_trig": "late_or_risk", "sf_sub": False, "sf_exp": False, "sf_fz": True, "sf_slip_sup": "(none)",
    "sf_slip_days": 10,
}
_KEEP = (*_LEVER_DEFAULTS, "sf_pdays", "g_shift", "g_window", "home_guide_hidden")
nav.apply_pending()   # filters set by a Home link, before any widget is drawn
for _k, _v in _LEVER_DEFAULTS.items():
    st.session_state.setdefault(_k, _v)
for _k in _KEEP:
    if _k in st.session_state:
        st.session_state[_k] = st.session_state[_k]

nav.apply_css()

# ---------------- Pages ----------------
def _page_fn(key: str):
    def _draw() -> None:
        globals()["_PAGE_FUNCS"][key]()
    _draw.__name__ = f"page_{key}"
    return _draw


PAGES = {p.key: st.Page(_page_fn(p.key), title=p.title, icon=p.icon, url_path=p.url, default=p.key == "home")
         for p in nav.PAGES}
current = st.navigation(list(PAGES.values()), position="hidden")
if nav.GOTO in st.session_state:   # a Home link (or a test) asked for another page
    st.switch_page(PAGES[st.session_state.pop(nav.GOTO)])
CURRENT = next(k for k, p in PAGES.items() if p.url_path == current.url_path)

# ---------------- Top bar: data source, plant, global filters, scenario (one slim row) ----------------
SAMPLE_NOTE = {
    "Northstar": "Northstar Custom Signs & Graphics (fictional MTO plant): 16 active orders, routed sub-assemblies, per-day "
                 "calendar, 8 work centres, 28 operators, 20 customers and a season of sales orders (about 600 lines).",
    "Cedarline": "Cedarline Box Co. (fictional corrugated sheet plant): high-mix short runs on 7 work centres, two shifts, "
                 "24 operators, 300 SKUs for 40 customers, 12 weeks of history and about 260 open work orders.",
    "Filling": "Simulated data: one filling and packing line with a new pump bottle, for the stopwatch, crew comparison and line "
               "trial on the Time study page. Pages that need orders, costs or shift history have little to show.",
}


def _tb_label(col, text: str) -> None:
    col.markdown(f"<div class='sf-tb-label'>{text}</div>", unsafe_allow_html=True)


_topbar = st.container(key="sf_topbar")
with _topbar:
    tb = st.columns([1.15, 2.1, 1.45, 1.6, 1.9], vertical_alignment="bottom")
    src_opts = ["Sample company", "Upload Excel or CSV"]
    if _HAS_DROP:
        src_opts.insert(1, "ERP Drop Folder (data/erp_drop)")
    for _k, _q, _opts in (("sf_src", "source", src_opts), ("sf_sample", "plant", list(SAMPLES))):
        if _k not in st.session_state and st.query_params.get(_q) in _opts:   # a refreshed Time study page keeps its plant
            st.session_state[_k] = st.query_params[_q]
    _tb_label(tb[0], "Data")
    src_mode = tb[0].selectbox("Source", src_opts, key="sf_src", label_visibility="collapsed")
    issues = []

    if src_mode == "Sample company":
        _tb_label(tb[1], "Plant")
        which = tb[1].selectbox("Sample company", list(SAMPLES), key="sf_sample", label_visibility="collapsed",
                                help=next((v for k, v in SAMPLE_NOTE.items() if k in st.session_state.get("sf_sample", "")), None))
        data = _get_sample(which)
    elif src_mode.startswith("ERP Drop"):
        xlsx_f = sorted(_DROP_DIR.glob("*.xlsx"))
        data, issues = load_path(xlsx_f[0] if xlsx_f else _DROP_DIR)
        _tb_label(tb[1], "Plant")
        tb[1].caption(f"ERP drop: {xlsx_f[0].name if xlsx_f else 'CSV folder'}")
    else:
        _tb_label(tb[1], "Plant")
        with tb[1].popover("Upload files", icon=":material/upload:"):
            uploads = st.file_uploader(
                "Upload one `.xlsx` workbook or multiple `.csv` tables",
                type=["xlsx", "xlsm", "csv"],
                accept_multiple_files=True,
            )
            st.download_button("Blank template", template_bytes(), "shopfloor_template.xlsx", key="dl_tpl_sidebar", **_BT_KW)
        if not uploads:
            st.info("Upload a workbook or CSVs with **Upload files** in the top bar, or switch back to **Sample company**.")
            st.stop()
        data, issues = _parse_uploads(tuple((u.name, u.getvalue()) for u in uploads))

    # Fixes made on the Fix data page sit on top of the loaded source for this session (until the source changes)
    if src_mode == "Sample company":
        src_key = "sample:" + which
    elif src_mode.startswith("ERP Drop"):
        src_key = "drop:" + "|".join(f"{f.name}:{f.stat().st_mtime_ns}" for f in sorted(_DROP_DIR.glob("*.*")))
    else:
        src_key = "upload:" + "|".join(f"{u.name}:{u.size}" for u in uploads)
    if st.session_state.get("sf_fix_key") != src_key:
        st.session_state["sf_fix_key"] = src_key
        st.session_state["sf_fixes"] = {}
    if st.session_state["sf_fixes"]:
        data, issues = apply_fixes(data, st.session_state["sf_fixes"])
    n_err = sum(i.severity == "error" for i in issues)
    if n_err:
        st.error(f"The data has {n_err} error(s). Correct them under **Settings & Data › Fix data**, or in your file and upload it again.")

    # Key SQLite state by company setting (not upload filename) so daily ERP drops preserve history!
    dkey = company_state_key(data.settings.company)

    # Load persistent operational state (actions, countermeasures, manual overrides) from SQLite!
    persisted_actions = store.load_table(dkey, "actions", fallback=data.actions)
    persisted_cm = store.load_table(dkey, "countermeasures", fallback=data.countermeasures)
    kz_cm = data.countermeasures[(data.countermeasures["event_id"] != "") & ~data.countermeasures["cm_id"].isin(persisted_cm["cm_id"])]
    if len(kz_cm):   # kaizen countermeasures of the data file join a log saved before the Kaizen module existed
        persisted_cm = pd.concat([persisted_cm, kz_cm], ignore_index=True)
        store.save_table(dkey, "countermeasures", persisted_cm)
    persisted_ovr = store.load_table(dkey, "overrides", fallback=data.overrides)
    data = _replace(data, actions=persisted_actions, countermeasures=persisted_cm, overrides=persisted_ovr)

    # Check if a published plan exists in SQLite for frozen-zone anchoring
    latest_vid = store.latest_version_id(dkey)
    active_actions = store.load_plan_actions(dkey)     # approved workbench decisions in force
    frozen_ops_df = None
    if latest_vid is not None:
        loaded_v = store.get_version_tables(latest_vid)
        if loaded_v is not None:
            frozen_ops_df = loaded_v[2]

    # Global filters: apply to every page that shows shifts or dated work (schedule, dispatch, people)
    _shifts = [x for x in ("Day", "Afternoon", "Night") if x in set(data.operators["shift"])] or sorted(set(data.operators["shift"]))
    if any(x not in _shifts for x in st.session_state.get("g_shift", [])):
        st.session_state["g_shift"] = []
    _tb_label(tb[2], "Shift")
    g_shift = tb[2].multiselect("Shift", _shifts, key="g_shift", placeholder="All shifts", label_visibility="collapsed")
    _as_of = pd.Timestamp(data.settings.as_of_date).date()
    _w = st.session_state.get("g_window")
    if not (isinstance(_w, (list, tuple)) and len(_w) == 2 and _w[0] >= _as_of - pd.Timedelta(days=400).to_pytimedelta()):
        st.session_state["g_window"] = (_as_of, _as_of + pd.Timedelta(days=27).to_pytimedelta())
    _tb_label(tb[3], "Date range")
    g_window = tb[3].date_input("Date range", key="g_window", label_visibility="collapsed",
                                help="Schedule, dispatch lists and dated tables show work in this range.")
    if not (isinstance(g_window, (list, tuple)) and len(g_window) == 2):   # half-picked range: wait for the end date
        g_window = (g_window[0] if isinstance(g_window, (list, tuple)) and g_window else _as_of,) * 2
    G_START, G_END = pd.Timestamp(g_window[0]), pd.Timestamp(g_window[1]) + pd.Timedelta(hours=23, minutes=59)
    G_SHIFTS = list(g_shift) or _shifts

    # ---------------- Scenario (levers are set on the Levers & scenarios page) ----------------
    st.session_state.setdefault("sf_pdays", int(data.settings.past_due_arrival_days))
    _ss = st.session_state
    rule, lvl_load, batch_set, rebal_ops = _ss["sf_rule"], _ss["sf_level"], _ss["sf_batch"], _ss["sf_rebal"]
    lock_fz, ot_cap, ot_trig, sub_ovf, exp_pos = _ss["sf_fz"], _ss["sf_ot"], _ss["sf_ot_trig"], _ss["sf_sub"], _ss["sf_exp"]
    sup_names = data.supplier_names()
    open_sups = sorted(set(data.purchase_orders["supplier_id"]) - {""})
    if _ss["sf_slip_sup"] not in ["(none)", *open_sups]:
        _ss["sf_slip_sup"] = "(none)"
    slip_sup = _ss["sf_slip_sup"]
    slip_days = int(_ss["sf_slip_days"]) if slip_sup != "(none)" else 0
    pdays = int(_ss["sf_pdays"])

    scen_parts: list[str] = []
    if rule != "Priority then Due Date":
        scen_parts.append(rule.split(" (")[0])
    if lvl_load:
        scen_parts.append("Levelled")
    if batch_set:
        scen_parts.append("Campaign-Batched")
    if rebal_ops:
        scen_parts.append("Crew-Rebalanced")
    if ot_cap > 0:
        scen_parts.append(f"OT {ot_cap}% ({ot_trig})")
    if sub_ovf:
        scen_parts.append("Subcontract")
    if exp_pos:
        scen_parts.append("Expedited POs")
    if slip_days:
        scen_parts.append(f"{slip_sup} {slip_days:+d}d")
    if pdays != data.settings.past_due_arrival_days:
        scen_parts.append(f"Past-due {pdays}d")

    scen_name = "Scenario: " + " + ".join(scen_parts) if scen_parts else "Base case"
    scen = Scenario(
        name=scen_name,
        dispatch_rule=rule,
        level_load=lvl_load,
        batch_setups=batch_set,
        rebalance_operators=rebal_ops,
        overtime_cap_pct=float(ot_cap),
        overtime_trigger=ot_trig,
        subcontract_overflow=sub_ovf,
        expedite_pos=exp_pos,
        respect_frozen_zone=lock_fz,
        frozen_plan_ops=frozen_ops_df if lock_fz else None,
        supplier_delay={slip_sup: slip_days} if slip_days else {},
        past_due_arrival_days=pdays,
        plan_actions=active_actions,
    )
    _tb_label(tb[4], "Scenario")
    tb[4].page_link(PAGES["levers"], label=scen.name.replace("Scenario: ", ""), icon=":material/tune:",
                    help="Change the levers on Levers & scenarios")

if st.session_state["sf_fixes"]:
    st.caption(f"✏️ {len(st.session_state['sf_fixes'])} table(s) corrected in **Fix data** (this session).")

with st.sidebar:
    nav.sidebar_nav(PAGES, CURRENT)
    st.caption("Open-source MIT licence · Light-weight APS for MTO shops.")

# ---------------- Run Engine ----------------
try:
    res = run(data, scen)
    base_scen = Scenario(respect_frozen_zone=lock_fz, frozen_plan_ops=frozen_ops_df if lock_fz else None,
                         plan_actions=active_actions)
    base_res = run(data, base_scen) if scen.name != "Base case" else res
except Exception as exc:
    st.error(f"Planner calculation failed: {exc}")
    st.stop()

S, B = res.summary(), base_res.summary()
s = res.settings
cur = s.currency


def _delta(key: str, fmt=lambda v: f"{v:+,.0f}") -> str | None:
    if scen.name == "Base case":
        return None
    dv = float(S[key]) - float(B[key])
    if abs(dv) < 1e-6:
        return None
    return fmt(dv)


# ---------------- Page header ----------------
active_pins = int(data.overrides["active"].sum()) if not data.overrides.empty else 0
fz_badge = f"Frozen zone locked to v{latest_vid}" if (lock_fz and latest_vid is not None) else ""
pin_badge = f"{active_pins} manual pin(s)" if active_pins > 0 else ""
_ml = res.material_link
nav.header(CURRENT, s.company, s.as_of_date, scen.name,
           extras=[f"horizon {s.horizon_weeks} weeks", fz_badge, pin_badge,
                   (f"FlowLine material status for {_ml['matched']} orders" if _ml.get("matched") else "")])


def _beyond_horizon_banner() -> None:
    if S["orders_beyond_horizon"] > 0:
        st.error(
            f"⚠️ **{S['orders_beyond_horizon']} order(s) exceed finite capacity across the {s.horizon_weeks}-week horizon** "
            f"(`{S['unscheduled_hours']:.1f}h` unscheduled — marked **Beyond horizon** with no fake finish date)."
        )


def _glance_status() -> list[str]:
    """Green / Amber / Red / Info for each of the six plan headline numbers, in _exec_kpis order."""
    act = max(1, int(S["active_orders"]))
    late_share = S["orders_late"] / act
    return [
        "Green" if S["otd_pct"] >= 95 else ("Amber" if S["otd_pct"] >= 85 else "Red"),
        "Green" if S["orders_late"] == 0 else ("Amber" if late_share <= 0.15 else "Red"),
        "Green" if S["penalty_exposure"] <= 0 else ("Amber" if late_share <= 0.15 else "Red"),
        "Green" if S["peak_util_pct"] <= s.max_util_pct else ("Amber" if S["peak_util_pct"] <= 100 else "Red"),
        "Info",
        "Green" if S["alerts_critical"] == 0 else ("Amber" if S["alerts_critical"] <= 3 else "Red"),
    ]


def _exec_kpis(colored: bool = False) -> None:
    """The six plan headline numbers (vs the base case when a scenario is active); ``colored`` tints each by status."""
    kcols = st.columns(6)
    if colored:
        kcols = [c.container(key=f"glance_{st_}_{i}") for i, (c, st_) in enumerate(zip(kcols, _glance_status(), strict=True))]
    kcols[0].metric(
        "On-time delivery",
        f"{S['otd_pct']:.1f}%",
        _delta("otd_pct", lambda v: f"{v:+.1f}%"),
        help=f"{S['orders_on_time']} of {S['active_orders']} active orders finish on or before due date.",
    )
    kcols[1].metric(
        "Late orders",
        f"{S['orders_late']} ({S['total_late_days']}d)",
        _delta("orders_late", lambda v: f"{v:+.0f} jobs"),
        delta_color="inverse",
        help=f"Includes {S['orders_beyond_horizon']} beyond-horizon overflow order(s).",
    )
    kcols[2].metric(
        "Penalty exposure",
        fmt_money(S["penalty_exposure"], cur),
        _delta("penalty_exposure", lambda v: fmt_money(v, cur)),
        delta_color="inverse",
    )
    kcols[3].metric(
        "Peak load",
        f"{S['peak_util_pct']:.0f}%",
        _delta("peak_util_pct", lambda v: f"{v:+.0f}%"),
        delta_color="inverse",
        help=f"Highest weekly utilization in next 4 weeks ({S['peak_bottleneck']}).",
    )
    kcols[4].metric(
        "Extra spend",
        fmt_money(S["incremental_cost"], cur),
        _delta("incremental_cost", lambda v: fmt_money(v, cur)),
        delta_color="inverse",
    )
    kcols[5].metric(
        "Critical alerts",
        str(S["alerts_critical"]),
        _delta("alerts_critical", lambda v: f"{v:+.0f}"),
        delta_color="inverse",
    )


# ==============================================================================
# PAGES
# ==============================================================================

def page_home() -> None:
    """Home: one status card per group, the plan headline numbers and the guide to the app."""
    _beyond_horizon_banner()
    home_page.render(data=data, res=res, store=store, dkey=dkey, S=S, pages=PAGES, active=active_actions,
                     glance=lambda: _exec_kpis(colored=True))


def page_capacity() -> None:
    """Capacity load: delivery status, load vs capacity by work centre and week, and the top alerts."""
    _beyond_horizon_banner()
    c_left, c_right = st.columns([1.08, 1.0])
    with c_left:
        st.subheader("Delivery status of open orders")
        act_ords = res.schedule.orders[res.schedule.orders["status"] != COMPLETED_STATUS]
        s_order = [st_k for st_k in ("Beyond horizon", "Late", "At risk (<=2d buffer)", "On time") if (act_ords["schedule_status"] == st_k).any() or st_k != "Beyond horizon"]
        s_cnt = act_ords["schedule_status"].value_counts().reindex(s_order).fillna(0).astype(int)
        fig_s = go.Figure(
            go.Bar(
                x=s_cnt.values,
                y=s_cnt.index,
                orientation="h",
                marker_color=[SCHED_COLOR[k] for k in s_cnt.index],
                text=s_cnt.values,
                textposition="outside",
            )
        )
        fig_s.update_yaxes(autorange="reversed")
        fig_s.update_xaxes(visible=False, range=[0, max(1, int(s_cnt.max())) * 1.22])
        st.plotly_chart(_style_fig(fig_s, 205, showlegend=False), **_PL_KW)

        st.subheader("Work centre load, next 4 weeks")
        lb = res.levelling.line_balance
        if not lb.empty:
            fig_lb = go.Figure()
            fig_lb.add_bar(
                name="Scheduled in-house (h)",
                x=lb["wc_id"] + " " + lb["work_center"].str.slice(0, 14),
                y=lb["inhouse_4wk"],
                marker_color=[RED if u > s.max_util_pct else (AMBER if u > 82 else BLUE) for u in lb["peak_week_util_pct"]],
                text=[f"{u:.0f}% pk" for u in lb["peak_week_util_pct"]],
                textposition="outside",
            )
            fig_lb.add_scatter(
                name="4-wk Effective Capacity (h)",
                x=lb["wc_id"] + " " + lb["work_center"].str.slice(0, 14),
                y=lb["cap_4wk"],
                mode="markers+lines",
                line=dict(color=NAVY, width=2, dash="dash"),
            )
            st.plotly_chart(_style_fig(fig_lb, 285), **_PL_KW)

    with c_right:
        tm = res.levelling.tradeoff_matrix
        if not tm.empty:
            best_z = tm[tm["option"] == res.levelling.best_zero_cost_option]
            best_r = tm[tm["option"] == res.levelling.best_roi_option]
            bz_txt = (
                f"**{best_z.iloc[0]['option']}** reaches **{best_z.iloc[0]['otd_pct']:.1f}% OTD** at **{cur}0** extra spend"
                if not best_z.empty
                else ""
            )
            br_txt = (
                f"**{best_r.iloc[0]['option']}** delivers **{fmt_money(best_r.iloc[0]['net_benefit'], cur)}** net penalty benefit"
                if not best_r.empty
                else ""
            )
            st.info(f"💡 **Trade-Off Advisor:** {bz_txt}. {br_txt}.")

        st.subheader("Top alerts")
        for a in res.alerts.head(8).itertuples():
            st.markdown(
                f"{SEV_ICON.get(a.severity, '⚪')} **{a.area} · {a.reference}** — {a.message}  \n"
                f"<span style='color:{MUTED};font-size:0.88rem'>→ {a.suggested_action} <i>({a.owner})</i></span>",
                unsafe_allow_html=True,
            )

    m4 = st.columns(4)
    m4[0].metric("Clear-to-release orders", f"{S['orders_ready']} of {S['active_orders']}")
    m4[1].metric("Line balance efficiency", f"{S['balance_efficiency_pct']:.1f}%", _delta("balance_efficiency_pct", lambda v: f"{v:+.1f}%"))
    m4[2].metric("Today's SQDCC attainment", f"{S['attainment_today_pct']:.1f}%")
    m4[3].metric("Today's first-pass yield", f"{S['fpy_today_pct']:.1f}%")

    st.subheader("Weekly capacity vs load")
    wc_list = ["All Work Centres (Utilization Heatmap)"] + [
        f"{r.wc_id} — {r.name}" for r in data.work_centers.itertuples()
    ]
    sel_wc = st.selectbox("Inspect weekly capacity vs load", wc_list, key="cap_wc")
    wk_cur = res.schedule.weekly_wc_load
    wk_base = base_res.schedule.weekly_wc_load

    if sel_wc.startswith("All"):
        piv_u = wk_cur.pivot_table(index="wc_id", columns="week_label", values="utilization_vs_eff_pct", sort=False)
        piv_u.index = [f"{w} {data.wc_names().get(w, '')[:18]}" for w in piv_u.index]
        fig_hm = px.imshow(
            piv_u,
            text_auto=".0f",
            aspect="auto",
            color_continuous_scale=[(0.0, "#EFF6FF"), (0.65, "#93C5FD"), (0.9, "#FDE68A"), (1.0, "#F87171")],
            zmin=0,
            zmax=115,
        )
        st.plotly_chart(_style_fig(fig_hm, 330), **_PL_KW)
    else:
        wid = sel_wc.split(" — ")[0]
        c_sub = wk_cur[wk_cur["wc_id"] == wid]
        b_sub = wk_base[wk_base["wc_id"] == wid]
        fig_wc = go.Figure()
        if scen.name != "Base case":
            fig_wc.add_bar(name="Base Case Load (h)", x=b_sub["week_label"], y=b_sub["scheduled_inhouse_hours"], marker_color="#CBD5E1")
        fig_wc.add_bar(name="Active Scenario Load (h)", x=c_sub["week_label"], y=c_sub["scheduled_inhouse_hours"], marker_color=BLUE)
        fig_wc.add_scatter(name="Regular Capacity (h)", x=c_sub["week_label"], y=c_sub["regular_capacity"], mode="lines+markers", line=dict(color=GREEN, width=2, dash="dot"))
        fig_wc.add_scatter(name="Effective Capacity (h)", x=c_sub["week_label"], y=c_sub["effective_capacity"], mode="lines+markers", line=dict(color=NAVY, width=2.5))
        st.plotly_chart(_style_fig(fig_wc, 330, barmode="group"), **_PL_KW)


def page_levers() -> None:
    """Levers & scenarios: set the what-if levers (every page plans with them) and compare the seven strategies."""
    st.caption("The levers below re-plan every page. Start from a preset, then fine-tune; the scenario name in the top bar "
               "says what is switched on.")
    with st.container(border=True):
        lc1, lc2, lc3 = st.columns(3)
        with lc1:
            st.markdown("##### Levelling & balancing ($0)")
            p_cols = st.columns(3)
            if p_cols[0].button("Base", help="Reset to unlevelled baseline", **_BT_KW):
                st.session_state["sf_rule"] = "Priority then Due Date"
                st.session_state["sf_level"] = False
                st.session_state["sf_batch"] = False
                st.session_state["sf_rebal"] = False
                st.session_state["sf_ot"] = 0
                st.session_state["sf_sub"] = False
                st.session_state["sf_exp"] = False
            if p_cols[1].button("Lean", help="Enable Load Levelling + Colour Batching + Crew Rebalance ($0 extra cost)", **_BT_KW):
                st.session_state["sf_rule"] = "Priority then Due Date"
                st.session_state["sf_level"] = True
                st.session_state["sf_batch"] = True
                st.session_state["sf_rebal"] = True
                st.session_state["sf_ot"] = 0
                st.session_state["sf_sub"] = False
                st.session_state["sf_exp"] = False
            if p_cols[2].button("Max", help="Full recovery: Lean levers + Expedite POs + Targeted OT + Subcontract", **_BT_KW):
                st.session_state["sf_rule"] = "Critical Ratio (CR)"
                st.session_state["sf_level"] = True
                st.session_state["sf_batch"] = True
                st.session_state["sf_rebal"] = True
                st.session_state["sf_ot"] = 85
                st.session_state["sf_sub"] = True
                st.session_state["sf_exp"] = True

            st.selectbox("Dispatch sequence rule", list(DISPATCH_RULES), key="sf_rule")
            st.checkbox("Level flexible slack jobs ($0)", key="sf_level")
            st.checkbox("Batch colour / setup campaigns ($0)", key="sf_batch")
            st.checkbox("Rebalance cross-trained crew ($0)", key="sf_rebal")
            st.checkbox(
                f"Lock frozen zone (next {data.settings.frozen_days}d)",
                key="sf_fz",
                help="Protects start dates & sequence of jobs inside the frozen window from the latest published plan.",
            )


        with lc2:
            st.markdown("##### Paid levers")

            st.slider("Bottleneck overtime cap (%)", 0, 100, step=15, key="sf_ot")
            st.selectbox(
                "Overtime trigger policy",
                list(OVERTIME_TRIGGERS),
                key="sf_ot_trig",
                help="late_or_risk = only jobs projected to breach due buffer; priority_1_2 = Rush/High jobs; any_queue = whenever full.",
            )
            st.checkbox("Subcontract overflow steps (capped)", key="sf_sub")
            st.checkbox("Expedite gating long-lead POs", key="sf_exp")


        with lc3:
            st.markdown("##### Supply what-if")

            slip_sup = st.selectbox(
                "Supplier slips (+) or recovers (-)",
                ["(none)"] + open_sups,
                format_func=lambda x: x if x == "(none)" else f"{x} {sup_names.get(x, '')}",
                key="sf_slip_sup",
            )
            if slip_sup != "(none)":
                st.slider("Supplier shift (days)", -14, 30, step=1, key="sf_slip_days")
            st.slider("Past-due POs arrive in (days)", 1, 25, key="sf_pdays")
    _exec_kpis()
    st.markdown("**Cost vs. On-Time Delivery Trade-Off Frontier (7 Simulated Strategies)**")
    tm = res.levelling.tradeoff_matrix
    if not tm.empty:
        fig_tf = go.Figure()
        fig_tf.add_scatter(
            x=tm["incremental_cost"],
            y=tm["otd_pct"],
            mode="markers+text",
            text=[opt.split(".")[0] for opt in tm["option"]],
            textposition="top center",
            marker=dict(
                size=np.clip(tm["otd_pct"] / 4.2, 14, 28),
                color=[GREEN if "Best" in t or "Highest" in t else (BLUE if "Max" in t else ORANGE) for t in tm["recommendation_tag"]],
                line=dict(width=1.5, color="white"),
            ),
        )
        fig_tf.add_hline(y=s.target_otd_pct, line_dash="dash", line_color=GREEN)
        fig_tf.update_xaxes(title=f"Incremental Cash Spend ({cur})")
        fig_tf.update_yaxes(title="Customer On-Time Delivery (%)", range=[max(35, float(tm["otd_pct"].min()) - 8), 105])
        st.plotly_chart(_style_fig(fig_tf, 330, showlegend=False), **_PL_KW)

    st.markdown("#### Side-by-Side Strategy Trade-Off Matrix")
    show_table(
        res.levelling.tradeoff_matrix,
        config={
            "expedite_cost": st.column_config.NumberColumn(f"Expedite ({cur})", format=f"{cur}%,.0f"),
            "incremental_cost": st.column_config.NumberColumn(f"Extra cost ({cur})", format=f"{cur}%,.0f"),
            "penalty_exposure": st.column_config.NumberColumn(f"Penalty left ({cur})", format=f"{cur}%,.0f"),
            "penalties_avoided": st.column_config.NumberColumn(f"Penalties saved ({cur})", format=f"{cur}%,.0f"),
            "net_benefit": st.column_config.NumberColumn(f"Net financial gain ({cur})", format=f"{cur}%+,.0f"),
        },
    )

    sub_a, sub_b, sub_c = st.tabs(
        [
            f"1. Load Levelling Candidates ({len(res.levelling.levelling_candidates)})",
            f"2. Colour / Setup Campaigns ({len(res.levelling.campaign_batches)})",
            f"3. Cross-Trained Crew Moves ({len(res.levelling.rebalance_moves)})",
        ]
    )
    with sub_a:
        show_table(res.levelling.levelling_candidates)
    with sub_b:
        show_table(res.levelling.campaign_batches)
    with sub_c:
        show_table(res.levelling.rebalance_moves)

    st.markdown("#### Order-by-Order Recovery & Trade-Off Prescriptions")
    show_table(res.levelling.order_prescriptions)


def page_workbench() -> None:
    """Planning workbench: status of the plan in force, urgent order check, drafts, propose and approve."""
    st.caption("Planning workbench: check the plan in force, test an urgent order, draft changes, then propose them for approval.")
    workbench_tab.render(
        data=data, scen=scen, res=res, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
        active=active_actions, latest_vid=latest_vid, cur=cur,
    )


def page_schedule() -> None:
    """The schedule: Gantt by order or work centre, the release gate per order, pins and overrides."""
    _beyond_horizon_banner()
    st.caption(f"Operations between {G_START:%d %b} and {G_END:%d %b %Y} (the top bar date range).")
    g_ctrl1, g_ctrl2 = st.columns([1.2, 2.0])
    g_mode = g_ctrl1.radio("Group the Gantt by", ["Order", "Work centre"], horizontal=True)
    fam_filter = g_ctrl2.multiselect(
        "Filter product families",
        sorted(res.schedule.orders["product_family"].unique()),
        default=[],
        placeholder="All product families",
    )

    ops_df = res.schedule.operations[res.schedule.operations["start_date"].notna()].copy()
    ops_df = ops_df[(ops_df["finish_date"] >= G_START) & (ops_df["start_date"] <= G_END)]   # global date range
    ords_disp = res.schedule.orders[res.schedule.orders["status"] != COMPLETED_STATUS].copy()
    if fam_filter:
        ops_df = ops_df[ops_df["product_family"].isin(fam_filter)]
        ords_disp = ords_disp[ords_disp["product_family"].isin(fam_filter)]

    n_ord = ops_df["order_id"].nunique()
    if g_mode == "Order" and n_ord > 60:   # a large plan: show the orders that start first (a 260-row Gantt is unreadable)
        keep_n = st.slider("Orders shown (earliest start first)", 20, int(n_ord), 60, 10, key="sf_gantt_n")
        keep_ids = ops_df.groupby("order_id")["start_date"].min().sort_values().index[:keep_n]
        ops_df = ops_df[ops_df["order_id"].isin(keep_ids)]
    if not ops_df.empty:
        if g_mode == "Order":
            fig_g = px.timeline(
                ops_df,
                x_start="start_date",
                x_end="finish_date",
                y="order_id",
                color="work_center",
                hover_data=["customer", "work_item", "operation", "max_parallel", "setup_hours", "run_hours", "overtime_hours", "pinned", "frozen"],
                color_discrete_sequence=px.colors.qualitative.Safe,
            )
            first = ops_df.groupby("order_id")["start_date"].min().sort_values()
            rows = list(first.index)
            due_by = ords_disp.set_index("order_id")["due_date"]
            ui.add_due_lines(fig_g, rows, [due_by.get(o) for o in rows], label="Due date")
        else:
            ops_df["wc_label"] = ops_df["wc_id"] + " " + ops_df["work_center"]
            fig_g = px.timeline(
                ops_df.sort_values("wc_id"),
                x_start="start_date",
                x_end="finish_date",
                y="wc_label",
                color="colour_group",
                text="order_id",
                hover_data=["order_id", "work_item", "customer", "operation", "max_parallel", "setup_hours", "run_hours", "campaign_saved"],
            )
            fig_g.update_yaxes(autorange="reversed", title=None)

        ui.add_today(fig_g, s.as_of_date)
        n_rows = ops_df["order_id"].nunique() if g_mode == "Order" else ops_df["wc_id"].nunique()
        st.plotly_chart(_style_fig(fig_g, max(320, 80 + 26 * n_rows)), **_PL_KW)
        st.caption("Bars: operations, coloured by work centre (or colour group). Red vertical line: the order's due date. "
                   "Dotted line: today." if g_mode == "Order" else "Bars: operations by work centre, labelled with the order. "
                   "Dotted line: today.")

    st.subheader("Order schedule and release gate")
    cols_sched = [
        "order_id", "customer", "project_name", "product_family", "colour_group", "qty", "priority",
        "status", "ctb_status", "scheduled_start", "scheduled_finish", "due_date", "slack_days",
        "total_hours", "unscheduled_hours", "overtime_hours", "schedule_status",
        "pinned", "frozen", "bottleneck_wc", "gating_factor", "penalty_exposure",
    ]
    show_table(
        ords_disp[cols_sched],
        config={"penalty_exposure": st.column_config.NumberColumn(f"Penalty risk ({cur})", format=f"{cur}%,.0f")},
    )

    st.subheader("Pins and overrides")
    st.caption(
        "Pin an order (or a specific order + work centre) to a target start date and rank #1..N. Toggle `active = True` to enforce immediately."
    )
    ovr_edit = st.data_editor(
        data.overrides,
        num_rows="dynamic",
        hide_index=True,
        key="overrides_editor_widget",
        **_DF_KW,
    )
    if not ovr_edit.equals(data.overrides):
        store.save_table(dkey, "overrides", ovr_edit)
        st.rerun()


def page_changeovers() -> None:
    """Changeovers: sequence a machine's week, alternate machines (sheet plant data)."""
    changeover_tab.render(data=data, scen=scen, active=active_actions, frozen_ops=frozen_ops_df, lock_fz=lock_fz, cur=cur)


def page_versions() -> None:
    """Publish plan versions: frozen zone and schedule stability."""
    st.subheader("Published plans, frozen zone and stability")
    pub_c1, pub_c2, pub_c3 = st.columns([1.2, 2.0, 1.0])
    pub_lbl = pub_c1.text_input("Version label (optional)", placeholder="e.g. Tuesday Morning Official Plan")
    pub_note = pub_c2.text_input("Planner note", placeholder="e.g. Applied $0 Lean levers + pinned CO-2403 on WC-03")
    if pub_c3.button("Publish plan version", **_BT_KW):
        new_vid = store.publish_plan(dkey, scen.name, S, res.schedule, label=pub_lbl.strip(), notes=pub_note.strip())
        st.success(f"Published **v{new_vid}** to SQLite (`{store.db_path.name}`). It now anchors the {s.frozen_days}-day frozen horizon!")
        st.rerun()

    v_hist = store.list_versions(dkey)
    if v_hist.empty:
        st.info(
            "No published plan versions saved yet for this dataset. Click **📌 Publish Plan Version** above to snapshot today's schedule, "
            f"lock the {s.frozen_days}-day frozen zone, and track day-over-day schedule stability and nervousness."
        )
    else:
        st.markdown("#### Published Plan History")
        show_table(
            v_hist.drop(columns=["dataset_key"]),
            config={
                "penalty_exposure": st.column_config.NumberColumn(f"Penalty ({cur})", format=f"{cur}%,.0f"),
                "incremental_cost": st.column_config.NumberColumn(f"Extra cost ({cur})", format=f"{cur}%,.0f"),
            },
        )
        comp_vid = st.selectbox(
            "Compare current live schedule against published baseline",
            list(v_hist["version_id"]),
            format_func=lambda vid: f"v{vid} — {v_hist.set_index('version_id').loc[vid, 'label']} ({v_hist.set_index('version_id').loc[vid, 'published_at']})",
        )
        comp = store.compare_schedule(res.schedule, int(comp_vid))
        if comp is not None:
            sc1, sc2, sc3, sc4, sc5 = st.columns(5)
            sc1.metric("Schedule stability (<=1d shift)", f"{comp.stability_pct:.1f}%")
            sc2.metric("Avg finish date shift", f"{comp.mean_abs_shift_days:.2f} d")
            sc3.metric("Start-date nervousness", f"{comp.start_nervousness_days:.2f} d")
            sc4.metric("Orders recovered", str(comp.recovered_orders))
            sc5.metric("Newly late orders", str(comp.newly_late_orders), delta_color="inverse")
            if not comp.frozen_op_moves.empty:
                st.error(
                    f"🔴 **{len(comp.frozen_op_moves)} frozen operation(s) could not keep their published start date** "
                    "(e.g. machine down / 0% capacity on frozen day):"
                )
                show_table(comp.frozen_op_moves)
            st.markdown("#### Order-by-Order Schedule Drift vs. Published Baseline")
            show_table(comp.order_diffs)


def page_release() -> None:
    """Release jobs: release gate per order, multi-level BOM, sub-assemblies and supplier POs."""
    rd = res.mrp.order_readiness
    open_rd = rd[~rd["status"].isin([COMPLETED_STATUS])]
    blocked_states = ("Material delay", "Design hold")
    r1, r2, r3, r4 = st.columns(4)
    r1.metric("Ready to release now", int((open_rd["ctb_status"] == "Ready now").sum()))
    r2.metric("Ready by release date", int((open_rd["ctb_status"] == "Ready by release").sum()))
    r3.metric("Blocked", int(open_rd["ctb_status"].isin(blocked_states).sum()), help="Material delay or design hold")
    r4.metric("In progress", int((open_rd["ctb_status"] == "In progress").sum()))
    st.subheader("Release gate by order")
    gate_opts = [x for x in ("Ready now", "Ready by release", "Material delay", "Design hold", "In progress") if x in set(open_rd["ctb_status"])]
    if any(x not in gate_opts for x in st.session_state.get("rel_gate", [])):
        st.session_state["rel_gate"] = []
    gate_f = st.multiselect("Gate status", gate_opts, key="rel_gate", placeholder="All gate statuses")
    gate_v = open_rd[open_rd["ctb_status"].isin(gate_f)] if gate_f else open_rd
    show_table(gate_v.drop(columns=[c for c in ("status",) if c in gate_v.columns]), height=min(420, 40 + 35 * len(gate_v)))
    st.subheader("Clear to build, sub-assemblies and supplier POs")
    b_top1, b_top2 = st.columns([1.0, 2.2])
    open_ids = [r.order_id for r in res.mrp.order_readiness.itertuples() if r.status not in (COMPLETED_STATUS, "In progress")]
    sel_ord = b_top1.selectbox(
        "Inspect exploded multi-level BOM for order",
        open_ids,
        # customers from the plan itself, so urgent orders approved in the workbench show too
        format_func=lambda oid: f"{oid} — {res.mrp.order_readiness.set_index('order_id').loc[oid, 'customer']}",
    )
    if sel_ord:
        rd_row = res.mrp.order_readiness.set_index("order_id").loc[sel_ord]
        b_top2.markdown(
            f"**{sel_ord} ({rd_row['project_name']})** · Top item `{rd_row['item_id']}` x `{rd_row['qty']:.0f}`  \n"
            f"Gate status: **{rd_row['ctb_status']}** · Material ready: **{rd_row['material_ready_date']:%d %b %Y}** · "
            f"Gating factor: **{rd_row['gating_factor']}** · Rolled material cost: **{fmt_money(rd_row['material_cost'], cur)}**  \n"
            f"Material dates from: **{rd_row.get('material_source', 'ShopFloor MRP')}**"
        )
        ord_reqs = res.mrp.requirements[res.mrp.requirements["order_id"] == sel_ord].copy()
        if not ord_reqs.empty:
            ord_reqs["bom_level"] = ord_reqs["level"].map(lambda lv: "  " * (int(lv) - 1) + f"L{lv}")
            cols_r = [
                "bom_level", "parent_item", "item_id", "description", "item_type",
                "gross_qty", "covered_stock", "covered_po", "short_qty", "need_date", "ready_date", "status", "gating_source",
            ]
            show_table(ord_reqs[cols_r])

    m_sub0, m_sub1, m_sub2, m_sub3, m_sub4 = st.tabs(
        [
            f"Sub-Assembly Work Orders ({len(res.mrp.sub_work_orders)})",
            f"Shortages & Late Parts ({len(res.mrp.shortages)})",
            f"Long-Lead Radar ({len(res.mrp.long_lead_radar)})",
            f"PO Exception Messages ({len(res.mrp.po_exceptions)})",
            f"Suppliers ({len(res.mrp.supplier_summary)})",
        ]
    )
    with m_sub0:
        st.caption("Netted Make sub-assemblies generated from multi-level BOMs and finite-loaded onto shop work centres:")
        show_table(res.mrp.sub_work_orders)
    with m_sub1:
        show_table(res.mrp.shortages)
    with m_sub2:
        show_table(res.mrp.long_lead_radar)
    with m_sub3:
        show_table(res.mrp.po_exceptions)
    with m_sub4:
        show_table(res.mrp.supplier_summary)


def page_dispatch() -> None:
    """Dispatch lists: what to run next, by work centre and shift (printable)."""
    st.subheader("What to run next, by work centre and shift")
    dl_c1, dl_c2, dl_c3, dl_c4 = st.columns([1.2, 1.0, 1.0, 1.2])
    wc_choices = ["All Work Centres"] + [f"{r.wc_id} — {r.name}" for r in data.work_centers.itertuples()]
    sel_dl_wc = dl_c1.selectbox("Work centre", wc_choices)
    sel_dl_sh = dl_c2.multiselect("Shift", ["Day", "Afternoon", "Night"], default=list(g_shift))
    dl_days = dl_c3.slider("Dispatch window (days)", 3, 21, int(min(21, max(3, (G_END - pd.Timestamp(s.as_of_date)).days or 10))) if G_END > pd.Timestamp(s.as_of_date) else 10)
    dl_c4.download_button(
        "Dispatch sheets (PDF)",
        _dl(lambda: dispatch_list_pdf(res)),
        "shopfloor_dispatch_sheets.pdf",
        mime="application/pdf",
        key="dl_dispatch_tab",
        **_BT_KW,
    )

    dl_view = res.dispatch_list.copy()
    dl_view = dl_view[dl_view["date"] <= pd.Timestamp(s.as_of_date) + pd.Timedelta(days=dl_days)]
    if not sel_dl_wc.startswith("All"):
        dl_view = dl_view[dl_view["wc_id"] == sel_dl_wc.split(" — ")[0]]
    if sel_dl_sh:
        dl_view = dl_view[dl_view["shift"].isin(sel_dl_sh)]
    show_table(dl_view)


def page_enter_orders() -> None:
    """Enter orders: order intake with validation and in-app fixes."""
    order_promise_tab.render(
        data=data, scen=scen, res=res, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
        active=active_actions, cur=cur, section="intake",
    )


def page_promise() -> None:
    """Promise an order: ATP, then CTP with levers and their cost."""
    order_promise_tab.render(
        data=data, scen=scen, res=res, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
        active=active_actions, cur=cur, section="promise",
    )


def page_order_book() -> None:
    """Order book: open lines, at-risk lines and re-promise."""
    order_promise_tab.render(
        data=data, scen=scen, res=res, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
        active=active_actions, cur=cur, section="book",
    )


def page_confirmations() -> None:
    """Send confirmations: PDF and email draft per order."""
    order_promise_tab.render(
        data=data, scen=scen, res=res, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
        active=active_actions, cur=cur, section="confirm",
    )


def page_delivery_kpis() -> None:
    """Delivery KPIs: on time to promise and request, lead time, late causes."""
    order_promise_tab.render(
        data=data, scen=scen, res=res, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
        active=active_actions, cur=cur, section="kpis",
    )


def page_closeout() -> None:
    """Close out work orders: variance checks against the standard."""
    order_promise_tab.render(
        data=data, scen=scen, res=res, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
        active=active_actions, cur=cur, section="closeout",
    )


def page_sqdcc() -> None:
    """SQDCC board: today's Tier 1/2 board, shift execution by work centre, output by hour and attainment."""
    ops = res.shop_ops
    st.subheader(f"SQDCC board — {ops.today:%A %d %b %Y} ({s.shop_now_hour:.0f}:00)")
    sq_cols = st.columns(5)
    for idx, row in enumerate(ops.sqdcc_board.itertuples()):
        cls = "sqdcc-green" if row.status == "Green" else ("sqdcc-amber" if row.status == "Amber" else "sqdcc-red")
        sq_cols[idx].markdown(
            f"<div class='sqdcc-card {cls}'>"
            f"<div style='font-weight:700;font-size:0.95rem;color:{NAVY}'>{row.pillar} · {RAG_BADGE[row.status]}</div>"
            f"<div style='font-size:1.22rem;font-weight:700;margin:4px 0'>{row.actual}</div>"
            f"<div style='font-size:0.78rem;color:{MUTED}'>Target: {row.target}</div>"
            f"<div style='font-size:0.8rem;margin-top:6px'>{row.highlight}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    st.write("")
    st.markdown("#### Today's Shift Execution by Work Centre")
    show_table(ops.today_wc)

    ch1, ch2 = st.columns(2)
    with ch1:
        st.markdown("**Today's Cumulative Output by Hour**")
        if not ops.hourly_cum.empty:
            hr_tot = ops.hourly_cum.groupby("hour", as_index=False)[["planned_hours", "earned_hours"]].sum()
            hr_tot["cum_plan"] = hr_tot["planned_hours"].cumsum()
            hr_tot["cum_earn"] = hr_tot["earned_hours"].cumsum()
            fig_hr = go.Figure()
            fig_hr.add_scatter(x=hr_tot["hour"], y=hr_tot["cum_plan"], name="Planned (cum h)", line=dict(color=NAVY, dash="dash"))
            fig_hr.add_scatter(x=hr_tot["hour"], y=hr_tot["cum_earn"], name="Earned (cum h)", line=dict(color=BLUE, width=3))
            st.plotly_chart(_style_fig(fig_hr, 260), **_PL_KW)
    with ch2:
        st.markdown("**10-Day Attainment & Productivity (%)**")
        if not ops.daily_history.empty:
            fig_hi = go.Figure()
            fig_hi.add_scatter(x=ops.daily_history["date"], y=ops.daily_history["attainment_pct"], name="Attainment %", line=dict(color=BLUE, width=2.5))
            fig_hi.add_scatter(x=ops.daily_history["date"], y=ops.daily_history["productivity_pct"], name="Productivity %", line=dict(color=TEAL, width=2))
            fig_hi.add_hline(y=s.target_attainment_pct, line_dash="dot", line_color=GREEN)
            st.plotly_chart(_style_fig(fig_hi, 260), **_PL_KW)


def page_downtime() -> None:
    """Downtime & scrap: downtime Pareto, plant KPIs (when the data has a job log), first-pass yield and CAPAs."""
    ops = res.shop_ops
    st.markdown("**Unplanned Downtime Pareto (10 Days)**")
    if not ops.downtime_pareto.empty:
        fig_dt = go.Figure()
        fig_dt.add_bar(x=ops.downtime_pareto["wc_id"], y=ops.downtime_pareto["minutes"], name="Minutes", marker_color=ORANGE)
        fig_dt.add_scatter(x=ops.downtime_pareto["wc_id"], y=ops.downtime_pareto["cum_pct"], name="Cum %", yaxis="y2", line=dict(color=NAVY, width=2))
        fig_dt.update_layout(yaxis2=dict(overlaying="y", side="right", range=[0, 105], showgrid=False))
        st.plotly_chart(_style_fig(fig_dt, 260), **_PL_KW)

    st.markdown("#### Quality First-Pass Yield & Open CAPAs")
    show_table(ops.open_capas[["event_id", "date", "wc_id", "order_id", "defect_type", "capa_status", "capa_owner", "root_cause"]])
    if has_plant_data(data):
        plant_panel.render_plant_kpis(data)


def page_countermeasures() -> None:
    """Countermeasure log (Tier 2, kaizen countermeasures) and the action log, both kept in SQLite."""
    st.subheader("Countermeasures")
    st.caption("Tier 2 and kaizen countermeasures. Edits are saved at once.")
    cm_edit = st.data_editor(
        data.countermeasures,
        num_rows="dynamic",
        hide_index=True,
        key="cm_editor_widget",
        **_DF_KW,
    )
    if not cm_edit.equals(data.countermeasures):
        store.save_table(dkey, "countermeasures", cm_edit)
        st.rerun()
    st.subheader("Action log")
    act_edit = st.data_editor(
        data.actions,
        num_rows="dynamic",
        hide_index=True,
        key="actions_editor_widget",
        **_DF_KW,
    )
    if not act_edit.equals(data.actions):
        store.save_table(dkey, "actions", act_edit)
        st.rerun()


def page_alerts() -> None:
    """All alerts, filtered by severity and area; add the top ones to the action log."""
    st.subheader("Alerts")
    f1, f2, f3 = st.columns([1.0, 1.2, 1.2])
    sev_f = f1.multiselect("Severity", ["Critical", "Warning", "Info"], default=["Critical", "Warning", "Info"])
    area_opts = sorted(res.alerts["area"].unique()) if not res.alerts.empty else []
    area_f = f2.multiselect("Area", area_opts, default=[])

    al_view = res.alerts.copy()
    if sev_f:
        al_view = al_view[al_view["severity"].isin(sev_f)]
    if area_f:
        al_view = al_view[al_view["area"].isin(area_f)]

    if f3.button("Add top critical and warning alerts to the action log", **_BT_KW):
        cur_acts = data.actions.copy()
        existing_refs = set(zip(cur_acts["order_id"], cur_acts["area"], strict=False))
        new_rows = []
        nxt = len(cur_acts) + 1
        for a in al_view[al_view["severity"].isin(["Critical", "Warning"])].head(8).itertuples():
            if (a.reference, a.area) not in existing_refs:
                new_rows.append(
                    dict(
                        action_id=f"ACT-{nxt:02d}",
                        area=a.area,
                        order_id=a.reference,
                        action=a.suggested_action,
                        owner=a.owner,
                        due_date=a.due_date,
                        status="Open",
                        impact_note=a.message[:90],
                    )
                )
                nxt += 1
        if new_rows:
            merged_acts = normalize("actions", pd.concat([cur_acts, pd.DataFrame(new_rows)], ignore_index=True))
            store.save_table(dkey, "actions", merged_acts)
            st.rerun()

    show_table(al_view)


def page_kaizen() -> None:
    """Run Kaizen: events, portfolio and the A3."""
    kaizen_tab.render(data=data, scen=scen, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
                      active=active_actions, section="kaizen")


def page_time_study() -> None:
    """Time study: standard times that reach the routing through the workbench."""
    kaizen_tab.render(data=data, scen=scen, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
                      active=active_actions, section="time_study")


def page_line_balance() -> None:
    """Balance the line to takt, with the operator loading chart."""
    kaizen_tab.render(data=data, scen=scen, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
                      active=active_actions, section="line_balance")


def page_standard_work() -> None:
    """Standard work sheets, work instructions and combination sheets."""
    kaizen_tab.render(data=data, scen=scen, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
                      active=active_actions, section="standard_work")


def page_labour() -> None:
    """Labour standards: efficiency and utilization by work centre, shift and operator."""
    kaizen_tab.render(data=data, scen=scen, store=store, dkey=dkey, frozen_ops=frozen_ops_df, lock_fz=lock_fz,
                      active=active_actions, section="labour")


def page_skills() -> None:
    """Skills matrix (0-4) for the operators on the selected shifts."""
    smat = res.shop_ops.skills_matrix
    if not smat.empty:
        smat = smat[smat["shift"].isin(G_SHIFTS)]
        wc_cols = list(data.work_centers["wc_id"])
        z_vals = smat[wc_cols].values
        y_lbls = [f"{r.operator_id} {r.name} ({r.shift[0]})" for r in smat.itertuples()]
        fig_sk = px.imshow(
            z_vals,
            x=[f"{w} {data.wc_names().get(w, '')[:12]}" for w in wc_cols],
            y=y_lbls,
            text_auto=True,
            aspect="auto",
            color_continuous_scale=["#F8FAFC", "#FDE68A", "#93C5FD", "#34D399", "#059669"],
            zmin=0,
            zmax=4,
        )
        st.caption("0 = not trained · 1-2 = learning · 3 = independent (setup-qualified) · 4 = can train others. "
                   f"Shifts: {', '.join(G_SHIFTS)}.")
        st.plotly_chart(_style_fig(fig_sk, max(320, 60 + 19 * len(y_lbls))), **_PL_KW)
    else:
        st.caption("No skills matrix in this data.")


def page_training() -> None:
    """Cross-training plan: who to train where (level 1-2 to 3), ranked by impact."""
    tp = res.shop_ops.training_plan
    show_table(tp[tp["shift"].isin(G_SHIFTS)] if "shift" in tp.columns else tp)


def page_coverage() -> None:
    """Shift coverage: setup-qualified operators per machine and shift, and staffing against the minimum."""
    plant_panel.render_crew_coverage(data)
    st.subheader("Shift staffing vs minimum")
    sc = res.shop_ops.shift_coverage
    sc = sc[sc["shift"].isin(G_SHIFTS)] if "shift" in sc.columns else sc
    short = sc[sc["shortfall"] > 0] if "shortfall" in sc.columns else sc.iloc[0:0]
    if len(short):
        st.warning(f"{len(short)} work centre shift(s) below the minimum crew: "
                   + ", ".join(f"{r.wc_id} {r.shift.lower()} (−{r.shortfall})" for r in short.itertuples()) + ".")
    show_table(sc)


def page_erp() -> None:
    """ERP items to clear: overdue variance transactions."""
    show_table(res.shop_ops.erp_open)


def _money_page(section: str) -> None:
    money_tab.render(data=data, store=store, dkey=dkey, pages=PAGES, shifts=list(g_shift), section=section)


def page_pnl() -> None:
    """Plant P&L: actual vs flexed vs original budget, margin trend and a one-line summary."""
    _money_page("pnl")


def page_variance() -> None:
    """Variance analysis: waterfall from budget margin to actual margin, with drill-down."""
    _money_page("variance")


def page_cpu() -> None:
    """Cost per unit: conversion and total cost per unit by item family and work centre."""
    _money_page("cpu")


def page_budget() -> None:
    """Budget setup: budget by month and cost line (versions), volume what-if, rates and prices, import."""
    _money_page("budget")


def page_savings() -> None:
    """Improvement savings: verified and projected savings by source and cost line."""
    _money_page("savings")


def page_fix_data() -> None:
    """Fix data: correct the loaded tables in the app; the plan re-runs on the corrected data."""
    st.subheader("Fix the uploaded data")
    st.caption(
        "Pick a table, correct cells, add rows (last line) or delete rows (tick the row, then the bin), then **Apply**. "
        "The plan re-runs on the corrected data. Fixes last for this session: download the corrected workbook and use it "
        "as your source next time, or correct the ERP extract itself."
    )
    _by_table: dict[str, list] = {}
    for _iss in issues:
        _by_table.setdefault(_iss.table, []).append(_iss)

    def _fix_label(name: str) -> str:
        found = _by_table.get(name, [])
        e = sum(i.severity == "error" for i in found)
        w = len(found) - e
        mark = " ✏️" if name in st.session_state["sf_fixes"] else ""
        return f"{name}{mark}" + (f"  ·  {e} error(s)" if e else "") + (f"  ·  {w} warning(s)" if w else "")

    _tables = fixable_tables()
    _first_bad = next((n for n in _tables if any(i.severity == "error" for i in _by_table.get(n, []))), _tables[1])
    fx1, fx2 = st.columns([1.3, 2.0])
    _sel = fx1.selectbox("Table", _tables, index=_tables.index(_first_bad), format_func=_fix_label, key="fix_table")
    with fx2:
        _found = _by_table.get(_sel, [])
        if _found:
            for _iss in _found:
                (st.error if _iss.severity == "error" else st.warning)(_iss.message)
        else:
            st.success(f"No problems found in {_sel}.")

    _nonce = st.session_state.get("fix_nonce", 0)
    _frame = table_frame(data, _sel)
    # Dropdowns for columns that must match another table, so a typo cannot get in; plain dates without a time
    _items = sorted(data.items["item_id"].astype(str).unique())
    _wcs = sorted(data.work_centers["wc_id"].astype(str).unique())
    _fams = sorted(set(data.routings["product_family"].astype(str)))
    _sups = sorted(data.suppliers["supplier_id"].astype(str).unique())
    _ords = sorted(data.orders["order_id"].astype(str).unique())
    _ops = sorted(data.operators["operator_id"].astype(str).unique())
    _pick = {
        ("orders", "item_id"): _items, ("orders", "product_family"): _fams,
        ("bom", "parent_item"): _items, ("bom", "component_item"): _items,
        ("routings", "wc_id"): _wcs, ("items", "primary_supplier_id"): [""] + _sups,
        ("purchase_orders", "item_id"): _items, ("purchase_orders", "supplier_id"): _sups,
        ("purchase_orders", "order_id"): [""] + _ords, ("material_status", "order_id"): _ords,
        ("capacity_calendar", "wc_id"): ["ALL"] + _wcs, ("operators", "home_wc_id"): _wcs,
        ("skills", "operator_id"): _ops, ("skills", "wc_id"): _wcs,
        ("shift_log", "wc_id"): _wcs, ("hourly_output", "wc_id"): _wcs,
    }
    _cfg = {}
    for _c in _frame.columns:
        if (_sel, _c) in _pick:
            _cfg[_c] = st.column_config.SelectboxColumn(_c, options=_pick[(_sel, _c)])
        elif pd.api.types.is_datetime64_any_dtype(_frame[_c]):
            _cfg[_c] = st.column_config.DateColumn(_c, format="YYYY-MM-DD")
    _edited = st.data_editor(
        _frame,
        column_config=_cfg,
        num_rows="fixed" if _sel == "settings" else "dynamic",
        disabled=["setting", "description"] if _sel == "settings" else False,
        hide_index=True,
        **_BT_KW,
        key=f"fix_editor_{_sel}_{_nonce}",
    )
    b1, b2, b3, b4 = st.columns(4)
    if b1.button("Apply changes", type="primary", **_BT_KW):
        st.session_state["sf_fixes"][_sel] = _edited
        st.session_state["fix_nonce"] = _nonce + 1
        st.rerun()
    if b2.button("Undo this table", disabled=_sel not in st.session_state["sf_fixes"], **_BT_KW):
        st.session_state["sf_fixes"].pop(_sel, None)
        st.session_state["fix_nonce"] = _nonce + 1
        st.rerun()
    if b3.button("Undo all fixes", disabled=not st.session_state["sf_fixes"], **_BT_KW):
        st.session_state["sf_fixes"] = {}
        st.session_state["fix_nonce"] = _nonce + 1
        st.rerun()
    b4.download_button(
        "Download corrected workbook",
        _dl(lambda: workbook_bytes(data)),
        "shopfloor_input_corrected.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="dl_fixed_wb",
        **_BT_KW,
    )
    if st.session_state["sf_fixes"]:
        st.caption("Corrected this session: " + ", ".join(st.session_state["sf_fixes"]) + ".")


def page_exports() -> None:
    """Import & export: reports, workbooks, the FlowLine hand-off and the saved-state reset."""
    st.subheader("Exports")
    e1, e2, e3, e4, e5 = st.columns(5)
    e1.download_button(
        "Excel report",
        _dl(lambda: excel_report(res)),
        "shopfloor_schedule_report.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        **_BT_KW,
    )
    e2.download_button(
        "Schedule pack (PDF)",
        _dl(lambda: pdf_schedule_pack(res)),
        "shopfloor_schedule_pack.pdf",
        mime="application/pdf",
        **_BT_KW,
    )
    e3.download_button(
        "Dispatch sheets (PDF)",
        _dl(lambda: dispatch_list_pdf(res)),
        "shopfloor_dispatch_sheets.pdf",
        mime="application/pdf",
        **_BT_KW,
    )
    e4.download_button(
        "Tier 2 board (PDF)",
        _dl(lambda: tier_board_pdf(res)),
        "shopfloor_tier2_sqdcc.pdf",
        mime="application/pdf",
        **_BT_KW,
    )
    e5.download_button(
        "Power Query workbook",
        _dl(lambda: powerquery_workbook(res)),
        "shopfloor_powerquery_tables.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        **_BT_KW,
    )

    d1, d2, d3, d4 = st.columns(4)
    d1.download_button(
        "Input data workbook",
        _dl(lambda: workbook_bytes(data)),
        "shopfloor_input_data.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        **_BT_KW,
    )
    d2.download_button(
        "Blank template",
        template_bytes(),
        "shopfloor_template.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        **_BT_KW,
    )
    d3.download_button(
        "Dispatch list (CSV)",
        res.dispatch_list.to_csv(index=False).encode("utf-8"),
        "shift_dispatch_list.csv",
        mime="text/csv",
        **_BT_KW,
    )
    d4.download_button(
        "Alerts (CSV)",
        res.alerts.to_csv(index=False).encode("utf-8"),
        "shopfloor_alerts.csv",
        mime="text/csv",
        **_BT_KW,
    )
    st.subheader("Hand-off with FlowLine Materials Planner")
    if _ml.get("matched"):
        st.success(
            f"FlowLine material status (as of {_ml['flowline_as_of']:%d %b %Y}) gates {_ml['matched']} orders"
            + (f"; {len(_ml['unknown'])} FlowLine projects are not orders here" if _ml.get("unknown") else "")
            + ". Their release dates come from FlowLine, not from this app's MRP."
            if _ml.get("flowline_as_of") else f"FlowLine material status gates {_ml['matched']} orders."
        )
    else:
        st.caption(
            "No FlowLine material status loaded: release gates come from this app's own MRP. To use FlowLine's dates, "
            "upload FlowLine's material_status.csv with your data."
        )
    _ver = f"v{latest_vid}" if latest_vid is not None else ""
    st.download_button(
        "production_schedule.csv (for FlowLine)",
        production_schedule_csv(res, _ver),
        "production_schedule.csv",
        mime="text/csv",
        help="Scheduled start and finish per order, keyed by project_id. Upload it in FlowLine with its data so build "
        "starts, need dates and PO messages follow this finite-capacity plan. Publish a plan version first to stamp it.",
        **_BT_KW,
    )

    st.subheader("Saved state and data check")
    if st.button("Reset saved action log, countermeasures and pins to the data file"):
        store.reset_dataset_state(dkey)
        st.rerun()

    if issues:
        for iss in issues:
            if iss.severity == "error":
                st.error(f"**{iss.table}**: {iss.message}")
            else:
                st.warning(f"**{iss.table}**: {iss.message}")
    else:
        st.success("All 18 input tables passed strict schema, quantity, routing, and BOM cycle validation.")


_PAGE_FUNCS = {p.key: globals()[f"page_{p.key}"] for p in nav.PAGES}

current.run()
nav.related(PAGES, CURRENT)
