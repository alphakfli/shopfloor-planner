"""Second sample company (Cedarline Box Co., corrugated sheet plant): data, changeovers, plant KPIs, scenarios 3 and 4."""

from __future__ import annotations

from dataclasses import replace

import pandas as pd
import pytest

from shopfloor.changeover import DEFAULT_MATRIX, setup_breakdown, setup_minutes
from shopfloor.models import normalize, validate_dataset
from shopfloor.order_followup import confirmation_queue, repromise
from shopfloor.order_promise import CONFIRMED_STATUSES, order_book
from shopfloor.plant_kpis import crew_coverage, plant_kpis
from shopfloor.sample import build_sample
from shopfloor.sample_boxplant import FAMILIES, build_box_sample
from shopfloor.workbench import Action, evaluate


@pytest.fixture(scope="module")
def box():
    return build_box_sample()


@pytest.fixture(scope="module")
def box_ev(box):
    return evaluate(box)


def test_the_sheet_plant_is_a_complete_dataset(box):
    assert box.settings.company == "Cedarline Box Co."
    assert not [i for i in validate_dataset(box) if i.severity == "error"]
    assert len(box.work_centers) == 7 and len(box.customers) == 40 and len(box.operators) == 24
    assert len(box.sku_specs) == 300
    assert 1500 <= len(box.order_lines) <= 2000
    assert len(box.job_log) > 2000 and 500 <= (box.shift_log["downtime_min"] > 0).sum() <= 800
    assert len(box.quality_events) == 60


def test_the_sign_shop_sample_is_unchanged():
    sign = build_sample()
    assert sign.settings.company == "Northstar Custom Signs & Graphics"
    assert sign.job_log.empty and sign.sku_specs.empty
    assert evaluate(sign).kpis["otd_pct"] == 81.2


def test_routings_respect_work_centre_types(box):
    first_wc = {fam: ws[0] for fam, (_, ws) in FAMILIES.items()}
    fam = box.items.set_index("item_id")["product_family"]
    for r in box.sku_specs.itertuples():
        wc = first_wc[fam[r.item_id]]
        if r.style in ("RSC", "HSC"):
            assert wc.startswith("FFG")
        else:
            assert wc in ("RDC-1", "FDC-1"), r.item_id   # no die-cut item on a folder-gluer only
        assert bool(r.die_id) == (wc in ("RDC-1", "FDC-1"))


def test_setup_is_the_sum_of_the_changed_elements():
    mx = DEFAULT_MATRIX
    a = dict(item_id="A", length_in=12, width_in=10, depth_in=8, flute="C", wall="Single", inks="Yellow, Black", plate_id="P1", die_id="")
    b = dict(a, item_id="B", length_in=14, inks="Yellow, Reflex blue", plate_id="P2")
    br = setup_breakdown(a, b, "FFG-1", mx)
    # size 15 + plates 2 stations x 10 + Reflex blue replaces Black (dark to light) 20; Yellow stays on its station
    assert br == {"size": 15, "plate_per_station": 20, "ink_dark_to_light": 20}
    assert setup_minutes(a, dict(a), "FFG-1", mx) == 5                                  # same SKU: repeat run only
    dw = dict(b, item_id="DW", wall="Double", flute="BC")
    assert "wall" in setup_breakdown(b, dw, "FFG-1", mx) and "flute" not in setup_breakdown(b, dw, "FFG-1", mx)
    d1 = dict(a, die_id="D1", inks="")
    d2 = dict(d1, item_id="C", die_id="D2")
    assert setup_breakdown(d1, d2, "RDC-1", mx) == {"die": 25}
    assert setup_minutes(d1, d2, "RDC-1", mx, new_tooling=True) == 55                     # +30 first-piece approval
    assert setup_breakdown(d1, d2, "FDC-1", mx) == {"die": 30}                           # no print stations on FDC-1


def test_crew_coverage_flags_the_missing_setup_operator(box):
    cc = crew_coverage(box)
    gaps = cc[cc["gap"] > 0]
    assert list(zip(gaps["wc_id"], gaps["shift"], strict=False)) == [("SFG-1", "Afternoon")]


# ---------------------------------------------------------------- plant KPIs on a 10-order test set
def test_plant_kpis_match_a_hand_calculation(box):
    rows = [  # order date, promise, shipped, qty shipped (of 1000)
        ("11-02", "11-09", "11-09", 1000), ("11-02", "11-09", "11-10", 1000), ("11-03", "11-10", "11-10", 900),
        ("11-03", "11-12", "11-11", 1000), ("11-04", "11-11", "11-11", 1000), ("11-04", "11-13", "11-13", 1000),
        ("11-05", "11-12", "11-16", 1000), ("11-05", "11-12", "11-12", 1000), ("11-06", "11-13", "11-13", 1000),
        ("11-06", "11-16", "11-16", 1000)]
    so = normalize("sales_orders", pd.DataFrame([dict(order_id=f"O{i}", customer_id="BC-01", order_date=f"2026-{r[0]}")
                                                  for i, r in enumerate(rows, 1)]))
    ol = normalize("order_lines", pd.DataFrame([dict(order_id=f"O{i}", line_no=1, item_id="BX-0001", qty=1000, promise_date=f"2026-{r[1]}",
                                                      shipped_date=f"2026-{r[2]}", shipped_qty=r[3], line_status="Closed")
                                                 for i, r in enumerate(rows, 1)]))
    sl = normalize("shift_log", pd.DataFrame([
        dict(date="2026-11-09", shift="Day", wc_id="FFG-1", planned_hours=8, actual_hours=8, downtime_min=48, downtime_reason="Feed jam"),
        dict(date="2026-11-09", shift="Day", wc_id="FFG-1", planned_hours=0, actual_hours=0, downtime_min=48, downtime_reason="Ink"),
        dict(date="2026-11-09", shift="Afternoon", wc_id="FFG-1", planned_hours=8, actual_hours=8, downtime_min=0),
        dict(date="2026-11-14", shift="Day", wc_id="FFG-1", planned_hours=0, actual_hours=4, overtime_hours=4)]))
    jl = normalize("job_log", pd.DataFrame([dict(job_id="J1", wc_id="FFG-1", start="2026-11-09 06:00", setup_min=60, run_min=240,
                                                  good_pcs=9000, waste_pcs=300)]))
    d = replace(box, sales_orders=so, order_lines=ol, shift_log=sl, job_log=jl)
    k = plant_kpis(d)
    assert (k.otif, k.on_time, k.in_full, k.orders_shipped) == (70.0, 80.0, 90.0, 10)
    assert k.lead_time_days == 5.7          # 5+6+5+6+5+7+7+5+5+6 working days / 10
    assert k.uptime == 90.0                 # (960 - 96) / 960 scheduled minutes
    assert k.waste_pct == 3.23              # 300 / 9,300 pieces
    assert k.productivity == 600            # 9,000 good / (5 h x crew 3)
    assert k.overtime_pct == 25.0           # 4 h / 16 regular hours


def test_sample_plant_kpis_show_the_planted_gaps(box):
    k = plant_kpis(box)
    assert 70 <= k.otif <= 92 and k.uptime < 93
    setup = k.setup_by_wc.set_index("wc_id")["avg_setup_min"]
    assert setup["RDC-1"] > 35 and setup["FFG-1"] > 25        # both above target: room for the sequencing levers


# ---------------------------------------------------------------- demo scenarios 3 and 4
def test_scenario_3_late_die_repromise_and_revised_confirmation(box, box_ev):
    book = order_book(box, box.sales_orders, box.order_lines, box_ev.schedule.orders)
    late = book[book["at_risk"] & book["risk_cause"].str.contains("DIE-")]
    assert len(late) == 2 and late["status"].isin(CONFIRMED_STATUSES).all()
    ol, log, ev = box.order_lines, box.promise_log, box.order_events
    for r in late.itertuples():
        out = repromise(ol, log, ev, r.order_id, int(r.line_no), pd.Timestamp(r.planned_ship).date(), "Material shortage", "Planner A")
        ol, log, ev = out["order_lines"], out["promise_log"], out["order_events"]
    after = order_book(box, box.sales_orders, ol, box_ev.schedule.orders)
    assert not (after["at_risk"] & after["risk_cause"].str.contains("DIE-")).any()
    q = confirmation_queue(box.sales_orders, ol, log, ev).set_index("order_id")
    assert all(q.loc[o, "kind"] == "Revised confirmation" for o in late["order_id"])


def test_scenario_4_feed_jams_lead_the_ffg2_downtime(box):
    k = plant_kpis(box, start=pd.Timestamp("2026-08-31").date(), end=box.settings.as_of_date)
    dt = k.downtime_weekly
    ffg2 = dt[dt["wc_id"] == "FFG-2"].groupby("downtime_reason")["downtime_min"].sum().sort_values(ascending=False)
    assert ffg2.index[0] == "Feed jam" and ffg2.iloc[0] / ffg2.sum() > 0.5
    humid = dt[(dt["wc_id"] == "FFG-2") & (dt["downtime_reason"] == "Feed jam") & (dt["week"] <= pd.Timestamp("2026-09-21"))]
    dry = dt[(dt["wc_id"] == "FFG-2") & (dt["downtime_reason"] == "Feed jam") & (dt["week"] >= pd.Timestamp("2026-10-05"))]
    assert humid["downtime_min"].sum() > 3 * dry["downtime_min"].sum()     # the spike is in the humid weeks


# ---------------------------------------------------------------- step 2: sequencing levers and alternate machines
def test_scenario_1_sequencing_levers_cut_setup_on_rdc1(box, box_ev):
    from datetime import date

    from shopfloor.changeover import matrix_dict, sequence_setups
    from shopfloor.sequencing import lever_actions, lever_options

    res = lever_options(box, box_ev, "RDC-1", date(2026, 11, 30))
    sm = res["summary"].set_index("lever")
    assert sm.loc["current", "saved_min"] == 0 and sm.loc["combined", "saved_min"] > 0
    assert sm.loc["combined", "setup_min"] <= min(sm.loc[x, "setup_min"] for x in ("colour", "size", "flute_wall"))
    assert bool(sm.loc["guarded", "safe"])                         # the guarded lever never makes a job late
    run = res["runs"]["combined"]
    # each job's setup is the matrix sum for the job before it
    assert run["setup_min"].tolist() == sequence_setups(run["item_id"].tolist(), box.sku_specs, "RDC-1", matrix_dict(box.changeover_matrix))
    acts = lever_actions(run, "RDC-1", "combined")
    assert len(acts) == len(run) and all(a["kind"] == "pin" and a["params"]["wc_id"] == "RDC-1" for a in acts)
    ev2 = evaluate(box, None, [Action.from_dict(a) for a in acts])
    assert ev2.kpis["orders_late"] <= box_ev.kpis["orders_late"]   # the plan with the new sequence keeps its dates


def test_scenario_2_monday_rush_moves_jobs_to_ffg2(box, box_ev):
    from datetime import date

    from shopfloor.sequencing import move_candidates
    from shopfloor.workbench import validate

    mc = move_candidates(box, box_ev, "FFG-1", date(2026, 11, 23))
    late = mc[mc["status"] == "Late"]
    assert len(late) >= 5 and (~late["can_run"]).any() and late["can_run"].sum() >= 3   # some too big for FFG-2's 50 in
    movable = late[late["can_run"]]["order_id"].tolist()
    moved = evaluate(box, None, [Action("move_wc", dict(order_id=o, from_wc="FFG-1", to_wc="FFG-2")) for o in movable])
    assert moved.kpis["orders_late"] < box_ev.kpis["orders_late"] and moved.kpis["extra_cost"] == 0
    ot = evaluate(box, None, [Action("overtime", dict(wc_id="FFG-1", date_from="2026-11-23", date_to="2026-11-28", hours_per_day=4,
                                                      weekdays_only=False))])
    assert ot.kpis["orders_late"] < box_ev.kpis["orders_late"] and ot.kpis["extra_cost"] > 0    # the overtime alternative costs money
    too_big = late[~late["can_run"]]["order_id"].iloc[0]
    assert "blank" in validate(Action("move_wc", dict(order_id=too_big, from_wc="FFG-1", to_wc="FFG-2")), box)
    assert "department" in validate(Action("move_wc", dict(order_id=movable[0], from_wc="FFG-1", to_wc="RDC-1")), box)
