"""Money pages (Plant P&L & Budget): Plant P&L, Variance analysis, Cost per unit, Budget setup, Improvement savings.

The budget, rates, prices and savings log start from the loaded data and are then kept in SQLite per company (like the
action log), so budget versions and what-ifs made here survive a restart. Actual figures are read, never edited here.
"""

from __future__ import annotations

import hashlib
import inspect
from dataclasses import replace

import navigation as nav
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import ui_common as ui

from shopfloor import plant_pnl as pl
from shopfloor.models import normalize
from shopfloor.reports.pnl import pnl_pdf, variance_excel

TABLES = ("budget", "cost_rates", "selling_prices", "savings_log")
_W = {"width": "stretch"} if "width" in inspect.signature(st.button).parameters else {"use_container_width": True}
_WD = {"width": "stretch"} if "width" in inspect.signature(st.dataframe).parameters else {"use_container_width": True}
_WP = {"width": "stretch"} if "width" in inspect.signature(st.plotly_chart).parameters else {"use_container_width": True}

# Where each variance is worked on: (page, state to set, label); "{wc}" and "{shift}" are filled from the drill-down
DRILL = {
    "Labour efficiency": [("labour", {"kz_lab_wc": "{wc}", "kz_lab_sh": "{shift}"}, "Labour standards for {wc}"),
                          ("downtime", {"pk_dt_wc": "{wc}"}, "Downtime & scrap on {wc}")],
    "Labour rate": [("coverage", {}, "Shift coverage"), ("labour", {"kz_lab_wc": "{wc}"}, "Labour standards for {wc}")],
    "Material usage": [("downtime", {"pk_dt_wc": "{wc}"}, "Downtime & scrap (scrap by defect) on {wc}"),
                       ("countermeasures", {}, "Countermeasure log")],
    "Overtime": [("capacity", {"cap_wc": "{wc_label}"}, "Capacity load for {wc}"), ("coverage", {}, "Shift coverage")],
    "Sales volume": [("order_book", {"op_ob_r": True}, "Order book (late lines)"),
                     ("delivery_kpis", {"op_kpi_span": "Last 12 weeks"}, "Delivery KPIs")],
    "Selling price": [("order_book", {}, "Order book")],
    "Material price": [("release", {}, "Release jobs (supplier POs and expediting)")],
    "Fixed overhead spending": [("countermeasures", {}, "Countermeasure log")],
    "Product mix": [("order_book", {}, "Order book")],
}
DIM_LABEL = {"wc_id": "Work centre", "shift": "Shift", "product_family": "Item family"}


def _money(v: float, cur: str) -> str:
    return f"-{cur}{abs(v):,.0f}" if v < 0 else f"{cur}{v:,.0f}"


def _table(df: pd.DataFrame, digits: int = 2, **kw) -> None:
    if df is None or df.empty:
        st.caption("Nothing to show.")
        return
    d = df.copy()
    d.attrs = {}
    for c in d.columns:
        if pd.api.types.is_datetime64_any_dtype(d[c]):
            d[c] = d[c].dt.strftime("%Y-%m-%d").fillna("")
        elif pd.api.types.is_float_dtype(d[c]):
            d[c] = d[c].round(digits)
    st.dataframe(d, hide_index=True, **_WD, **kw)


def load(data, store, dkey: str):
    """The dataset with the budget, rates, prices and savings log as saved for this company."""
    t = {n: store.load_table(dkey, n, fallback=getattr(data, n)) for n in TABLES}
    return replace(data, **{n: normalize(n, df) for n, df in t.items()})


def _fingerprint(d, dkey: str) -> str:
    h = hashlib.sha1(dkey.encode())
    for n in (*TABLES, "actual_costs", "labour_log", "order_lines"):
        df = getattr(d, n)
        h.update(str(len(df)).encode())
        if len(df):
            h.update(pd.util.hash_pandas_object(df, index=False).values.tobytes())
    h.update(str(d.settings.as_of_date).encode())
    return h.hexdigest()


@st.cache_resource(show_spinner=False, max_entries=8)
def _pnl_cached(fp: str, version: str | None, _d) -> pl.PlantPnL:
    return pl.PlantPnL(_d, version)


def pnl(d, dkey: str, version: str | None = None) -> pl.PlantPnL:
    return _pnl_cached(_fingerprint(d, dkey), version, d)


def _version() -> str | None:
    return st.session_state.get("pnl_version")


def _month_picker(pp: pl.PlantPnL, key: str) -> pd.Timestamp:
    months = pp.closed_months
    ss = st.session_state
    cur = ss.get("pnl_month")
    idx = months.index(cur) if cur in months else len(months) - 1
    m = st.selectbox("Month", months, index=idx, key=key, format_func=lambda x: f"{x:%B %Y}")
    ss["pnl_month"] = m
    return m


def _not_ready(d) -> bool:
    if d.budget.empty or (d.actual_costs.empty and d.labour_log.empty):
        st.info("Plant P&L needs a budget (table budget) and month-end figures (table actual_costs, or the labour log and "
                "shipped order lines for the months they cover), plus cost rates and selling prices. The two sample "
                "companies have 12 months of fictional figures: pick one under Sample company in the sidebar.")
        return True
    return False


# --------------------------------------------------------------------------- Home card
def home_summary(*, data, store, dkey: str) -> dict:
    d = load(data, store, dkey)
    if d.budget.empty:
        return {}
    pp = pnl(d, dkey, _version())
    if not pp.ready:
        return {}
    months = pp.closed_months
    p = pp.month(months[-1])
    prev = pp.month(months[-2]) if len(months) > 1 else None
    worst = p.variances[p.variances["amount"] < 0].sort_values("amount").head(2)
    w = [(r.variance, r.amount, pl.worst_wc(pp, p.month, r.variance)) for r in worst.itertuples()]
    cap = pl.capacity_check(d, _version(), 4)
    over = cap[cap["load_pct"] > 100] if len(cap) else cap
    return dict(month=p.month, margin_pct=p.margin_pct, budget_pct=p.budget_margin_pct, gap=p.margin_pct - p.budget_margin_pct,
                prev_gap=(prev.margin_pct - prev.budget_margin_pct) if prev else None, worst=w,
                capacity=[(r.month, r.load_pct) for r in over.itertuples()], cur=d.settings.currency,
                trend=pp.trend()[["month", "margin_pct", "budget_margin_pct"]])


# --------------------------------------------------------------------------- pages
def render(*, data, store, dkey: str, pages: dict, shifts: list[str], section: str) -> None:
    d = load(data, store, dkey)
    if section == "budget":
        _budget_setup(d, data, store, dkey)
        return
    if _not_ready(d):
        return
    pp = pnl(d, dkey, _version())
    if not pp.ready:
        st.info("No closed month has both actual revenue and a budget yet.")
        return
    cur = d.settings.currency
    if section == "pnl":
        _plant_pnl(pp, cur)
    elif section == "variance":
        _variance(pp, cur, shifts)
    elif section == "cpu":
        _cost_per_unit(pp, cur)
    elif section == "savings":
        _savings(pp, d, store, dkey, cur)
    else:
        raise ValueError(f"unknown Money section {section!r}")


def _plant_pnl(pp: pl.PlantPnL, cur: str) -> None:
    c0, c1 = st.columns([1, 3])
    with c0:
        m = _month_picker(pp, "pnl_m_pnl")
    c1.caption(f"Budget version in force: **{pp.version}** (change it in Budget setup). Flexed budget = variable lines x "
               "actual volume / budget volume; fixed lines stay at budget. Favourable variances are positive.")
    p = pp.month(m)
    L = p.lines.set_index("line")
    k = st.columns(4)
    k[0].metric("Revenue", _money(L.loc["revenue", "actual"], cur), _money(L.loc["revenue", "var_budget"], cur) + " vs budget")
    k[1].metric("Gross margin", _money(p.actual_margin, cur), _money(p.actual_margin - p.budget_margin, cur) + " vs budget")
    k[2].metric("Margin %", f"{p.margin_pct:.1f}%", f"{p.margin_pct - p.budget_margin_pct:+.1f} pts vs {p.budget_margin_pct:.1f}%")
    k[3].metric("Volume", f"{p.units_actual:,.0f}", f"{(p.units_actual / p.units_budget - 1) * 100 if p.units_budget else 0:+.1f}% vs budget")
    by = {v: w for v in ("Labour efficiency", "Material usage", "Labour rate", "Overtime") if (w := pl.worst_wc(pp, m, v))}
    gap = p.margin_pct - p.budget_margin_pct
    (st.success if gap >= 0 else st.warning)(pl.summary_line(p, by_wc=by, currency=cur))

    left, right = st.columns([1.25, 1])
    with left:
        t = p.lines[["label", "behaviour", "actual", "flexed", "budget", "var_flex", "var_budget"]].rename(columns={
            "label": "Line", "behaviour": "Behaviour", "actual": "Actual", "flexed": "Flexed budget", "budget": "Original budget",
            "var_flex": "Variance vs flexed", "var_budget": "Variance vs budget"})

        def colour(v):
            return f"color: {ui.GREEN}" if v > 0.5 else (f"color: {ui.RED}" if v < -0.5 else "")

        sty = t.style.format({c: (lambda v: _money(v, cur)) for c in t.columns[2:]}).map(colour, subset=["Variance vs flexed", "Variance vs budget"])
        st.dataframe(sty, hide_index=True, **_WD, height=38 + 35 * len(t))
    with right:
        tr = pp.trend(12)
        fig = go.Figure()
        fig.add_scatter(x=tr["month"], y=tr["budget_margin_pct"], name="Budget", mode="lines+markers",
                        line=dict(color=ui.INK2, dash="dash"))
        fig.add_scatter(x=tr["month"], y=tr["margin_pct"], name="Actual", mode="lines+markers", line=dict(color=ui.NAVY, width=2.5),
                        marker=dict(size=9, color=[ui.GREEN if a >= b else ui.RED for a, b in
                                                   zip(tr["margin_pct"], tr["budget_margin_pct"], strict=False)]))
        fig.update_yaxes(title="Gross margin %", ticksuffix="%")
        fig = ui.style_fig(fig, 340, title=dict(text="Gross margin, last 12 months", y=0.98))
        fig.update_layout(legend=dict(orientation="h", y=-0.15, x=0), margin=dict(t=40))
        st.plotly_chart(fig, **_WP)
        st.caption("Dots: green = at or above budget, red = below.")

    e1, e2, _ = st.columns([1, 1, 2])
    e1.download_button("One-page P&L (PDF)", lambda: pnl_pdf(pp, m, cur), f"plant_pnl_{m:%Y_%m}.pdf", mime="application/pdf",
                       key="pnl_pdf", **_W)
    e2.download_button("Variance table (Excel)", lambda: variance_excel(pp, m, cur), f"plant_variances_{m:%Y_%m}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="pnl_xlsx", **_W)
    with st.expander("Where the actual figures come from"):
        src = pp.ac[pp.ac["month"] == m].groupby(["cost_line", "source"], as_index=False)["amount"].sum()
        _table(src.rename(columns={"cost_line": "Line", "source": "Source", "amount": "Amount"}))
        st.caption("App data = derived from the order lines, labour log, shift log and job log for months they fully cover. "
                   "Month-end close = table actual_costs, which wins when it holds the line for the month.")


def _waterfall(p: pl.MonthPnL, cur: str) -> go.Figure:
    v = p.variances[p.variances["amount"].abs() >= 0.5]
    x = ["Budget margin", *v["variance"], "Actual margin"]
    y = [p.budget_margin, *v["amount"], p.actual_margin]
    fig = go.Figure(go.Waterfall(x=x, y=y, measure=["absolute", *["relative"] * len(v), "total"],
                                 text=[_money(a, cur) for a in y], textposition="outside",
                                 increasing=dict(marker=dict(color=ui.GREEN)), decreasing=dict(marker=dict(color=ui.RED)),
                                 totals=dict(marker=dict(color=ui.NAVY)), connector=dict(line=dict(color=ui.GRID))))
    lo = min(p.budget_margin, p.actual_margin) - abs(v["amount"]).sum() * 0.6
    fig.update_yaxes(range=[max(0, lo), max(p.budget_margin, p.actual_margin) + abs(v["amount"]).sum() * 0.6], title=f"Margin ({cur})")
    return ui.style_fig(fig, 420, showlegend=False)


def _variance(pp: pl.PlantPnL, cur: str, shifts: list[str]) -> None:
    c0, c1 = st.columns([1, 3])
    with c0:
        m = _month_picker(pp, "pnl_m_var")
    p = pp.month(m)
    c1.caption(f"From budget margin {_money(p.budget_margin, cur)} to actual margin {_money(p.actual_margin, cur)}: one bar "
               "per variance, favourable green. Click a bar (or pick it below) to see where it comes from.")
    ev = st.plotly_chart(_waterfall(p, cur), on_select="rerun", selection_mode="points", key="pnl_wf", **_WP)
    vs = [x for x in pl.VARIANCE_ORDER if abs(float(p.variances.set_index("variance").loc[x, "amount"])) >= 0.5]
    picked = None
    try:
        pts = ev.selection.points if ev else []
        if pts and pts[0].get("x") in vs:
            picked = pts[0]["x"]
    except AttributeError:
        pass
    ss = st.session_state
    if picked:
        ss["pnl_var"] = picked
    if ss.get("pnl_var") not in vs:
        worst = p.variances[p.variances["variance"].isin(vs)].sort_values("amount")
        ss["pnl_var"] = worst.iloc[0]["variance"] if len(worst) else vs[0]
    var = st.selectbox("Drill into", vs, key="pnl_var",
                       format_func=lambda x: f"{x}  ({_money(float(p.variances.set_index('variance').loc[x, 'amount']), cur)})")
    row = p.variances.set_index("variance").loc[var]
    st.markdown(f"**{var}: {_money(float(row['amount']), cur)}** · usually caused by {row['cause']}.")
    dims = [x for x, ok in (("wc_id", var in pl.BY_WC), ("shift", var in pl.BY_SHIFT), ("product_family", var in pl.BY_FAMILY)) if ok]
    wc, sh = "", ""
    if dims:
        dim = st.radio("Split by", dims, horizontal=True, format_func=lambda x: DIM_LABEL[x], key="pnl_dim")
        b = pp.variance_by(m, var, dim)
        if dim == "shift" and shifts:
            b = b[b["shift"].isin(shifts)]
            st.caption(f"Shifts: {', '.join(shifts)} (sidebar filter).")
        if "labour_hours" in b.columns:
            b = b[b["labour_hours"] > 0]
        b = b.sort_values("amount")
        left, right = st.columns([1, 1.2])
        with left:
            fig = go.Figure(go.Bar(x=b["amount"], y=b[dim].astype(str), orientation="h",
                                   marker_color=[ui.GREEN if a >= 0 else ui.RED for a in b["amount"]],
                                   text=[_money(a, cur) for a in b["amount"]], textposition="auto"))
            fig.update_yaxes(autorange="reversed")
            st.plotly_chart(ui.style_fig(fig, max(220, 60 + 34 * len(b)), showlegend=False), **_WP)
        with right:
            _table(b.rename(columns={dim: DIM_LABEL[dim], "amount": f"Variance ({cur})", "labour_hours": "Hours paid",
                                     "earned_hours": "Earned hours", "efficiency_pct": "Efficiency %", "scrap_value": "Scrap at standard",
                                     "allowance": "Scrap allowance", "overtime_hours": "Overtime hours",
                                     "overtime_premium": "Overtime premium", "volume_units": "Units", "revenue": "Revenue",
                                     "price_per_unit": "Price per unit"}), digits=2)
        if len(b) and b["amount"].iloc[0] < 0:
            if dim == "wc_id":
                wc = str(b.iloc[0]["wc_id"])
            if dim == "shift":
                sh = str(b.iloc[0]["shift"])
        if var in pl.BY_WC and not wc:
            wc = pl.worst_wc(pp, m, var) or ""
        if var in pl.BY_SHIFT and not sh:
            bs = pp.variance_by(m, var, "shift")
            if len(bs) and bs["amount"].min() < 0:
                sh = str(bs.sort_values("amount").iloc[0]["shift"])
    links = DRILL.get(var, [])
    if links:
        st.markdown("**Open the page that explains it**")
        cols = st.columns(len(links) + 1)
        names = pp.data.wc_names()
        for i, (page, state, label) in enumerate(links):
            fill = {"wc": wc, "shift": sh, "wc_label": f"{wc} — {names.get(wc, '')}" if wc else ""}
            st_ = {k: (v.format(**fill) if isinstance(v, str) else v) for k, v in state.items()}
            st_ = {k: v for k, v in st_.items() if v != ""}
            lab = label.format(**fill).replace(" for ", " ").replace(" on ", " ") if not wc else label.format(**fill)
            if cols[i].button(lab, key=f"pnl_go_{i}", icon=nav.PAGE[page].icon, **_W):
                nav.go(page, **st_)

    with st.expander("All variances this month"):
        _table(p.variances.rename(columns={"variance": "Variance", "amount": f"Amount ({cur})", "cost_line": "Line",
                                           "cause": "Usually caused by"}), digits=0)
        st.caption(f"Check: budget margin {_money(p.budget_margin, cur)} + variances {_money(float(p.variances['amount'].sum()), cur)} "
                   f"= actual margin {_money(p.actual_margin, cur)}.")


def _cost_per_unit(pp: pl.PlantPnL, cur: str) -> None:
    c0, c1 = st.columns([1, 3])
    with c0:
        m = _month_picker(pp, "pnl_m_cpu")
    c1.caption("Conversion cost = direct labour + overtime premium + machine overhead (maintenance and utilities). Per work "
               "centre it is spread over earned hours; an item family's conversion cost per unit adds up its standard hours "
               "at each work centre. Total cost per unit adds material at the month's actual price.")
    c = pp.cost_per_unit(m)
    fam = c["by_family"].copy()
    fam["vs_standard_pct"] = np.where(fam["std_total"] > 0, (fam["total"] / fam["std_total"] - 1) * 100, np.nan)
    st.subheader("Cost per unit by item family")
    _table(fam.rename(columns={"product_family": "Item family", "units": "Units", "std_material": "Std material",
                               "material": "Material (actual price)", "conversion": "Conversion", "std_conversion": "Std conversion",
                               "total": "Total", "std_total": "Std total", "vs_standard_pct": "vs standard %"}), digits=4)
    left, right = st.columns([1, 1])
    with left:
        st.subheader("Conversion cost by work centre")
        wc = c["by_wc"].rename(columns={"wc_id": "Work centre", "earned_hours": "Earned hours", "labour_cost": "Labour",
                                        "overtime_premium": "Overtime premium", "machine_overhead": "Machine overhead",
                                        "conversion": "Conversion", "per_earned_hour": "Per earned hour",
                                        "std_per_hour": "Standard per hour"})
        _table(wc.round(2))
    with right:
        rows = []
        for mm in pp.closed_months[-12:]:
            f = pp.cost_per_unit(mm, with_top=False)["by_family"]
            for r in f.itertuples():
                rows.append(dict(month=mm, family=r.product_family, conversion=r.conversion))
        tr = pd.DataFrame(rows)
        fig = go.Figure()
        for fam_, g in tr.groupby("family"):
            fig.add_scatter(x=g["month"], y=g["conversion"], mode="lines+markers", name=fam_)
        fig.update_yaxes(title=f"Conversion cost per unit ({cur})")
        st.plotly_chart(ui.style_fig(fig, 320, title="Conversion cost per unit, by family"), **_WP)
    top = c["top_items"]
    since = top.attrs.get("since")
    st.subheader("Top 10 items by cost increase" + (f" since {since:%B %Y}" if since is not None else ""))
    st.caption("Items take their family's conversion cost per unit and their own standard material at the month's price.")
    _table(top.rename(columns={"item_id": "Item", "description": "Description", "product_family": "Family",
                               "cost_then": "Cost then", "cost_now": "Cost now", "increase": "Increase",
                               "increase_pct": "Increase %"}), digits=4)


def _budget_setup(d, data, store, dkey: str) -> None:
    ss = st.session_state
    b = d.budget
    versions = pl.budget_versions(b)
    if not versions:
        st.info("No budget yet. Import one below (columns version, month, cost_line, amount, behaviour).")
    in_force = versions[-1] if versions else None
    if versions:
        if ss.get("pnl_version") not in versions:
            ss["pnl_version"] = in_force
        c1, c2 = st.columns([2, 2])
        ss["pnl_version"] = c1.selectbox(
            "Budget version the Money pages use", versions, index=versions.index(ss["pnl_version"]),
            key=f"pnl_ver_w_{ss.get('pnl_ver_nonce', 0)}",
            help="The last version in the table is the one in force; you can look at another one here.")
        if ss["pnl_version"] != in_force and c2.button("Make this version the one in force", key="pnl_make_force"):
            nb = pd.concat([b[b["version"] != ss["pnl_version"]], b[b["version"] == ss["pnl_version"]]], ignore_index=True)
            store.save_table(dkey, "budget", nb)
            st.rerun()
        c2.caption(f"In force: **{in_force}** · {len(versions)} version(s) kept.")
    tabs = st.tabs(["Budget by month", "What-if: volume", "Rates and prices", "Import"])
    with tabs[0]:
        if versions:
            v = ss["pnl_version"]
            bv = pl.budget_in_force(b, v)
            wide = bv.pivot_table(index="month", columns="cost_line", values="amount", aggfunc="sum").reindex(
                columns=["volume_units", *pl.PNL_LINES]).fillna(0.0).reset_index()
            st.caption("Edit amounts, then save as a new version: earlier versions are kept.")
            ed = st.data_editor(wide, hide_index=True, key=f"pnl_bud_ed_{v}", disabled=["month"],
                                column_config={"month": st.column_config.DateColumn("Month", format="MMM YYYY"),
                                               **{c: st.column_config.NumberColumn(pl.LINE_LABEL.get(c, c), format="%.0f")
                                                  for c in wide.columns if c != "month"}}, **_WD)
            beh = {ln: bv.loc[bv["cost_line"] == ln, "behaviour"].iloc[0] if (bv["cost_line"] == ln).any() else pl.DEFAULT_BEHAVIOUR[ln]
                   for ln in pl.PNL_LINES}
            st.markdown("**Fixed or variable**")
            bcols = st.columns(len(pl.COST_LINES))
            new_beh = {"revenue": "variable"}
            for i, ln in enumerate(pl.COST_LINES):
                new_beh[ln] = bcols[i].selectbox(pl.LINE_LABEL[ln], ["variable", "fixed"], index=0 if beh[ln] == "variable" else 1,
                                                 key=f"pnl_beh_{v}_{ln}")
            n1, n2 = st.columns([2, 1])
            label = n1.text_input("New version label", value=f"Budget v{len(versions) + 1}", key="pnl_new_label")
            if n2.button("Save as new version", type="primary", key="pnl_save_ver", disabled=not label.strip() or label.strip() in versions, **_W):
                long = ed.melt(id_vars="month", var_name="cost_line", value_name="amount")
                long["version"] = label.strip()
                long["behaviour"] = long["cost_line"].map(new_beh).fillna("")
                long["notes"] = f"Edited from {v}"
                store.save_table(dkey, "budget", normalize("budget", pd.concat([b, long], ignore_index=True)))
                ss["pnl_version"] = label.strip()
                ss["pnl_ver_nonce"] = ss.get("pnl_ver_nonce", 0) + 1
                st.toast(f"Saved {label.strip()}; it is now the version in force.")
                st.rerun()
            fixed = sum(float(bv.loc[(bv["cost_line"] == ln), "amount"].sum()) for ln in pl.COST_LINES if beh[ln] == "fixed")
            tot = sum(float(bv.loc[(bv["cost_line"] == ln), "amount"].sum()) for ln in pl.COST_LINES)
            st.caption(f"Costs in this version: {100 - fixed / tot * 100:.0f}% variable, {fixed / tot * 100:.0f}% fixed." if tot else "")
    with tabs[1]:
        if versions:
            months = sorted(pl.budget_in_force(b, ss["pnl_version"])["month"].unique())
            as_of = pl.month_start(d.settings.as_of_date)
            nxt = [x for x in months if x > as_of][:3]
            st.caption("Raise (or cut) volume for some months: variable lines scale with it, and labour hours above the "
                       "regular crew capacity become overtime at the overtime premium.")
            w1, w2 = st.columns([2, 1])
            pick = w1.multiselect("Months", months, default=nxt, key="pnl_wi_months", format_func=lambda x: f"{x:%b %Y}")
            pct = w2.slider("Volume change (%)", -30, 30, 15, 1, key="pnl_wi_pct")
            label = f"{ss['pnl_version']} · volume {pct:+d}% {pick[0]:%b}–{pick[-1]:%b %Y}" if pick else ""
            if st.button("Create this version and use it", type="primary", key="pnl_wi_go", disabled=not pick or label in versions):
                nb = pl.raise_volume(d, ss["pnl_version"], pick, float(pct), label)
                store.save_table(dkey, "budget", nb)
                ss["pnl_version"] = label
                ss["pnl_ver_nonce"] = ss.get("pnl_ver_nonce", 0) + 1
                st.toast(f"Created {label}.")
                st.rerun()
            st.markdown("**Budget labour hours vs regular crew capacity**")
            cap = pl.capacity_check(d, ss["pnl_version"], 6)
            over = cap[cap["load_pct"] > 100]
            if len(over):
                st.warning("The budget needs more than the regular crews in " + ", ".join(f"{r.month:%b %Y} ({r.load_pct:.0f}%)" for r in over.itertuples())
                           + ": the overtime line carries the difference. Check Capacity load and Shift coverage.")
            _table(cap.rename(columns={"month": "Month", "budget_hours": "Budget hours", "crew_hours": "Regular crew hours",
                                       "load_pct": "Load %"}), digits=1)
    with tabs[2]:
        st.caption("Standard rates and selling prices. Edits are saved for this company and apply to every month from the "
                   "rate's effective date.")
        r = st.data_editor(d.cost_rates, num_rows="dynamic", hide_index=True, key="pnl_rates_ed", **_WD)
        if st.button("Save rates", key="pnl_rates_save"):
            store.save_table(dkey, "cost_rates", normalize("cost_rates", r))
            st.rerun()
        p_ = st.data_editor(d.selling_prices, num_rows="dynamic", hide_index=True, key="pnl_prices_ed", **_WD)
        if st.button("Save prices", key="pnl_prices_save"):
            store.save_table(dkey, "selling_prices", normalize("selling_prices", p_))
            st.rerun()
    with tabs[3]:
        st.caption("Upload a budget as CSV in the table layout (version, month, cost_line, amount, behaviour, notes). "
                   "It is added as a new version and put in force.")
        up = st.file_uploader("Budget CSV", type=["csv"], key="pnl_import")
        if up is not None and st.button("Add this budget", key="pnl_import_go"):
            nb = normalize("budget", pd.read_csv(up))
            store.save_table(dkey, "budget", normalize("budget", pd.concat([b, nb], ignore_index=True)))
            ss["pnl_version"] = pl.budget_versions(nb)[-1] if len(nb) else ss.get("pnl_version")
            ss["pnl_ver_nonce"] = ss.get("pnl_ver_nonce", 0) + 1
            st.rerun()
        if versions:
            st.download_button("Download the budget (CSV)", b.to_csv(index=False).encode("utf-8"), "budget.csv", key="pnl_bud_dl")
        if st.button("Reset budget, rates, prices and savings to the data file", key="pnl_reset"):
            for n in TABLES:
                store.save_table(dkey, n, getattr(data, n))
            ss.pop("pnl_version", None)
            ss["pnl_ver_nonce"] = ss.get("pnl_ver_nonce", 0) + 1
            st.rerun()


def _savings(pp: pl.PlantPnL, d, store, dkey: str, cur: str) -> None:
    c0, c1 = st.columns([1, 3])
    with c0:
        m = _month_picker(pp, "pnl_m_sav")
    c1.caption("Each improvement's monthly value on the cost line it affects. Only verified savings (seen in the month-end "
               "figures) count toward explaining favourable variances; the others are projections.")
    sv = pp.savings(m)
    k = st.columns(4)
    ver = sv[sv["verified"]]
    k[0].metric("Verified this month", _money(float(ver["this_month"].sum()), cur))
    k[1].metric("Verified, year to date", _money(float(ver["year_to_date"].sum()), cur))
    k[2].metric("Projected (not verified)", _money(float(sv.loc[~sv["verified"], "monthly_saving"].sum()), cur) + "/month")
    ex = pp.explained_share(m)
    fav = float(ex["favourable"].sum())
    k[3].metric("Favourable variance explained", f"{min(float(ex['verified_savings'].sum()) / fav, 1) * 100:.0f}%" if fav else "–",
                help="Verified savings this month ÷ favourable variance where it arises (by work centre for labour, scrap and overtime)")
    show = sv.copy()
    show["status"] = np.where(show["verified"], "Verified", np.where(show["start_month"] > m, "Projected", "Not seen yet"))
    _table(show[["savings_id", "source_type", "source_id", "description", "cost_line", "wc_id", "monthly_saving", "start_month",
                 "status", "this_month", "year_to_date", "notes"]].rename(columns={
                     "savings_id": "ID", "source_type": "Source", "source_id": "Ref", "description": "Improvement",
                     "cost_line": "Cost line", "wc_id": "Work centre", "monthly_saving": "Per month", "start_month": "From",
                     "status": "Status", "this_month": "This month", "year_to_date": "Year to date", "notes": "Notes"}))
    left, right = st.columns(2)
    with left:
        g = ver.groupby("source_type", as_index=False)["year_to_date"].sum()
        if len(g):
            fig = go.Figure(go.Bar(x=g["source_type"], y=g["year_to_date"], marker_color=ui.GREEN, text=[_money(v, cur) for v in g["year_to_date"]],
                                   textposition="outside"))
            st.plotly_chart(ui.style_fig(fig, 280, title="Verified savings, year to date, by source", showlegend=False), **_WP)
    with right:
        _table(ex.rename(columns={"label": "Cost line", "favourable": f"Favourable variance ({cur})",
                                  "verified_savings": f"Verified savings ({cur})", "explained_pct": "Explained %"}).drop(columns=["line"]), digits=1)
    with st.expander("Edit the savings log"):
        ed = st.data_editor(d.savings_log, num_rows="dynamic", hide_index=True, key="pnl_sv_ed", **_WD)
        if st.button("Save the savings log", key="pnl_sv_save"):
            store.save_table(dkey, "savings_log", normalize("savings_log", ed))
            st.rerun()
