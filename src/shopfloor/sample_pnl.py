"""Sample data for Plant P&L & Budget, for both sample companies (every name, price, rate and figure is fictional).

Added to a finished sample dataset by ``add_pnl``; it uses its own random generator, so the rest of each sample is
unchanged. The budget runs 24 months (budget year November to October: the year just closed and the next one) and the
month-end close holds the 12 closed months, November 2025 to October 2026. Labour is costed at a fictional $28/h
regular and 1.5x for overtime; standard hours per unit come from the routings, scaled so the budget loads the crews at
about 85%; standard material is about 60% of each item's standard cost. About 60% of the budget's costs are variable.

Planted for the demo scenarios (tied to problems already in the sample data):

* sheet plant, October (scenario 1, month-end review): labour efficiency unfavourable on FFG-2, mostly the afternoon
  shift (feed jams came back in the humid weeks; kaizen KZ-02 is in sustain), and material usage unfavourable on SFG-1
  (the glue lot behind kaizen KZ-03); FFG-2 also ran below standard June to September;
* sheet plant: the colour-campaign lever on FFG-1 (from July) is a verified saving; the RDC-1 setup kaizen (KZ-01,
  SMED study TS-B02: 26 min instead of 42) is logged as a projected saving from December, not verified yet;
* sign shop (scenario 2, a kaizen pays back): after the 5S event in the CNC and laser cell (KZ-03, August), WC-02's
  labour efficiency turns favourable from September; the saving is verified in the savings log.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd

from shopfloor.models import Dataset, normalize

LABOUR_RATE = 28.0
OT_RATE = 42.0
FY_START = date(2025, 11, 1)
CLOSED = 12          # months closed: Nov 2025 .. Oct 2026
BUDGET_MONTHS = 24   # Nov 2025 .. Oct 2027
VERSION = "Budget v1 (approved Oct 2025)"

# Seasonal volume curve by calendar month (1 = Jan); each plant's own shape
SEASON = {
    "sheet": {1: 0.88, 2: 0.90, 3: 0.95, 4: 0.97, 5: 1.00, 6: 1.00, 7: 0.96, 8: 1.00, 9: 1.07, 10: 1.10, 11: 1.08, 12: 0.94},
    "sign": {1: 0.82, 2: 0.86, 3: 0.97, 4: 1.06, 5: 1.12, 6: 1.12, 7: 1.05, 8: 1.02, 9: 1.04, 10: 1.00, 11: 0.92, 12: 0.80},
}
MARKUP = {"sheet": 1.60, "sign": 1.55}
MATERIAL_SHARE = {"sheet": 0.62, "sign": 0.55}
SCRAP_ALLOW = {"sheet": 2.0, "sign": 1.5}
TARGET_REVENUE = {"sheet": 1_800_000.0, "sign": 1_600_000.0}   # cap on base-month revenue


def _months(n: int) -> list[pd.Timestamp]:
    return list(pd.date_range(pd.Timestamp(FY_START), periods=n, freq="MS"))


def _families(data: Dataset) -> pd.DataFrame:
    it = data.items[(data.items["item_type"] == "Make") & (data.items["product_family"] != "")
                    & ~data.items["item_id"].str.startswith("SUB-")]
    fams = sorted(set(it["product_family"]) & set(data.routings["product_family"]))
    return it[it["product_family"].isin(fams)]


def _base_volume(data: Dataset, items: pd.DataFrame) -> pd.Series:
    """Units per family in the latest full month the order lines show shipped (October), the budget's base month."""
    ol = data.order_lines
    sh = ol[ol["shipped_date"].notna()]
    sh = sh[(sh["shipped_date"] >= "2026-10-01") & (sh["shipped_date"] < "2026-11-01")]
    fam = sh["item_id"].map(dict(zip(items["item_id"], items["product_family"], strict=False)))
    v = sh.assign(fam=fam).dropna(subset=["fam"]).groupby("fam")["qty"].sum()
    fams = sorted(set(items["product_family"]))
    v = v.reindex(fams).fillna(0.0)
    if v.sum() == 0:
        v[:] = 100.0
    return v.clip(lower=max(1.0, 0.03 * v.sum()))   # every family made a little every month


def _crew_hours(data: Dataset, m: pd.Timestamp) -> float:
    days = len(pd.bdate_range(m, m + pd.offsets.MonthEnd(0)))
    wc = data.work_centers
    return float((wc["min_operators_shift"] * wc["shifts_per_day"] * wc["hours_per_shift"] * wc["days_per_week"] / 5).sum() * days)


def add_pnl(data: Dataset, plant: str) -> Dataset:
    """``plant``: "sheet" (Cedarline Box Co.) or "sign" (Northstar)."""
    rng = np.random.RandomState(4207 if plant == "sheet" else 1171)
    items = _families(data)
    fams = sorted(set(items["product_family"]))
    base = _base_volume(data, items)
    avg_cost0 = items.groupby("product_family")["std_cost"].mean()
    rev0 = float((base * avg_cost0.reindex(base.index).fillna(0) * MARKUP[plant]).sum())
    if rev0 > TARGET_REVENUE[plant]:   # keep the plant's size plausible for its crews (fictional)
        base = base * TARGET_REVENUE[plant] / rev0
    season = SEASON[plant]
    months = _months(BUDGET_MONTHS)
    wcs = list(data.work_centers["wc_id"])
    shifts_of = dict(zip(data.work_centers["wc_id"], data.work_centers["shifts_per_day"], strict=False))

    # ---- standard rates
    avg_cost = items.groupby("product_family")["std_cost"].mean()
    price_f = avg_cost * MARKUP[plant]
    mat_f = avg_cost * MATERIAL_SHARE[plant]
    rt = data.routings[data.routings["product_family"].isin(fams)]
    raw = rt.groupby(["product_family", "wc_id"])["labour_hours_per_unit"].sum().reset_index()
    raw["labour_hours_per_unit"] = raw["labour_hours_per_unit"].where(raw["labour_hours_per_unit"] > 0, 0.001)
    oct_ = pd.Timestamp("2026-10-01")
    need = sum(base.get(f, 0) * h for f, h in zip(raw["product_family"], raw["labour_hours_per_unit"], strict=False))
    k = 0.85 * _crew_hours(data, oct_) / need if need else 1.0   # standards load the crews at about 85% in the base month
    raw["hours"] = raw["labour_hours_per_unit"] * k
    std_h = {(r.product_family, r.wc_id): float(r.hours) for r in raw.itertuples()}
    h_per_unit = {f: sum(h for (ff, _), h in std_h.items() if ff == f) for f in fams}

    eff_date = pd.Timestamp(FY_START)
    rates = [dict(rate_id="LAB-REG", rate_type="labour", rate=LABOUR_RATE, effective_date=eff_date, notes="Fictional regular rate"),
             dict(rate_id="LAB-OT", rate_type="overtime", rate=OT_RATE, effective_date=eff_date, notes="1.5 x regular")]
    for f in fams:
        rates.append(dict(rate_id=f"MAT-{f}", rate_type="material", product_family=f, rate=round(float(mat_f[f]), 4),
                          effective_date=eff_date, notes="Standard material per unit"))
    for r in items.itertuples():   # item standards; the board mill's August price list raised the 44 ECT grades 4%
        mat = float(r.std_cost) * MATERIAL_SHARE[plant]
        rates.append(dict(rate_id=f"MAT-{r.item_id}", rate_type="material", item_id=r.item_id, product_family=r.product_family,
                          rate=round(mat, 4), effective_date=eff_date, notes="Standard material per unit"))
        if plant == "sheet" and "44 ECT" in str(r.description):
            rates.append(dict(rate_id=f"MAT-{r.item_id}-A", rate_type="material", item_id=r.item_id, product_family=r.product_family,
                              rate=round(mat * 1.04, 4), effective_date=pd.Timestamp("2026-08-01"),
                              notes="Board mill price list, August 2026 (+4% on 44 ECT)"))
    for (f, w), h in std_h.items():
        rates.append(dict(rate_id=f"HRS-{f}-{w}", rate_type="std_hours", product_family=f, wc_id=w, rate=round(h, 6),
                          effective_date=eff_date, notes="Routing labour hours per unit, incl. setup allowance"))
    for r in data.work_centers.itertuples():
        rates.append(dict(rate_id=f"MOH-{r.wc_id}", rate_type="machine_overhead", wc_id=r.wc_id,
                          rate=round(0.35 * float(r.hourly_rate), 2), effective_date=eff_date, notes="Per earned hour"))
        rates.append(dict(rate_id=f"SCR-{r.wc_id}", rate_type="scrap_allowance", wc_id=r.wc_id, rate=SCRAP_ALLOW[plant],
                          effective_date=eff_date, notes="% of standard material through the work centre"))
    cost_rates = normalize("cost_rates", pd.DataFrame(rates))
    prices = normalize("selling_prices", pd.DataFrame(
        [dict(item_id=r.item_id, customer_id="", price=round(float(r.std_cost) * MARKUP[plant], 4), effective_date=eff_date)
         for r in items.itertuples()]))

    # ---- budget: volume by family follows the season; variable lines from the standards; fixed lines flat
    def vol(m: pd.Timestamp) -> pd.Series:
        growth = 1.04 if m >= pd.Timestamp("2026-11-01") else 1.0
        return base * season[m.month] / season[10] * growth

    var_cost = []
    for m in months[:CLOSED]:
        v = vol(m)
        var_cost.append(float((v * mat_f).sum() + sum(v[f] * h_per_unit[f] for f in fams) * LABOUR_RATE * 1.0
                              + sum(v[f] * h_per_unit[f] for f in fams) * 0.03 * (OT_RATE - LABOUR_RATE)))
    fixed_month = np.mean(var_cost) * 40 / 60
    split = {"maintenance": 0.16, "utilities": 0.12, "indirect_labour": 0.40, "other_overhead": 0.32}
    bud = []
    for m in months:
        v = vol(m)
        hrs = sum(v[f] * h_per_unit[f] for f in fams)
        lines = {
            "volume_units": float(v.sum()),
            "revenue": float((v * price_f).sum()),
            "material": float((v * mat_f).sum()),
            "direct_labour": hrs * LABOUR_RATE,
            "overtime_premium": hrs * 0.03 * (OT_RATE - LABOUR_RATE),
        }
        winter = 1.12 if m.month in (12, 1, 2) else 1.0
        for ln, sh in split.items():
            lines[ln] = fixed_month * sh * (winter if ln == "utilities" else 1.0) * (1.03 if m >= pd.Timestamp("2026-11-01") else 1.0)
        for ln, amt in lines.items():
            bud.append(dict(version=VERSION, month=m, cost_line=ln, amount=round(amt, 2), behaviour="",
                            notes="Seasonal volume x standards" if ln in ("volume_units", "revenue", "material", "direct_labour") else ""))
    budget = normalize("budget", pd.DataFrame(bud))

    # ---- month-end close for the 12 closed months
    ac: list[dict] = []
    for m in months[:CLOSED]:
        v = vol(m) * (1 + rng.normal(0, 0.012)) * (1 + rng.normal(0, 0.012, len(fams)))
        if plant == "sheet" and m.month == 10:
            v = v * 0.985
        v = v.clip(lower=0)
        for f in fams:
            rev = v[f] * price_f[f] * (1 + rng.normal(0, 0.002))
            ac += [dict(month=m, cost_line="volume_units", product_family=f, amount=round(float(v[f]), 1)),
                   dict(month=m, cost_line="revenue", product_family=f, amount=round(float(rev), 2))]
        through = {w: sum(v[f] * mat_f[f] for f in fams if std_h.get((f, w), 0) > 0) for w in wcs}
        std_out = float((v * mat_f).sum())
        scrap_total = 0.0
        for w in wcs:
            allow = SCRAP_ALLOW[plant] / 100 * through[w]
            sv = allow * (1 + rng.normal(0, 0.06))
            if plant == "sheet" and w == "SFG-1" and m.month == 10:
                sv = allow + 5200.0          # glue lot: crash-lock trays scrapped at the folder-gluer
            scrap_total += sv - allow
            ac += [dict(month=m, cost_line="scrap_value", wc_id=w, amount=round(sv, 2)),
                   dict(month=m, cost_line="scrap_units", wc_id=w, amount=round(sv / max(float(mat_f.mean()), 0.01), 0))]
        price_index = 1 + rng.normal(0, 0.002) + (0.012 if plant == "sheet" and m.month in (6, 7, 8) else 0.0)
        ac.append(dict(month=m, cost_line="material", amount=round((std_out + scrap_total) * price_index, 2),
                       notes="Material bought at actual prices (qty bought = qty used)"))
        for w in wcs:
            earned = sum(v[f] * std_h.get((f, w), 0.0) for f in fams)
            n_sh = int(shifts_of.get(w, 1))
            for s_i, shift in enumerate(["Day", "Afternoon"][:n_sh]):
                share = (0.55 if s_i == 0 else 0.45) if n_sh == 2 else 1.0
                e = earned * share
                eff = 0.985 + rng.normal(0, 0.008)
                extra = 0.0
                if plant == "sheet" and w == "FFG-2" and m.month in (6, 7, 8, 9):
                    eff -= 0.07 if shift == "Afternoon" else 0.03     # humid weeks: feed jams
                if plant == "sheet" and w == "FFG-2" and m.month == 10:
                    extra = 190.0 if shift == "Afternoon" else 50.0   # jams back in October's humid spell
                if plant == "sheet" and w == "FFG-1" and m.month >= 7:
                    eff += 0.025                                      # colour-campaign sequencing lever
                if plant == "sign" and w == "WC-02":
                    eff += -0.06 if (m.year, m.month) < (2026, 9) else 0.04   # 5S event in August (KZ-03)
                hours = e / eff + extra
                wage = LABOUR_RATE * (1 + rng.normal(0.012, 0.004) + (0.01 if m.month in (7, 8) else 0.0))
                ot_frac = 0.03 + (0.025 if season[m.month] >= 1.07 else 0.0) + (0.02 if plant == "sign" and w == "WC-07" and m.month == 10 else 0.0)
                ot_h = hours * ot_frac
                dt = max(0.0, rng.normal(900 if (w == "FFG-2" and plant == "sheet" and m.month in (6, 7, 8, 9, 10)) else 420, 80) * share)
                ac += [dict(month=m, cost_line="labour_hours", wc_id=w, shift=shift, amount=round(hours, 1)),
                       dict(month=m, cost_line="earned_hours", wc_id=w, shift=shift, amount=round(e, 1)),
                       dict(month=m, cost_line="labour_cost", wc_id=w, shift=shift, amount=round(hours * wage, 2)),
                       dict(month=m, cost_line="overtime_hours", wc_id=w, shift=shift, amount=round(ot_h, 1)),
                       dict(month=m, cost_line="overtime_premium", wc_id=w, shift=shift, amount=round(ot_h * (OT_RATE - LABOUR_RATE) * wage / LABOUR_RATE, 2)),
                       dict(month=m, cost_line="downtime_min", wc_id=w, shift=shift, amount=round(dt, 0))]
        b = budget[budget["month"] == m].set_index("cost_line")["amount"]
        machines = data.work_centers.set_index("wc_id")["machines"]
        for ln in ("maintenance", "utilities"):
            tot = float(b[ln]) * (1 + rng.normal(0, 0.012))
            for w in wcs:
                ac.append(dict(month=m, cost_line=ln, wc_id=w, amount=round(tot * machines[w] / machines.sum(), 2)))
        for ln in ("indirect_labour", "other_overhead"):
            ac.append(dict(month=m, cost_line=ln, amount=round(float(b[ln]) * (1 + rng.normal(0, 0.008)), 2)))
    actual_costs = normalize("actual_costs", pd.DataFrame(ac))
    actual_costs["notes"] = actual_costs["notes"].where(actual_costs["notes"] != "", "Month-end close (fictional)")

    savings = normalize("savings_log", pd.DataFrame(_savings(plant, base, std_h)))
    return replace(data, cost_rates=cost_rates, selling_prices=prices, budget=budget, actual_costs=actual_costs,
                   savings_log=savings)


def _savings(plant: str, base: pd.Series, std_h: dict) -> list[dict]:
    if plant == "sheet":
        ffg1 = sum(base[f] * h for (f, w), h in std_h.items() if w == "FFG-1" and f in base.index)
        rdc_setups = 22 * 2 * 6          # about 6 setups a shift, two shifts, 22 days
        return [
            dict(savings_id="SV-01", source_type="Lever", source_id="Colour campaign FFG-1",
                 description="Sequence FFG-1 by colour campaign (Changeovers page)", cost_line="direct_labour", wc_id="FFG-1",
                 monthly_saving=round(ffg1 * 0.025 * LABOUR_RATE, 0), start_month=date(2026, 7, 1), verified=True,
                 notes="FFG-1 labour efficiency up about 2.5 points since July"),
            dict(savings_id="SV-02", source_type="Kaizen event", source_id="KZ-02", description="Stop feed jams on FFG-2",
                 cost_line="direct_labour", wc_id="FFG-2", monthly_saving=round(300 * LABOUR_RATE, 0), start_month=date(2026, 10, 1),
                 verified=False, notes="Not seen in October: jams came back in the humid weeks; see the 30-day sustain check"),
            dict(savings_id="SV-03", source_type="Kaizen event", source_id="KZ-01", description="Cut RDC-1 setup time (SMED)",
                 cost_line="direct_labour", wc_id="RDC-1", monthly_saving=round(rdc_setups * (42 - 26) / 60 * 3 * LABOUR_RATE, 0),
                 start_month=date(2026, 12, 1), verified=False,
                 notes="Projected from study TS-B02 (26 min vs the 42 min standard), crew of 3"),
            dict(savings_id="SV-04", source_type="Kaizen event", source_id="KZ-03", description="Glue failures on crash-lock trays (SFG-1)",
                 cost_line="material", wc_id="SFG-1", monthly_saving=4500.0, start_month=date(2026, 12, 1), verified=False,
                 notes="Projected: scrap back to the 2% allowance once the glue lot is purged"),
        ]
    wc02 = sum(base[f] * h for (f, w), h in std_h.items() if w == "WC-02" and f in base.index)
    return [
        dict(savings_id="SV-01", source_type="Kaizen event", source_id="KZ-03", description="5S in the CNC and laser cell (WC-02)",
             cost_line="direct_labour", wc_id="WC-02", monthly_saving=round(wc02 * (1 / 0.925 - 1 / 1.025) * LABOUR_RATE, 0),
             start_month=date(2026, 9, 1), verified=True, notes="WC-02 labour efficiency from about 92% to 102% after the August event"),
        dict(savings_id="SV-02", source_type="Countermeasure", source_id="Kitting overtime", description="Rebalance the WC-07 kitting line (KZ-01)",
             cost_line="overtime_premium", wc_id="WC-07", monthly_saving=1800.0, start_month=date(2026, 12, 1), verified=False,
             notes="Projected: kitting overtime in October was the line's imbalance"),
    ]
