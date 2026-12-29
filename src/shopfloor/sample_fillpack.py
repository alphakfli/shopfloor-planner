"""Third sample: one filling and packing line, for the stopwatch, crew comparison and line-trial functions.

Everything here is simulated for the demo; the company name says so on every page. A new pump bottle runs on one line of
five work elements. Its standard is still Provisional: E1-E4 are carried over from a similar product, E5 is a 7.00 s
estimate. The line trial TS-F01 (10 cycles per element, one abnormal) gives 24.91 s of work per bottle. Two crew options
use the same five people: one person per element makes 3,443 bottles a shift, three grouped stations make 5,184, against
a demand of 4,500. Nothing is approved yet, so the plan runs at the provisional pace and its later orders are late.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from shopfloor.crew_options import save_options
from shopfloor.models import Dataset, Settings, empty_table, normalize
from shopfloor.time_study import format_map

COMPANY = "Filling & Packing Demo Line (simulated data)"
FAMILY, SEQ, WC, LINE, STUDY = "Pump bottle 500 ml", 10, "FPL-1", "LN-FILL", "TS-F01"
AVAILABLE_SEC, DEMAND, LABOUR_RATE, ALLOWANCE = 27000.0, 4500.0, 22.0, 12.0

# element: (description, type, value add, rating %, cycles in seconds, key point)
ELEMENTS = {
    "E1": ("Load bottle", "manual", "NVA-required", 100, [3.1, 2.9, 3.0, 3.2, 3.0, 2.8, 3.1, 3.0, 2.9, 3.0], "Bottle upright in the puck"),
    "E2": ("Fit pump and cap", "manual", "VA", 95, [6.2, 5.8, 6.0, 6.4, 5.9, 6.1, 14.5, 6.0, 5.7, 6.3], "Dip tube not bent"),
    "E3": ("Apply label", "manual", "VA", 105, [4.1, 3.8, 4.0, 4.3, 3.9, 4.2, 4.0, 3.7, 4.1, 3.9], "Label straight, no bubbles"),
    "E4": ("Check fill and torque", "manual", "NVA-required", 100, [2.4, 1.9, 2.6, 2.1, 2.8, 2.0, 2.5, 2.2, 2.7, 1.8], "Fill level at the line"),
    "E5": ("Pack in carton", "manual", "VA", 100, [7.1, 6.8, 7.3, 7.0, 6.7, 7.2, 7.0, 6.9, 7.4, 6.6], "12 bottles per carton"),
}
ABNORMAL = {("E2", 7): "dropped part"}
ESTIMATES = {"E1": 3.36, "E2": 6.43, "E3": 4.70, "E4": 2.58, "E5": 7.00}   # seconds; E5 is the new, estimated one
OPTIONS = [
    dict(name="One person per element", labour_rate=LABOUR_RATE, stations=[([e], 1) for e in ELEMENTS]),
    dict(name="Three grouped stations", labour_rate=LABOUR_RATE, stations=[(["E1", "E2"], 2), (["E3"], 1), (["E4", "E5"], 2)]),
]


def _workday(d0: date, n: int) -> date:
    d = d0
    while n > 0:
        d += timedelta(days=1)
        n -= d.weekday() < 5
    return d


def build_fillpack_sample() -> Dataset:
    s = Settings(company=COMPANY, as_of_date=date(2026, 11, 23), currency="$", horizon_weeks=8, frozen_days=2)
    d0 = s.as_of_date
    pace_h = max(ESTIMATES.values()) / 3600.0   # one person per element at the estimates: the slowest station sets the pace
    crew = len(ELEMENTS)
    suppliers = [dict(supplier_id="SIM-1", name="Simulated Packaging Supply", category="Bottles, pumps, labels, cartons", lead_time_days=10),
                 dict(supplier_id="SIM-2", name="Simulated Bulk Liquids", category="Bulk liquid", lead_time_days=5)]
    items = [dict(item_id="FG-PUMP-500", description="Hand soap, 500 ml pump bottle", item_type="Make", uom="EA", lead_time_days=3,
                  std_cost=1.35, product_family=FAMILY, make_to="Order", pack_size=12)]
    parts = [("RM-SOAP", "Hand soap, bulk (L)", "L", 0.62, 0.5, "SIM-2"), ("PK-BOTTLE", "500 ml bottle", "EA", 0.28, 1.0, "SIM-1"),
             ("PK-PUMP", "Pump and cap", "EA", 0.31, 1.0, "SIM-1"), ("PK-LABEL", "Front and back label", "EA", 0.05, 1.0, "SIM-1"),
             ("PK-CARTON", "Carton for 12", "EA", 0.55, 1 / 12, "SIM-1")]
    bom = []
    for iid, desc, uom, cost, per, sup in parts:
        items.append(dict(item_id=iid, description=desc, item_type="Buy", uom=uom, lead_time_days=10 if sup == "SIM-1" else 5,
                          std_cost=cost, on_hand=round(150000 * per), primary_supplier_id=sup))
        bom.append(dict(parent_item="FG-PUMP-500", component_item=iid, qty_per=round(per, 5), consume_at_seq=SEQ))
    wcs = [dict(wc_id=WC, name="Filling and packing line", department="Filling & packing", machines=1, shifts_per_day=1,
                hours_per_shift=AVAILABLE_SEC / 3600.0, days_per_week=5, efficiency_pct=100.0, hourly_rate=LABOUR_RATE * crew,
                ot_hourly_rate=LABOUR_RATE * crew * 1.5, max_ot_hours_week=8.0, min_operators_shift=crew)]
    routings = [dict(product_family=FAMILY, seq=SEQ, wc_id=WC, operation="Fill, cap, label and pack", setup_hours=0.0,
                     run_hours_per_unit=pace_h, labour_hours_per_unit=pace_h * crew, max_parallel=1, crew_size=crew)]
    orders = [dict(order_id=f"SIM-{101 + k}", customer=f"Simulated customer {'ABC'[k % 3]}", project_name="Pump bottle launch",
                   item_id="FG-PUMP-500", product_family=FAMILY, colour_group="Hand soap", qty=9000, priority=2,
                   order_date=d0 - timedelta(days=10), design_ready_date=d0 - timedelta(days=5), design_approved=True,
                   planned_release_date=d0, due_date=_workday(d0, 2 * k + 4), sell_price=9000 * 2.4, penalty_per_day=250.0,
                   status="Open", from_seq=SEQ, notes="Two shifts of demand (simulated)") for k in range(12)]
    names = ["Operator One", "Operator Two", "Operator Three", "Operator Four", "Operator Five", "Operator Six"]
    operators = [dict(operator_id=f"SIM-OP{k + 1}", name=n, shift="Day", home_wc_id=WC, hourly_wage=LABOUR_RATE) for k, n in enumerate(names)]
    skills = [dict(operator_id=o["operator_id"], wc_id=WC, skill_level=3 if k < 5 else 2) for k, o in enumerate(operators)]

    key = dict(product_family=FAMILY, seq=SEQ, wc_id=WC, kind="run")
    ids = list(ELEMENTS)
    elements = [dict(element_id=e, **key, element_no=k + 1, description=v[0], type=v[1], value_add=v[2], key_point=v[5],
                     predecessors=ids[k - 1] if k else "", std_wip=1.0) for k, (e, v) in enumerate(ELEMENTS.items())]
    trial_day = d0 - timedelta(days=3)
    study = dict(study_id=STUDY, **key, item_id="FG-PUMP-500", operator_id="SIM-OP1", observer="Industrial engineer", date=trial_day,
                 method="snapback", units_observed=1.0, rating_pct=100.0, allowance_pct=ALLOWANCE, status="Open", study_type="line trial",
                 element_ratings=format_map({e: v[3] for e, v in ELEMENTS.items() if v[3] != 100}),
                 notes="Line trial of the new pump bottle (simulated)")
    obs = [dict(study_id=STUDY, element_id=e, cycle_no=n + 1, seconds=sec, abnormal=(e, n + 1) in ABNORMAL,
                abnormal_reason=ABNORMAL.get((e, n + 1), ""), source="typed") for e, v in ELEMENTS.items() for n, sec in enumerate(v[4])]
    total = sum(ESTIMATES.values())
    provisional = dict(standard_id="STD-01", **key, version=1, allowance_pct=ALLOWANCE, standard_time_sec=total, crew_size=crew,
                       status="Provisional", effective_date=d0 - timedelta(days=10), proposed_by="Industrial engineer",
                       estimate_sec=total, element_estimates=format_map(ESTIMATES),
                       note="Estimate before the line trial: E1-E4 from a similar product, E5 estimated (simulated)")
    line = [dict(line_id=LINE, product_family=FAMILY, seq=SEQ, wc_id=WC, available_min_shift=AVAILABLE_SEC / 60.0, demand_per_shift=DEMAND,
                 element_id=e, station=k + 1, version=1, approved_by="Industrial engineer") for k, e in enumerate(ids)]
    rows = dict(suppliers=suppliers, items=items, bom=bom, work_centers=wcs, routings=routings, orders=orders, operators=operators,
                skills=skills, work_elements=elements, time_studies=[study], observations=obs, standards=[provisional], line_balance=line)
    empty = ("purchase_orders", "capacity_calendar", "shift_log", "hourly_output", "quality_events", "safety_events", "erp_variances",
             "countermeasures")
    return Dataset(settings=s, **{n: normalize(n, pd.DataFrame(r)) for n, r in rows.items()}, **{n: empty_table(n) for n in empty},
                   crew_options=save_options(empty_table("crew_options"), LINE, OPTIONS))
