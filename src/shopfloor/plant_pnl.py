"""Plant P&L & Budget: a monthly plant P&L against a budget flexed to actual volume, with every variance explained.

Inputs (all figures in the sample data are fictional):

* ``budget``: month x cost line, with a version label and a fixed / variable behaviour per line;
* ``cost_rates``: standard material cost per unit, standard hours per unit (by family and work centre), labour and
  overtime rates per hour, machine overhead per hour, scrap allowance;
* ``selling_prices``: list (or customer) price per item;
* ``actual_costs``: the month-end close, by cost line (and work centre, family or shift where it matters);
* ``savings_log``: improvements and the cost line their saving lands on.

Actual quantities (units shipped, labour hours, earned hours, overtime, scrap, downtime) come from the data the app
already holds (order lines, labour log, shift log, job log) for every month those logs fully cover; ``actual_costs``
fills the months before the logs start and the money lines the logs do not hold (material bought, maintenance,
utilities, indirect labour, other overhead). A line given in ``actual_costs`` for a month is the books of record and is
used as given.

The P&L
-------
Plant lines: revenue; material; direct labour (straight time); overtime premium; maintenance; utilities; indirect
labour; other overhead; gross margin. Variable lines flex with volume, fixed lines stay at budget::

    flexed budget (variable line) = budget line x actual volume / budget volume

Variances (favourable positive) and why they add up exactly to actual margin - budget margin:

* Sales volume = flexed margin - budget margin = (actual units - budget units) x budget contribution per unit
* Selling price = actual revenue - revenue at list price for the units sold (selling_prices)
* Product mix = (revenue at list price - flexed revenue) + (flexed material - standard material for the actual
  output) + (flexed direct labour - earned hours x standard rate): the budget's average unit vs the mix actually made
* Material usage = standard material for the output - standard value of material used (scrap above the allowance)
* Material price = standard value of material used - actual material cost
* Labour efficiency = (earned hours - actual hours) x standard rate
* Labour rate = actual hours x standard rate - actual labour cost
* Overtime = flexed overtime premium - actual overtime premium
* Fixed (or variable) overhead spending = flexed - actual, for each overhead line

Revenue, material, labour and overtime parts each telescope to (actual - flexed) of their line, so the sum is
(flexed margin - budget margin) + (actual revenue - flexed revenue) + sum of (flexed cost - actual cost)
= actual margin - budget margin.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

import numpy as np
import pandas as pd

from shopfloor.models import Dataset, normalize

COST_LINES = ("material", "direct_labour", "overtime_premium", "maintenance", "utilities", "indirect_labour", "other_overhead")
PNL_LINES = ("revenue", *COST_LINES)
OVERHEAD_LINES = ("maintenance", "utilities", "indirect_labour", "other_overhead")
LINE_LABEL = {
    "volume_units": "Volume (units)", "revenue": "Revenue", "material": "Material", "direct_labour": "Direct labour",
    "overtime_premium": "Overtime premium", "maintenance": "Maintenance", "utilities": "Utilities",
    "indirect_labour": "Indirect labour", "other_overhead": "Other overhead", "gross_margin": "Gross margin",
    "margin_pct": "Margin %",
}
DEFAULT_BEHAVIOUR = {"revenue": "variable", "material": "variable", "direct_labour": "variable", "overtime_premium": "variable",
                     "maintenance": "fixed", "utilities": "fixed", "indirect_labour": "fixed", "other_overhead": "fixed"}
# actual_costs money line for each P&L line (labour is booked as labour_cost)
ACTUAL_LINE = {"revenue": "revenue", "material": "material", "direct_labour": "labour_cost", "overtime_premium": "overtime_premium",
               "maintenance": "maintenance", "utilities": "utilities", "indirect_labour": "indirect_labour",
               "other_overhead": "other_overhead"}
DRIVERS = ("volume_units", "labour_hours", "earned_hours", "overtime_hours", "scrap_value", "scrap_units", "downtime_min")

VARIANCE_ORDER = ("Sales volume", "Selling price", "Product mix", "Material price", "Material usage", "Labour rate",
                  "Labour efficiency", "Overtime", "Variable overhead spending", "Fixed overhead spending")
VARIANCE_CAUSE = {
    "Sales volume": "demand, capacity, downtime", "Selling price": "price realization, discounts",
    "Product mix": "mix of families made vs the budget's average unit", "Material price": "supplier pricing, expediting",
    "Material usage": "scrap, overfill, poor yields", "Labour rate": "overtime, premium staffing",
    "Labour efficiency": "downtime, setups, training gaps", "Overtime": "schedule misses, absenteeism",
    "Variable overhead spending": "usage of variable overheads", "Fixed overhead spending": "maintenance, utilities",
}
VARIANCE_LINE = {"Sales volume": "volume_units", "Selling price": "revenue", "Product mix": "", "Material price": "material",
                 "Material usage": "material", "Labour rate": "direct_labour", "Labour efficiency": "direct_labour",
                 "Overtime": "overtime_premium", "Variable overhead spending": "", "Fixed overhead spending": ""}
# Variances that can be split by work centre (and shift, for labour)
BY_WC = ("Material usage", "Labour rate", "Labour efficiency", "Overtime")
BY_SHIFT = ("Labour rate", "Labour efficiency", "Overtime")
BY_FAMILY = ("Sales volume", "Selling price")


def month_start(d) -> pd.Timestamp:
    t = pd.Timestamp(d)
    return pd.Timestamp(t.year, t.month, 1)


def _months_between(a: pd.Timestamp, b: pd.Timestamp) -> list[pd.Timestamp]:
    return list(pd.date_range(month_start(a), month_start(b), freq="MS"))


# --------------------------------------------------------------------------- rates
def _effective(df: pd.DataFrame, on: pd.Timestamp) -> pd.DataFrame:
    """Rows in force on ``on``: per key, the latest effective_date not after it (no date = always)."""
    d = df.copy()
    eff = d["effective_date"].fillna(pd.Timestamp("1900-01-01"))
    d = d[eff <= on].assign(_eff=eff[eff <= on])
    return d


def rate(data: Dataset, rate_type: str, on, *, wc_id: str = "", product_family: str = "", item_id: str = "",
         default: float = 0.0) -> float:
    """The standard rate in force: the most specific matching row (item, then family, then work centre, then plant)."""
    cr = data.cost_rates
    if cr.empty:
        return default
    d = _effective(cr[cr["rate_type"] == rate_type], month_start(on) + pd.offsets.MonthEnd(0))
    if d.empty:
        return default
    for cond in ((d["item_id"] == item_id) & (item_id != ""),
                 (d["product_family"] == product_family) & (d["wc_id"] == wc_id) & (d["item_id"] == "") & (product_family != ""),
                 (d["product_family"] == product_family) & (d["wc_id"] == "") & (d["item_id"] == "") & (product_family != ""),
                 (d["wc_id"] == wc_id) & (d["product_family"] == "") & (d["item_id"] == "") & (wc_id != ""),
                 (d["wc_id"] == "") & (d["product_family"] == "") & (d["item_id"] == "")):
        m = d[cond]
        if len(m):
            return float(m.sort_values("_eff").iloc[-1]["rate"])
    return default


def std_hours_table(data: Dataset, on) -> pd.DataFrame:
    """Standard labour hours per unit by product family and work centre (rows of type std_hours)."""
    cr = data.cost_rates
    d = _effective(cr[(cr["rate_type"] == "std_hours") & (cr["product_family"] != "")], month_start(on) + pd.offsets.MonthEnd(0))
    if d.empty:
        return pd.DataFrame(columns=["product_family", "wc_id", "hours"])
    d = d.sort_values("_eff").groupby(["product_family", "wc_id"], as_index=False).last()
    return d.rename(columns={"rate": "hours"})[["product_family", "wc_id", "hours"]]


def unit_price(data: Dataset, item_id: str, on, customer_id: str = "") -> float | None:
    sp = data.selling_prices
    if sp.empty:
        return None
    d = _effective(sp[sp["item_id"] == item_id], pd.Timestamp(on))
    if d.empty:
        return None
    cust = d[d["customer_id"] == customer_id] if customer_id else d.iloc[0:0]
    d = cust if len(cust) else d[d["customer_id"] == ""]
    return float(d.sort_values("_eff").iloc[-1]["price"]) if len(d) else None


# --------------------------------------------------------------------------- actual quantities from the app's data
def _covers(dates: pd.Series, m: pd.Timestamp) -> bool:
    """True if a log runs from the month's first days to its last days (a month the log fully covers)."""
    d = pd.to_datetime(dates, errors="coerce").dropna()
    if d.empty:
        return False
    end = m + pd.offsets.MonthEnd(0)
    return d.min() <= m + pd.Timedelta(days=4) and d.max() >= end - pd.Timedelta(days=4)


def app_actuals(data: Dataset) -> pd.DataFrame:
    """Actual quantities (and revenue) for each month the app's logs fully cover, in the actual_costs layout."""
    rows: list[dict] = []
    as_of = month_start(data.settings.as_of_date)
    fam_of = dict(zip(data.items["item_id"], data.items["product_family"], strict=False))
    # volume and revenue: shipped order lines x selling price
    ol = data.order_lines
    if not ol.empty and not data.selling_prices.empty:
        sh = ol[ol["shipped_date"].notna()].copy()
        if len(sh):
            sh["units"] = np.where(sh["shipped_qty"] > 0, sh["shipped_qty"], sh["qty"])
            sh["m"] = sh["shipped_date"].dt.to_period("M").dt.to_timestamp()
            cust = dict(zip(data.sales_orders["order_id"], data.sales_orders["customer_id"], strict=False))
            for m in sorted(sh["m"].unique()):
                if m >= as_of or not _covers(sh["shipped_date"], m):
                    continue
                g = sh[sh["m"] == m]
                cache: dict = {}

                def price(item: str, day, customer: str, _c=cache) -> float:
                    k = (item, customer)
                    if k not in _c:
                        _c[k] = unit_price(data, item, day, customer) or 0.0
                    return _c[k]

                g = g.assign(price=[price(r.item_id, r.shipped_date, cust.get(r.order_id, "")) for r in g.itertuples()],
                             fam=g["item_id"].map(fam_of).fillna(""))
                g["rev"] = g["units"] * g["price"]
                for fam, v in g.groupby("fam"):
                    rows.append(dict(month=m, cost_line="volume_units", product_family=fam, amount=float(v["units"].sum())))
                    rows.append(dict(month=m, cost_line="revenue", product_family=fam, amount=float(v["rev"].sum())))
    # labour: hours paid, earned hours and labour cost at each operator's wage, by work centre and shift
    ll = data.labour_log
    if not ll.empty:
        wage = dict(zip(data.operators["operator_id"], data.operators["hourly_wage"], strict=False))
        ll = ll.assign(m=ll["date"].dt.to_period("M").dt.to_timestamp(),
                       cost=ll["hours_paid"] * ll["operator_id"].map(wage).fillna(0.0))
        for m in sorted(ll["m"].unique()):
            if m >= as_of or not _covers(ll["date"], m):
                continue
            for (wc, shift), v in ll[ll["m"] == m].groupby(["wc_id", "shift"]):
                rows += [dict(month=m, cost_line="labour_hours", wc_id=wc, shift=shift, amount=float(v["hours_paid"].sum())),
                         dict(month=m, cost_line="earned_hours", wc_id=wc, shift=shift, amount=float(v["hours_on_standard"].sum())),
                         dict(month=m, cost_line="labour_cost", wc_id=wc, shift=shift, amount=float(v["cost"].sum()))]
    # overtime and downtime: shift log
    sl = data.shift_log
    if not sl.empty:
        sl = sl.assign(m=sl["date"].dt.to_period("M").dt.to_timestamp())
        ot = rate(data, "overtime", as_of, default=0.0) - rate(data, "labour", as_of, default=0.0)
        for m in sorted(sl["m"].unique()):
            if m >= as_of or not _covers(sl["date"], m):
                continue
            for wc, v in sl[sl["m"] == m].groupby("wc_id"):
                rows += [dict(month=m, cost_line="overtime_hours", wc_id=wc, amount=float(v["overtime_hours"].sum())),
                         dict(month=m, cost_line="overtime_premium", wc_id=wc, amount=float(v["overtime_hours"].sum()) * max(ot, 0.0)),
                         dict(month=m, cost_line="downtime_min", wc_id=wc, amount=float(v["downtime_min"].sum()))]
    # scrap: job log waste pieces at the item's standard material cost
    jl = data.job_log
    if not jl.empty:
        start = pd.to_datetime(jl["start"].str.slice(0, 10), errors="coerce")
        jl = jl.assign(day=start, m=start.dt.to_period("M").dt.to_timestamp())
        for m in sorted(jl["m"].dropna().unique()):
            if m >= as_of or not _covers(jl["day"], m):
                continue
            mm = jl[jl["m"] == m]
            mat = {i: rate(data, "material", m, item_id=i, product_family=fam_of.get(i, "")) for i in mm["item_id"].unique()}
            for wc, v in mm.groupby("wc_id"):
                val = float((v["waste_pcs"] * v["item_id"].map(mat).fillna(0.0)).sum())
                rows += [dict(month=m, cost_line="scrap_units", wc_id=wc, amount=float(v["waste_pcs"].sum())),
                         dict(month=m, cost_line="scrap_value", wc_id=wc, amount=float(val))]
    out = normalize("actual_costs", pd.DataFrame(rows))
    out["notes"] = "App data"
    return out


def actuals(data: Dataset) -> pd.DataFrame:
    """Month-end actuals: ``actual_costs`` as given, plus app-derived lines for (month, line) pairs it does not hold."""
    ac = data.actual_costs.copy()
    ac["source"] = "Month-end close"
    app = app_actuals(data)
    if len(app):
        have = set(zip(ac["month"], ac["cost_line"], strict=False))
        app = app[[(m, c) not in have for m, c in zip(app["month"], app["cost_line"], strict=False)]].copy()
        app["source"] = "App data"
        ac = pd.concat([ac, app], ignore_index=True) if len(ac) else app
    ac["month"] = ac["month"].map(month_start)
    return ac


# --------------------------------------------------------------------------- budget
def budget_versions(budget: pd.DataFrame) -> list[str]:
    return list(dict.fromkeys(budget["version"]))


def budget_in_force(budget: pd.DataFrame, version: str | None = None) -> pd.DataFrame:
    vs = budget_versions(budget)
    if not vs:
        return budget.iloc[0:0]
    v = version if version in vs else vs[-1]
    b = budget[budget["version"] == v].copy()
    b["month"] = b["month"].map(month_start)
    b["behaviour"] = [x if x in ("fixed", "variable") else DEFAULT_BEHAVIOUR.get(c, "fixed")
                      for x, c in zip(b["behaviour"], b["cost_line"], strict=False)]
    return b


# --------------------------------------------------------------------------- the monthly P&L
@dataclass
class MonthPnL:
    month: pd.Timestamp
    lines: pd.DataFrame            # line, label, actual, flexed, budget, var_flex, var_budget
    variances: pd.DataFrame        # variance, amount, cost_line, cause
    units_actual: float
    units_budget: float
    budget_margin: float
    flexed_margin: float
    actual_margin: float
    detail: dict = field(default_factory=dict)   # intermediate figures (for tests and drill-downs)

    @property
    def margin_pct(self) -> float:
        rev = float(self.lines.set_index("line").loc["revenue", "actual"])
        return self.actual_margin / rev * 100 if rev else 0.0

    @property
    def budget_margin_pct(self) -> float:
        rev = float(self.lines.set_index("line").loc["revenue", "budget"])
        return self.budget_margin / rev * 100 if rev else 0.0


class PlantPnL:
    """Monthly plant P&L for one dataset and one budget version (actuals and budget are read once)."""

    def __init__(self, data: Dataset, version: str | None = None, shifts: list[str] | None = None):
        self.data = data
        self.ac = actuals(data)
        self.budget = budget_in_force(data.budget, version)
        self.version = self.budget["version"].iloc[0] if len(self.budget) else ""
        self.shifts = shifts
        self._fp: dict = {}
        self._mm: dict = {}

    # ---- what is available
    @property
    def closed_months(self) -> list[pd.Timestamp]:
        """Months before the as-of month that have both actual revenue and a budget."""
        as_of = month_start(self.data.settings.as_of_date)
        have = set(self.ac.loc[self.ac["cost_line"] == "revenue", "month"])
        bud = set(self.budget["month"])
        return sorted(m for m in have & bud if m < as_of)

    @property
    def ready(self) -> bool:
        return bool(self.closed_months)

    def _a(self, m, line: str, **by) -> float:
        a = self.ac[(self.ac["month"] == m) & (self.ac["cost_line"] == line)]
        for k, v in by.items():
            a = a[a[k] == v]
        return float(a["amount"].sum())

    def _b(self, m, line: str) -> tuple[float, str]:
        b = self.budget[(self.budget["month"] == m) & (self.budget["cost_line"] == line)]
        beh = b["behaviour"].iloc[0] if len(b) else DEFAULT_BEHAVIOUR.get(line, "fixed")
        return float(b["amount"].sum()), beh

    def family_price(self, family: str, m) -> float:
        """Average list price of the family's items in force in month ``m`` (selling_prices, customer blank)."""
        key = (family, m)
        if key not in self._fp:
            items = self.data.items.loc[self.data.items["product_family"] == family, "item_id"]
            sp = self.data.selling_prices
            d = _effective(sp[sp["item_id"].isin(items) & (sp["customer_id"] == "")], month_start(m) + pd.offsets.MonthEnd(0))
            self._fp[key] = float(d.sort_values("_eff").groupby("item_id")["price"].last().mean()) if len(d) else 0.0
        return self._fp[key]

    def std_material_for_output(self, m) -> pd.DataFrame:
        """Standard material for the units actually shipped, by family (cost_rates material per unit)."""
        v = self.ac[(self.ac["month"] == m) & (self.ac["cost_line"] == "volume_units")]
        v = v.groupby("product_family", as_index=False)["amount"].sum()
        v["std_material"] = [a * rate(self.data, "material", m, product_family=f) for f, a in zip(v["product_family"], v["amount"], strict=False)]
        return v

    def scrap_by_wc(self, m) -> pd.DataFrame:
        """Scrap above the standard allowance, by work centre (the material usage variance, negative = unfavourable)."""
        sv = self.ac[(self.ac["month"] == m) & (self.ac["cost_line"] == "scrap_value")].groupby("wc_id")["amount"].sum()
        fam_out = self.std_material_for_output(m).set_index("product_family")["std_material"]
        sh = std_hours_table(self.data, m)
        rows = []
        for wc in sorted(set(sv.index) | set(sh["wc_id"])):
            fams = set(sh.loc[(sh["wc_id"] == wc) & (sh["hours"] > 0), "product_family"])
            through = float(fam_out[fam_out.index.isin(fams)].sum())
            allow = rate(self.data, "scrap_allowance", m, wc_id=wc) / 100 * through
            act = float(sv.get(wc, 0.0))
            rows.append(dict(wc_id=wc, scrap_value=act, allowance=allow, variance=allow - act))
        return pd.DataFrame(rows, columns=["wc_id", "scrap_value", "allowance", "variance"])

    def month(self, m) -> MonthPnL:
        m = month_start(m)
        if m not in self._mm:
            self._mm[m] = self._month(m)
        return self._mm[m]

    def _month(self, m: pd.Timestamp) -> MonthPnL:
        d = self.data
        ub, _ = self._b(m, "volume_units")
        ua = self._a(m, "volume_units")
        ratio = ua / ub if ub else 0.0
        rows = []
        for line in PNL_LINES:
            bud, beh = self._b(m, line)
            flex = bud * ratio if beh == "variable" else bud
            act = self._a(m, ACTUAL_LINE[line])
            rows.append(dict(line=line, label=LINE_LABEL[line], behaviour=beh, actual=act, flexed=flex, budget=bud))
        t = pd.DataFrame(rows)
        sign = np.where(t["line"] == "revenue", 1.0, -1.0)
        t["var_flex"] = (t["actual"] - t["flexed"]) * sign
        t["var_budget"] = (t["actual"] - t["budget"]) * sign
        margin = {c: float((t[c] * sign).sum()) for c in ("actual", "flexed", "budget")}
        gm = dict(line="gross_margin", label="Gross margin", behaviour="", actual=margin["actual"], flexed=margin["flexed"],
                  budget=margin["budget"], var_flex=margin["actual"] - margin["flexed"], var_budget=margin["actual"] - margin["budget"])
        lines = pd.concat([t, pd.DataFrame([gm])], ignore_index=True)
        L = t.set_index("line")

        # revenue at list price for the mix actually sold: price variance = actual - that; the rest is mix
        vol_f = self.ac[(self.ac["month"] == m) & (self.ac["cost_line"] == "volume_units")].groupby("product_family")["amount"].sum()
        rev_list = float(sum(u * self.family_price(f, m) for f, u in vol_f.items()))
        if rev_list <= 0:
            rev_list = float(L.loc["revenue", "actual"])
        rev_mix = rev_list - L.loc["revenue", "flexed"]
        # material
        std_out = float(self.std_material_for_output(m)["std_material"].sum())
        scrap = self.scrap_by_wc(m)
        usage = float(scrap["variance"].sum()) if len(scrap) else 0.0
        std_used = std_out - usage
        mat_price = std_used - L.loc["material", "actual"]
        mat_mix = L.loc["material", "flexed"] - std_out
        # labour
        rs = rate(d, "labour", m)
        h_a, h_e = self._a(m, "labour_hours"), self._a(m, "earned_hours")
        eff = (h_e - h_a) * rs
        lab_rate = h_a * rs - L.loc["direct_labour", "actual"]
        lab_mix = L.loc["direct_labour", "flexed"] - h_e * rs
        ot = L.loc["overtime_premium", "flexed"] - L.loc["overtime_premium", "actual"]
        var = {
            "Sales volume": margin["flexed"] - margin["budget"],
            "Selling price": L.loc["revenue", "actual"] - rev_list,
            "Product mix": rev_mix + mat_mix + lab_mix,
            "Material price": mat_price,
            "Material usage": usage,
            "Labour rate": lab_rate,
            "Labour efficiency": eff,
            "Overtime": ot,
            "Variable overhead spending": float(sum(L.loc[x, "flexed"] - L.loc[x, "actual"] for x in OVERHEAD_LINES
                                                if L.loc[x, "behaviour"] == "variable")),
            "Fixed overhead spending": float(sum(L.loc[x, "flexed"] - L.loc[x, "actual"] for x in OVERHEAD_LINES
                                             if L.loc[x, "behaviour"] == "fixed")),
        }
        v = pd.DataFrame([dict(variance=k, amount=float(var[k]), cost_line=VARIANCE_LINE[k], cause=VARIANCE_CAUSE[k])
                          for k in VARIANCE_ORDER])
        return MonthPnL(m, lines, v, ua, ub, margin["budget"], margin["flexed"], margin["actual"],
                        dict(ratio=ratio, revenue_at_list=rev_list, mix_revenue=rev_mix, std_material_out=std_out, std_material_used=std_used, std_rate=rs,
                             hours=h_a, earned_hours=h_e, mix_material=mat_mix, mix_labour=lab_mix))

    # ---- views over several months
    def trend(self, n: int = 12) -> pd.DataFrame:
        rows = []
        for m in self.closed_months[-n:]:
            p = self.month(m)
            rev = p.lines.set_index("line")
            rows.append(dict(month=m, revenue=rev.loc["revenue", "actual"], margin=p.actual_margin, margin_pct=p.margin_pct,
                             budget_margin=p.budget_margin, budget_margin_pct=p.budget_margin_pct,
                             flexed_margin=p.flexed_margin, units=p.units_actual, budget_units=p.units_budget))
        return pd.DataFrame(rows)

    def variance_by(self, m, variance: str, dim: str) -> pd.DataFrame:
        """One variance split by ``dim`` ("wc_id", "shift" or "product_family"); amounts sum to the variance."""
        m = month_start(m)
        d, ac = self.data, self.ac[self.ac["month"] == m]
        rs = rate(d, "labour", m)
        if variance == "Material usage" and dim == "wc_id":
            s = self.scrap_by_wc(m)
            return s.rename(columns={"variance": "amount"})[["wc_id", "amount", "scrap_value", "allowance"]]
        if variance in ("Labour efficiency", "Labour rate") and dim in ("wc_id", "shift"):
            g = ac[ac["cost_line"].isin(["labour_hours", "earned_hours", "labour_cost"])].pivot_table(
                index=dim, columns="cost_line", values="amount", aggfunc="sum").fillna(0.0)
            for c in ("labour_hours", "earned_hours", "labour_cost"):
                if c not in g:
                    g[c] = 0.0
            g["amount"] = ((g["earned_hours"] - g["labour_hours"]) * rs if variance == "Labour efficiency"
                           else g["labour_hours"] * rs - g["labour_cost"])
            g["efficiency_pct"] = np.where(g["labour_hours"] > 0, g["earned_hours"] / g["labour_hours"] * 100, np.nan)
            return g.reset_index()[[dim, "amount", "labour_hours", "earned_hours", "efficiency_pct"]]
        if variance == "Overtime" and dim in ("wc_id", "shift"):
            p = self.month(m)
            flex = float(p.lines.set_index("line").loc["overtime_premium", "flexed"])
            g = ac[ac["cost_line"].isin(["overtime_premium", "overtime_hours"])].pivot_table(
                index=dim, columns="cost_line", values="amount", aggfunc="sum").fillna(0.0)
            if g.empty:
                return pd.DataFrame(columns=[dim, "amount"])
            for c in ("overtime_premium", "overtime_hours"):
                if c not in g:
                    g[c] = 0.0
            tot = float(g["overtime_premium"].sum())   # the flexed budget is spread by each row's share of the actual
            g["amount"] = flex * (g["overtime_premium"] / tot if tot else 1 / len(g)) - g["overtime_premium"]
            return g.reset_index()[[dim, "amount", "overtime_hours", "overtime_premium"]]
        if variance in BY_FAMILY and dim == "product_family":
            p = self.month(m)
            L = p.lines.set_index("line")
            g = ac[ac["cost_line"].isin(["volume_units", "revenue"])].pivot_table(
                index="product_family", columns="cost_line", values="amount", aggfunc="sum").fillna(0.0)
            for c in ("volume_units", "revenue"):
                if c not in g:
                    g[c] = 0.0
            b_price = L.loc["revenue", "budget"] / p.units_budget if p.units_budget else 0.0
            if variance == "Selling price":
                g["amount"] = g["revenue"] - g["volume_units"] * b_price
            else:
                share = g["volume_units"] / g["volume_units"].sum() if g["volume_units"].sum() else 0.0
                g["amount"] = float(p.variances.set_index("variance").loc["Sales volume", "amount"]) * share
            g["price_per_unit"] = np.where(g["volume_units"] > 0, g["revenue"] / g["volume_units"], np.nan)
            return g.reset_index()[["product_family", "amount", "volume_units", "revenue", "price_per_unit"]]
        return pd.DataFrame(columns=[dim, "amount"])

    def cost_per_unit(self, m, with_top: bool = True) -> dict[str, pd.DataFrame]:
        """Conversion and total cost per unit by work centre and by product family, and the top items by increase."""
        m = month_start(m)
        d, ac = self.data, self.ac[self.ac["month"] == m]

        def wc_conv(month) -> pd.DataFrame:
            a = self.ac[self.ac["month"] == month]
            g = a[a["wc_id"] != ""].pivot_table(index="wc_id", columns="cost_line", values="amount", aggfunc="sum").fillna(0.0)
            for c in ("labour_cost", "overtime_premium", "maintenance", "utilities", "earned_hours"):
                if c not in g:
                    g[c] = 0.0
            # plant-level machine overhead (no work centre given) spread by earned hours
            plant_oh = float(a[(a["wc_id"] == "") & a["cost_line"].isin(["maintenance", "utilities"])]["amount"].sum())
            eh = g["earned_hours"].sum()
            g["machine_overhead"] = g["maintenance"] + g["utilities"] + (plant_oh * g["earned_hours"] / eh if eh else 0.0)
            g["conversion"] = g["labour_cost"] + g["overtime_premium"] + g["machine_overhead"]
            g["per_earned_hour"] = np.where(g["earned_hours"] > 0, g["conversion"] / g["earned_hours"], np.nan)
            g["std_per_hour"] = [rate(d, "labour", month) + rate(d, "machine_overhead", month, wc_id=w) for w in g.index]
            return g

        g = wc_conv(m)
        by_wc = g.reset_index()[["wc_id", "earned_hours", "labour_cost", "overtime_premium", "machine_overhead", "conversion",
                                 "per_earned_hour", "std_per_hour"]]
        sh = std_hours_table(d, m)
        vol = ac[ac["cost_line"] == "volume_units"].groupby("product_family")["amount"].sum()
        mat_index = self._material_index(m)
        fam_rows = []
        for fam, units in vol.items():
            hrs = sh[sh["product_family"] == fam]
            conv = float(sum(h * float(g["per_earned_hour"].get(w, np.nan)) for w, h in zip(hrs["wc_id"], hrs["hours"], strict=False)
                             if w in g.index and pd.notna(g["per_earned_hour"].get(w, np.nan))))
            std_conv = float(sum(h * (rate(d, "labour", m) + rate(d, "machine_overhead", m, wc_id=w))
                                 for w, h in zip(hrs["wc_id"], hrs["hours"], strict=False)))
            mat = rate(d, "material", m, product_family=fam)
            fam_rows.append(dict(product_family=fam, units=units, std_material=mat, material=mat * mat_index,
                                 conversion=conv, std_conversion=std_conv, total=mat * mat_index + conv,
                                 std_total=mat + std_conv))
        by_fam = pd.DataFrame(fam_rows, columns=["product_family", "units", "std_material", "material", "conversion",
                                                 "std_conversion", "total", "std_total"])
        return dict(by_wc=by_wc, by_family=by_fam, top_items=self._top_items(m) if with_top else None)

    def _material_index(self, m) -> float:
        """Actual material cost per standard dollar of material used (1.0 = at standard)."""
        p = self.month(m)
        used = p.detail["std_material_used"]
        return float(p.lines.set_index("line").loc["material", "actual"]) / used if used else 1.0

    def _top_items(self, m, n: int = 10, back: int = 3) -> pd.DataFrame:
        months = self.closed_months
        if m not in months or months.index(m) < 1:
            return pd.DataFrame(columns=["item_id", "description", "product_family", "cost_then", "cost_now", "increase", "increase_pct"])
        m0 = months[max(0, months.index(m) - back)]
        now, then = self.cost_per_unit_family(m), self.cost_per_unit_family(m0)
        it = self.data.items
        it = it[it["product_family"].isin(now.index) & (it["item_type"] == "Make")]
        cr = self.data.cost_rates
        item_rated = set(cr.loc[(cr["rate_type"] == "material") & (cr["item_id"] != ""), "item_id"])
        fam_mat = {(f, x): rate(self.data, "material", x, product_family=f) for f in set(it["product_family"]) for x in (m, m0)}
        rows = []
        for r in it.itertuples():
            if r.item_id in item_rated:
                mat_now = rate(self.data, "material", m, item_id=r.item_id, product_family=r.product_family)
                mat_then = rate(self.data, "material", m0, item_id=r.item_id, product_family=r.product_family)
            else:
                mat_now, mat_then = fam_mat[(r.product_family, m)], fam_mat[(r.product_family, m0)]
            c_now = mat_now * now.loc[r.product_family, "mat_index"] + now.loc[r.product_family, "conversion"]
            c_then = mat_then * then.loc[r.product_family, "mat_index"] + then.loc[r.product_family, "conversion"] if r.product_family in then.index else np.nan
            rows.append(dict(item_id=r.item_id, description=r.description, product_family=r.product_family,
                             cost_then=c_then, cost_now=c_now, increase=c_now - c_then,
                             increase_pct=(c_now / c_then - 1) * 100 if c_then else np.nan))
        out = pd.DataFrame(rows).sort_values("increase", ascending=False).head(n)
        out.attrs["since"] = m0
        return out

    def cost_per_unit_family(self, m) -> pd.DataFrame:
        """Conversion cost per unit and the material price index by family (for the item cost trend)."""
        g_rows = []
        sh = std_hours_table(self.data, m)
        a = self.ac[(self.ac["month"] == m) & (self.ac["wc_id"] != "")]
        g = a.pivot_table(index="wc_id", columns="cost_line", values="amount", aggfunc="sum").fillna(0.0)
        for c in ("labour_cost", "overtime_premium", "maintenance", "utilities", "earned_hours"):
            if c not in g:
                g[c] = 0.0
        per_h = (g["labour_cost"] + g["overtime_premium"] + g["maintenance"] + g["utilities"]) / g["earned_hours"].replace(0, np.nan)
        idx = self._material_index(m)
        for fam in sorted(set(sh["product_family"])):
            hrs = sh[sh["product_family"] == fam]
            conv = float(sum(h * float(per_h.get(w, 0.0)) for w, h in zip(hrs["wc_id"], hrs["hours"], strict=False)
                             if pd.notna(per_h.get(w, np.nan))))
            g_rows.append(dict(product_family=fam, conversion=conv, mat_index=idx))
        return pd.DataFrame(g_rows).set_index("product_family") if g_rows else pd.DataFrame(columns=["conversion", "mat_index"])

    def savings(self, m) -> pd.DataFrame:
        """Each improvement with its value this month and for the year to date (budget year = the budget's months)."""
        sl = self.data.savings_log
        if sl.empty:
            return pd.DataFrame(columns=["savings_id", "source_type", "source_id", "description", "cost_line", "wc_id",
                                         "monthly_saving", "start_month", "verified", "this_month", "year_to_date"])
        m = month_start(m)
        fy = [x for x in self.closed_months if x <= m][-12:]
        out = sl.copy()
        out["start_month"] = out["start_month"].map(lambda x: month_start(x) if pd.notna(x) else pd.NaT)
        out["this_month"] = np.where(out["start_month"] <= m, out["monthly_saving"], 0.0)
        out["year_to_date"] = [r.monthly_saving * sum(1 for x in fy if pd.notna(r.start_month) and x >= r.start_month)
                               for r in out.itertuples()]
        return out

    def favourable_pieces(self, m) -> dict[str, float]:
        """Per cost line, the favourable part of its variance counted where it arises (work centre by work centre for
        labour, scrap and overtime), so a saving in one work centre is not hidden by a loss in another."""
        p = self.month(m)
        V = p.variances.set_index("variance")["amount"]
        out = {}
        # labour savings show as hours saved, so they are matched with the efficiency variance
        lab = self.variance_by(m, "Labour efficiency", "wc_id")["amount"]
        out["direct_labour"] = float(lab.clip(lower=0).sum())
        out["material"] = float(self.variance_by(m, "Material usage", "wc_id")["amount"].clip(lower=0).sum()
                                + max(float(V["Material price"]), 0.0))
        ot = self.variance_by(m, "Overtime", "wc_id")
        out["overtime_premium"] = float(ot["amount"].clip(lower=0).sum()) if len(ot) else 0.0
        L = p.lines.set_index("line")
        for ln in OVERHEAD_LINES:
            out[ln] = max(float(L.loc[ln, "var_flex"]), 0.0)
        return out

    def explained_share(self, m) -> pd.DataFrame:
        """Per cost line: favourable variance this month and the share of it that verified improvements explain."""
        sv = self.savings(m)
        sv = sv[sv["verified"]]
        fav = self.favourable_pieces(m)
        rows = []
        for ln in COST_LINES:
            ver = float(sv.loc[sv["cost_line"] == ln, "this_month"].sum())
            f = fav.get(ln, 0.0)
            rows.append(dict(line=ln, label=LINE_LABEL[ln], favourable=f, verified_savings=ver,
                             explained_pct=min(ver / f, 1.0) * 100 if f > 0 else np.nan))
        return pd.DataFrame(rows)


def summary_line(p: MonthPnL, top: int = 2, by_wc: dict[str, str] | None = None, currency: str = "$") -> str:
    """One plain sentence: margin vs budget in points, and the biggest unfavourable variances."""
    gap = p.margin_pct - p.budget_margin_pct
    where = "above" if gap >= 0 else "below"
    worst = p.variances[p.variances["amount"] < 0].sort_values("amount").head(top)
    parts = []
    for r in worst.itertuples():
        name = r.variance.lower()
        if by_wc and r.variance in by_wc:
            name += f" on {by_wc[r.variance]}"
        parts.append(name)
    why = f", mainly {' and '.join(parts)}" if parts and gap < 0 else ""
    return (f"Margin {abs(gap):.1f} points {where} budget ({p.margin_pct:.1f}% vs {p.budget_margin_pct:.1f}%){why}. "
            f"Actual margin {currency}{p.actual_margin:,.0f} vs budget {currency}{p.budget_margin:,.0f}.")


def worst_wc(pp: PlantPnL, m, variance: str) -> str | None:
    if variance not in BY_WC:
        return None
    b = pp.variance_by(m, variance, "wc_id")
    if b.empty or b["amount"].min() >= 0:
        return None
    return str(b.sort_values("amount").iloc[0]["wc_id"])


# --------------------------------------------------------------------------- budget what-if and capacity check
def crew_hours_capacity(data: Dataset, m) -> float:
    """Regular crew hours in a month: minimum crew x shifts x hours per shift x working days."""
    m = month_start(m)
    days = len(pd.bdate_range(m, m + pd.offsets.MonthEnd(0)))
    wc = data.work_centers
    return float((wc["min_operators_shift"] * wc["shifts_per_day"] * wc["hours_per_shift"] * wc["days_per_week"] / 5).sum() * days)


def budget_hours(budget_month: pd.DataFrame, std_rate: float) -> float:
    dl = float(budget_month.loc[budget_month["cost_line"] == "direct_labour", "amount"].sum())
    return dl / std_rate if std_rate else 0.0


def capacity_check(data: Dataset, version: str | None = None, months_ahead: int = 6) -> pd.DataFrame:
    """Budget labour hours vs regular crew capacity for the coming months (the budget's open months)."""
    b = budget_in_force(data.budget, version)
    as_of = month_start(data.settings.as_of_date)
    rows = []
    for m in [x for x in sorted(b["month"].unique()) if x >= as_of][:months_ahead]:
        need = budget_hours(b[b["month"] == m], rate(data, "labour", m))
        cap = crew_hours_capacity(data, m)
        rows.append(dict(month=m, budget_hours=need, crew_hours=cap, load_pct=need / cap * 100 if cap else np.nan))
    return pd.DataFrame(rows, columns=["month", "budget_hours", "crew_hours", "load_pct"])


def raise_volume(data: Dataset, from_version: str | None, months: list, pct: float, new_version: str,
                 note: str = "") -> pd.DataFrame:
    """A new budget version with volume up ``pct`` % in ``months``: variable lines scale with it, and labour hours above
    regular crew capacity move to overtime (premium at the overtime rate minus the regular rate). Returns the whole
    budget table with the new version appended."""
    b = budget_in_force(data.budget, from_version).copy()
    months = {month_start(x) for x in months}
    f = 1 + pct / 100
    for m in months:
        sel = b["month"] == m
        rs, ro = rate(data, "labour", m), rate(data, "overtime", m)
        hrs_before = budget_hours(b[sel], rs)
        for i in b.index[sel]:
            if b.at[i, "behaviour"] == "variable" and b.at[i, "cost_line"] != "overtime_premium" or b.at[i, "cost_line"] == "volume_units":
                b.at[i, "amount"] *= f
        cap = crew_hours_capacity(data, m)
        hrs_after = budget_hours(b[sel], rs)
        extra_ot = max(0.0, hrs_after - max(cap, hrs_before))
        ot = b.index[sel & (b["cost_line"] == "overtime_premium")]
        if len(ot):
            b.at[ot[0], "amount"] = b.at[ot[0], "amount"] * f + extra_ot * max(ro - rs, 0.0)
    b["version"] = new_version
    b["notes"] = note or f"Volume {pct:+.0f}% in {len(months)} month(s) from {from_version or 'the budget in force'}"
    return normalize("budget", pd.concat([data.budget, b], ignore_index=True))


def with_budget(data: Dataset, budget: pd.DataFrame) -> Dataset:
    return replace(data, budget=normalize("budget", budget))


def fiscal_months(data: Dataset) -> list[date]:
    b = budget_in_force(data.budget)
    return [m.date() for m in sorted(b["month"].unique())]
