"""Kaizen & Standard Work, Step A: sample data, standards into the schedule, line balance and labour scenarios."""

from __future__ import annotations

from dataclasses import replace

import pandas as pd
import pytest

from shopfloor import standard_work as sw
from shopfloor.engine import Scenario, run
from shopfloor.models import validate_dataset
from shopfloor.sample import build_sample
from shopfloor.sample_boxplant import build_box_sample
from shopfloor.workbench import Action, describe, evaluate


@pytest.fixture(scope="module")
def box():
    return build_box_sample()


@pytest.fixture(scope="module")
def sign():
    return build_sample()


def test_both_samples_have_kaizen_data(box, sign):
    for d, n_studies in ((box, 4), (sign, 6)):
        assert not [i for i in validate_dataset(d) if i.severity == "error"]
        assert len(d.time_studies) == n_studies and len(d.work_elements) > 20
        assert set(d.observations["study_id"]) == set(d.time_studies["study_id"])
        assert d.labour_log["date"].nunique() == 80                     # 16 weeks of working days
        assert len(sw.lines(d)) == 1
    assert (sign.time_studies["status"] == "Approved").sum() == 3
    # approved sample standards are what the routing already holds, so the plan is unchanged
    for r in sw.standards_register(sign).query("status == 'Approved' and kind == 'run'").itertuples():
        assert r.standard_sec == pytest.approx(r.routing_sec)


def test_unstudied_steps_are_provisional(sign):
    reg = sw.standards_register(sign)
    assert (reg["status"] == "Provisional").sum() > 30
    assert reg.set_index("step").loc["Retail Rollout op 70 (WC-07)", "status"] == "Approved"


def test_an_approved_run_standard_updates_the_routing_and_the_schedule(sign):
    res = sw.study_result(sign, "TS-S04")                                # Wayfinding op 70, new fixture: 10% faster
    cmp_ = sw.compare_with_current(sign, "TS-S04")
    assert cmp_["change_pct"] == pytest.approx(-10.0)
    row, act = sw.standard_action(sign, "TS-S04")
    assert row["standard_time_sec"] == pytest.approx(res["standard_sec"]) and row["crew_size"] == 2
    a = Action.from_dict(act)
    assert "Wayfinding op 70" in describe(a)
    base, new = evaluate(sign), evaluate(sign, actions=[a])
    rt = new.data.routings.set_index(["product_family", "seq"]).loc[("Wayfinding", 70)]
    assert rt["run_hours_per_unit"] == pytest.approx(1.8 * 0.9)
    assert rt["labour_hours_per_unit"] == pytest.approx(1.8 * 0.9 * 2)
    hrs = lambda ev: ev.schedule.operations.query("product_family == 'Wayfinding' and seq == 70")["scheduled_hours"].sum()  # noqa: E731
    assert hrs(new) < hrs(base)


def test_a_setup_standard_scales_setups_and_the_changeover_matrix(box):
    row, act = sw.standard_action(box, "TS-B02")                         # RDC-1 SMED: 42 -> 26 min
    assert row["version"] == 2 and row["standard_time_sec"] == pytest.approx(26 * 60)
    assert act["params"]["setup_factor"] == pytest.approx(26 / 42, abs=1e-5)
    ev = evaluate(box, actions=[Action.from_dict(act)])
    rdc = ev.data.routings[ev.data.routings["wc_id"] == "RDC-1"]
    assert rdc["setup_hours"].tolist() == pytest.approx([0.85 * 26 / 42] * 2, abs=1e-3)   # 51 -> about 32 min
    mx = ev.data.changeover_matrix.set_index(["wc_id", "element"])["minutes"]
    assert mx[("RDC-1", "die")] == pytest.approx(25 * 26 / 42, abs=0.01)
    assert mx[("FFG-1", "size")] == 15                                    # other machines untouched
    base = evaluate(box)
    freed = sw.freed_capacity(base.schedule.daily_wc_load, ev.schedule.daily_wc_load, "RDC-1", box.settings.as_of_date)
    assert freed["hours_freed"].sum() > 0


def test_the_engine_applies_standards_in_force(box):
    _, act = sw.standard_action(box, "TS-B02")
    a = run(box, Scenario(plan_actions=[act]))
    b = run(box)
    assert a.schedule.kpis["total_setup_hours"] < b.schedule.kpis["total_setup_hours"]


def test_workbench_decisions_drive_the_standard_status(box):
    row, _ = sw.standard_action(box, "TS-B02")
    stds = sw.add_standard(box.standards, dict(row, status="Proposed", draft_id=7, proposed_by="Process engineer"))
    st, ts, changed = sw.sync_standards(stds, box.time_studies, {7: ("Pending", "", None)}, box.settings.as_of_date)
    assert not changed
    st, ts, changed = sw.sync_standards(stds, box.time_studies, {7: ("Approved", "Plant manager", None)}, box.settings.as_of_date)
    assert changed
    by = st.set_index("standard_id")
    assert by.loc[row["standard_id"], "status"] == "Approved" and by.loc[row["standard_id"], "approved_by"] == "Plant manager"
    assert by.loc["STD-01", "status"] == "Superseded"                    # the old RDC-1 setup standard, kept with its date
    assert ts.set_index("study_id").loc["TS-B02", "status"] == "Approved"
    st2, _, _ = sw.sync_standards(stds, box.time_studies, {7: ("Rejected", "Plant manager", None)}, box.settings.as_of_date)
    assert st2.set_index("standard_id").loc[row["standard_id"], "status"] == "Rejected"
    assert st2.set_index("standard_id").loc["STD-01", "status"] == "Approved"
    d = replace(box, standards=st)
    rt = sw.retraining_needed(replace(d, settings=replace(box.settings)))
    assert set(rt["wc_id"]) == {"RDC-1"} and len(rt) > 0


def test_scenario_2_line_rebalance_without_adding_a_person(box):
    info = sw.line_setup(box, "LN-BND")
    now = sw.evaluate_line(info["elements"], info["available_min"], info["demand"])
    assert now["takt_sec"] == pytest.approx(60.0) and now["metrics"]["over_takt"] == 0
    up = sw.evaluate_line(info["elements"], info["available_min"], info["demand"] * 1.2)
    assert up["takt_sec"] == pytest.approx(50.0)
    assert up["metrics"]["over_takt"] == 1 and up["stations"].set_index("station").loc[2, "over_takt"]
    fix = sw.evaluate_line(info["elements"], info["available_min"], info["demand"] * 1.2, use="auto")
    assert fix["metrics"]["stations"] == 3 and fix["metrics"]["over_takt"] == 0
    moved = {r.element_id for r in fix["elements"].itertuples() if r.station != info["elements"].set_index("element_id").loc[r.element_id, "station"]}
    assert moved == {"E5", "E6"}
    # the same moves made by hand are flagged as overrides, and stay within takt
    hand = sw.evaluate_line(info["elements"], info["available_min"], info["demand"] * 1.2, overrides={"E5": 1, "E6": 3})
    assert hand["metrics"]["over_takt"] == 0 and set(hand["elements"].query("overridden")["element_id"]) == {"E5", "E6"}


def test_a_line_standard_runs_at_the_bottleneck_with_one_person_per_station(box):
    row, act = sw.standard_action(box, "TS-B04")
    p = act["params"]
    assert row["crew_size"] == 3 and p["crew_size"] == 3
    assert p["run_hours_per_unit"] * 3600 == pytest.approx(59 / 250, abs=1e-4)     # bottleneck station 59 s per 250 boxes
    assert p["labour_hours_per_unit"] == pytest.approx(p["run_hours_per_unit"] * 3, rel=1e-5)


def test_a_rebalance_changes_the_crew_on_the_dispatch_list(sign):
    a = Action("crew", dict(product_family="Retail Rollout", seq=70, crew_size=3))
    res = run(sign, Scenario(plan_actions=[a.to_dict()]))
    rt = res.schedule.operations   # noqa: F841 - the plan still runs
    rts = sw.with_actions(sign, [a.to_dict()]).routings.set_index(["product_family", "seq"])
    assert rts.loc[("Retail Rollout", 70), "crew_size"] == 3
    assert rts.loc[("Retail Rollout", 70), "labour_hours_per_unit"] == pytest.approx(0.65 * 3 / 2)
    dl = res.dispatch_list
    assert "crew" in dl.columns
    kit = dl[dl["operation"] == "Snap-frame kitting & visual QC"]
    if len(kit):
        assert (kit["crew"] == 3).all()
    assert (dl[dl["wc_id"] == "WC-03"]["crew"] == 3).all()               # unchanged steps show the work centre's crew


def test_scenario_3_second_shift_efficiency_gap_and_training(box):
    perf = sw.labour_performance(box)
    by = sw.labour_summary(perf, ["wc_id", "shift"]).set_index(["wc_id", "shift"])
    assert by.loc[("SFG-1", "Afternoon"), "efficiency_pct"] == pytest.approx(82.0, abs=0.1)
    others = by.drop(index=("SFG-1", "Afternoon"))["efficiency_pct"]
    assert others.min() > 85
    drill = sw.operator_drilldown(box, perf, "SFG-1", "Afternoon")
    assert len(drill) and not drill["trained"].any()
    acts = sw.training_actions(box, drill, "SFG-1", "Afternoon")
    assert len(acts) == len(drill) and (acts["area"] == "Training").all()
    again = sw.training_actions(replace(box, actions=pd.concat([box.actions, acts], ignore_index=True)), drill, "SFG-1", "Afternoon")
    assert again.empty                                                    # not assigned twice


def test_labour_utilization_and_earned_hours(sign):
    perf = sw.labour_performance(sign)
    tot = sw.labour_summary(perf.assign(x=1), ["x"]).iloc[0]
    assert tot["utilization_pct"] == pytest.approx(perf["hours_on_standard"].sum() / perf["hours_paid"].sum() * 100, abs=0.1)
    r = perf.iloc[0]
    assert r["earned_hours"] == pytest.approx(r["good_units"] * r["std_labour_h_per_unit"], abs=1e-3)


def test_a_study_entered_in_the_app(sign):
    header = dict(product_family="Wayfinding", seq=70, wc_id="WC-07", kind="run", operator_id="OP-21", observer="IE",
                  date=pd.Timestamp("2026-11-23"), method="continuous", units_observed=1.0, rating_pct=110.0,
                  allowance_pct=12.0, notes="")
    grid = pd.DataFrame([
        dict(element_id="EL-BLD-01", description="", type="", value_add="", cycles="10 21 30.5 41 50", abnormal="2: dropped bracket"),
        dict(element_id="", description="New check", type="manual", value_add="VA", cycles="5, 5, 5", abnormal=""),
    ])
    ts, ob, we, sid = sw.new_study_tables(sign, header, grid)
    assert sid == "TS-07" and len(ts) == 7 and "New check" in set(we["description"])
    d = replace(sign, time_studies=ts, observations=ob, work_elements=we)
    res = sw.study_result(d, sid)
    e1 = res["elements"].set_index("element_id").loc["EL-BLD-01"]
    assert e1["observed_sec"] == pytest.approx((10 + 9.5 + 10.5 + 9) / 4)  # 11 s cycle left out
    assert list(res["abnormal"]["abnormal_reason"]) == ["dropped bracket"]
    with pytest.raises(ValueError):
        sw.new_study_tables(sign, header, grid.assign(cycles=""))
