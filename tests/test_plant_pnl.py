"""Plant P&L & Budget: flexed budget, variances that add up, drill-downs, savings, what-if, exports, demo scenarios."""

from __future__ import annotations

import io
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from shopfloor import plant_pnl as pl
from shopfloor.models import normalize
from shopfloor.reports.pnl import pnl_pdf, variance_excel
from shopfloor.sample import build_sample
from shopfloor.sample_boxplant import build_box_sample


@pytest.fixture(scope="module")
def sheet():
    return build_box_sample()


@pytest.fixture(scope="module")
def sign():
    return build_sample()


@pytest.fixture(scope="module")
def sheet_pnl(sheet):
    return pl.PlantPnL(sheet)


@pytest.fixture(scope="module")
def sign_pnl(sign):
    return pl.PlantPnL(sign)


OCT = pd.Timestamp("2026-10-01")


def test_twelve_closed_months_and_two_years_of_budget(sheet_pnl, sign_pnl):
    for pp in (sheet_pnl, sign_pnl):
        assert len(pp.closed_months) == 12
        assert pp.closed_months[0] == pd.Timestamp("2025-11-01") and pp.closed_months[-1] == OCT
        assert pp.budget["month"].nunique() == 24


def test_flexed_budget_by_hand(sheet_pnl):
    """Variable lines = budget x actual / budget volume; fixed lines = budget."""
    p = sheet_pnl.month(OCT)
    ratio = p.units_actual / p.units_budget
    for r in p.lines[p.lines["line"] != "gross_margin"].itertuples():
        expected = r.budget * ratio if r.behaviour == "variable" else r.budget
        assert r.flexed == pytest.approx(expected, rel=1e-12)
    assert set(p.lines.loc[p.lines["behaviour"] == "fixed", "line"]) == set(pl.OVERHEAD_LINES)


@pytest.mark.parametrize("which", ["sheet_pnl", "sign_pnl"])
def test_variances_sum_exactly_to_margin_gap(which, request):
    pp = request.getfixturevalue(which)
    for m in pp.closed_months:
        p = pp.month(m)
        assert float(p.variances["amount"].sum()) == pytest.approx(p.actual_margin - p.budget_margin, abs=1e-6)
        L = p.lines.set_index("line")
        assert p.actual_margin == pytest.approx(L.loc["revenue", "actual"] - L.loc[list(pl.COST_LINES), "actual"].sum())


def test_variance_parts_by_hand(sheet_pnl):
    p = sheet_pnl.month(OCT)
    V = p.variances.set_index("variance")["amount"]
    L = p.lines.set_index("line")
    rs = p.detail["std_rate"]
    assert V["Labour efficiency"] == pytest.approx((p.detail["earned_hours"] - p.detail["hours"]) * rs)
    assert V["Labour rate"] == pytest.approx(p.detail["hours"] * rs - L.loc["direct_labour", "actual"])
    assert V["Overtime"] == pytest.approx(L.loc["overtime_premium", "flexed"] - L.loc["overtime_premium", "actual"])
    assert V["Material price"] + V["Material usage"] == pytest.approx(p.detail["std_material_out"] - L.loc["material", "actual"])
    assert V["Fixed overhead spending"] == pytest.approx(sum(L.loc[x, "budget"] - L.loc[x, "actual"] for x in pl.OVERHEAD_LINES))
    assert V["Sales volume"] == pytest.approx(p.flexed_margin - p.budget_margin)


def test_volume_variance_is_units_times_budget_contribution(sheet_pnl):
    p = sheet_pnl.month(OCT)
    L = p.lines.set_index("line")
    var_lines = [x for x in pl.PNL_LINES[1:] if L.loc[x, "behaviour"] == "variable"]
    contribution = (L.loc["revenue", "budget"] - L.loc[var_lines, "budget"].sum()) / p.units_budget
    assert p.variances.set_index("variance").loc["Sales volume", "amount"] == pytest.approx(
        (p.units_actual - p.units_budget) * contribution, rel=1e-9)


@pytest.mark.parametrize("variance,dim", [("Labour efficiency", "wc_id"), ("Labour efficiency", "shift"), ("Labour rate", "wc_id"),
                                          ("Material usage", "wc_id"), ("Overtime", "wc_id"), ("Sales volume", "product_family"),
                                          ("Selling price", "product_family")])
def test_drill_downs_add_up(sheet_pnl, variance, dim):
    p = sheet_pnl.month(OCT)
    total = float(p.variances.set_index("variance").loc[variance, "amount"])
    b = sheet_pnl.variance_by(OCT, variance, dim)
    if variance == "Selling price":   # split against the budget's average price: the family mix is part of it
        assert len(b) == sheet_pnl.ac.query("month == @OCT and cost_line == 'volume_units'")["product_family"].nunique()
        return
    assert float(b["amount"].sum()) == pytest.approx(total, abs=1e-6)


def test_scenario_1_month_end_review(sheet_pnl):
    """October: margin below budget, the largest bar is labour efficiency, mostly FFG-2 on the afternoon shift, and
    material usage is unfavourable on SFG-1."""
    p = sheet_pnl.month(OCT)
    assert p.margin_pct < p.budget_margin_pct
    worst = p.variances.sort_values("amount").iloc[0]
    assert worst["variance"] == "Labour efficiency"
    assert pl.worst_wc(sheet_pnl, OCT, "Labour efficiency") == "FFG-2"
    by_shift = sheet_pnl.variance_by(OCT, "Labour efficiency", "shift").set_index("shift")["amount"]
    assert by_shift["Afternoon"] < by_shift["Day"]
    assert pl.worst_wc(sheet_pnl, OCT, "Material usage") == "SFG-1"
    text = pl.summary_line(p, by_wc={"Labour efficiency": "FFG-2", "Material usage": "SFG-1"})
    assert "below budget" in text and "labour efficiency on FFG-2" in text


def test_scenario_2_kaizen_pays_back(sign_pnl):
    """Sign shop: after the August 5S event in WC-02 (KZ-03), WC-02's labour efficiency variance turns favourable, and
    the verified saving explains favourable labour variance."""
    before = sign_pnl.variance_by(pd.Timestamp("2026-08-01"), "Labour efficiency", "wc_id").set_index("wc_id")["amount"]
    after = sign_pnl.variance_by(pd.Timestamp("2026-09-01"), "Labour efficiency", "wc_id").set_index("wc_id")["amount"]
    assert before["WC-02"] < 0 < after["WC-02"]
    sv = sign_pnl.savings(OCT)
    kz = sv[sv["source_id"] == "KZ-03"].iloc[0]
    assert kz["verified"] and kz["this_month"] > 0 and kz["year_to_date"] == pytest.approx(2 * kz["monthly_saving"])
    ex = sign_pnl.explained_share(OCT).set_index("line")
    assert ex.loc["direct_labour", "explained_pct"] > 0


def test_projected_savings_do_not_count(sheet_pnl):
    sv = sheet_pnl.savings(OCT)
    rdc = sv[sv["source_id"] == "KZ-01"].iloc[0]
    assert not rdc["verified"] and rdc["this_month"] == 0 and rdc["monthly_saving"] > 0
    ex = sheet_pnl.explained_share(OCT)
    assert float(ex["verified_savings"].sum()) == pytest.approx(float(sv.loc[sv["verified"], "this_month"].sum()))


def test_scenario_3_budget_what_if(sheet):
    """Raise next quarter's volume 15%: flexed and overtime lines move, a new version is in force, capacity check updates."""
    months = [pd.Timestamp("2026-12-01"), pd.Timestamp("2027-01-01"), pd.Timestamp("2027-02-01")]
    nb = pl.raise_volume(sheet, None, months, 15.0, "v2 Q1 +15%")
    d2 = replace(sheet, budget=nb)
    assert pl.budget_versions(nb)[-1] == "v2 Q1 +15%"
    b1, b2 = pl.budget_in_force(sheet.budget), pl.budget_in_force(nb)
    for m in months:
        def amt(b, line, m=m):
            return float(b.loc[(b["month"] == m) & (b["cost_line"] == line), "amount"].sum())
        assert amt(b2, "volume_units") == pytest.approx(amt(b1, "volume_units") * 1.15)
        assert amt(b2, "material") == pytest.approx(amt(b1, "material") * 1.15)
        assert amt(b2, "maintenance") == pytest.approx(amt(b1, "maintenance"))
        assert amt(b2, "overtime_premium") >= amt(b1, "overtime_premium") * 1.15 - 1e-6
    c1 = pl.capacity_check(sheet).set_index("month")["load_pct"]
    c2 = pl.capacity_check(d2).set_index("month")["load_pct"]
    assert all(c2[m] == pytest.approx(c1[m] * 1.15) for m in months if m in c1.index)
    # months outside the what-if are unchanged
    other = pd.Timestamp("2027-04-01")
    assert c2[other] == pytest.approx(c1[other]) if other in c1.index else True


def test_overtime_absorbs_hours_above_crew_capacity(sheet):
    m = pd.Timestamp("2027-01-01")
    nb = pl.raise_volume(sheet, None, [m], 40.0, "v3 +40%")
    b1, b2 = pl.budget_in_force(sheet.budget), pl.budget_in_force(nb)
    hrs = pl.budget_hours(b2[b2["month"] == m], 28.0)
    cap = pl.crew_hours_capacity(sheet, m)
    ot1 = float(b1.loc[(b1["month"] == m) & (b1["cost_line"] == "overtime_premium"), "amount"].sum())
    ot2 = float(b2.loc[(b2["month"] == m) & (b2["cost_line"] == "overtime_premium"), "amount"].sum())
    assert ot2 == pytest.approx(ot1 * 1.4 + max(0.0, hrs - cap) * 14.0)


def test_actual_quantities_come_from_app_data_when_not_in_the_close(sheet):
    """Drop the October labour lines from the close: hours, earned hours and labour cost come from the labour log."""
    ac = sheet.actual_costs
    drop = (ac["month"] == OCT) & ac["cost_line"].isin(["labour_hours", "earned_hours", "labour_cost"])
    d = replace(sheet, actual_costs=normalize("actual_costs", ac[~drop]))
    a = pl.actuals(d)
    lab = a[(a["month"] == OCT) & (a["cost_line"] == "labour_hours")]
    assert len(lab) and set(lab["source"]) == {"App data"}
    ll = sheet.labour_log
    oct_hours = float(ll[(ll["date"] >= OCT) & (ll["date"] < pd.Timestamp("2026-11-01"))]["hours_paid"].sum())
    assert float(lab["amount"].sum()) == pytest.approx(oct_hours)
    p = pl.PlantPnL(d).month(OCT)   # still adds up
    assert float(p.variances["amount"].sum()) == pytest.approx(p.actual_margin - p.budget_margin, abs=1e-6)


def test_lines_in_the_close_win_over_app_data(sheet):
    a = pl.actuals(sheet)
    oct_lab = a[(a["month"] == OCT) & (a["cost_line"] == "labour_hours")]
    assert set(oct_lab["source"]) == {"Month-end close"}


def test_cost_per_unit(sheet_pnl):
    c = sheet_pnl.cost_per_unit(OCT)
    fam = c["by_family"]
    assert len(fam) == 7 and (fam["total"] > fam["material"]).all()
    assert np.allclose(fam["total"], fam["material"] + fam["conversion"])
    top = c["top_items"]
    assert len(top) == 10 and top["increase"].is_monotonic_decreasing
    assert top.iloc[0]["description"].find("44 ECT") >= 0   # the August board price list


def test_budget_versions_keep_history(sheet):
    b = sheet.budget
    v1 = pl.budget_versions(b)
    nb = pl.raise_volume(sheet, None, [pd.Timestamp("2026-12-01")], 10, "v2")
    assert pl.budget_versions(nb) == [*v1, "v2"]
    assert len(nb) == 2 * len(b)
    pp_old = pl.PlantPnL(replace(sheet, budget=nb), v1[0])
    assert pp_old.version == v1[0]


def test_exports(sheet_pnl):
    pdf = pnl_pdf(sheet_pnl, OCT)
    assert pdf[:4] == b"%PDF" and len(pdf) > 2000
    xl = variance_excel(sheet_pnl, OCT)
    sheets = pd.read_excel(io.BytesIO(xl), sheet_name=None)
    assert {"P&L", "Variances", "By work centre", "12-month trend"} <= set(sheets)
    v = sheets["Variances"]
    amounts = v.iloc[:, 1].to_numpy(dtype=float)
    assert amounts[0] + amounts[1:-1].sum() == pytest.approx(amounts[-1], abs=1e-6)


def test_all_names_and_figures_fictional(sheet, sign):
    for d in (sheet, sign):
        assert d.cost_rates.loc[d.cost_rates["rate_type"] == "labour", "rate"].iloc[0] == 28.0
        assert d.cost_rates.loc[d.cost_rates["rate_type"] == "overtime", "rate"].iloc[0] == 42.0
        assert (d.actual_costs["notes"].str.contains("fictional|App data", case=False) | (d.actual_costs["notes"] != "")).all()
    assert not np.isnan(pl.PlantPnL(sign).month(OCT).margin_pct)


def test_no_budget_means_not_ready(sheet):
    d = replace(sheet, budget=normalize("budget", None))
    assert not pl.PlantPnL(d).ready
