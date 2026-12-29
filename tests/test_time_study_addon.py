"""Time Study add-on: the spec's acceptance tests on the filling and packing sample line (simulated data)."""

from __future__ import annotations

from dataclasses import replace

import pandas as pd
import pytest

from shopfloor import crew_options as co
from shopfloor import standard_work as sw
from shopfloor.db import PlanStore, company_state_key
from shopfloor.engine import Scenario, run
from shopfloor.models import SCHEMA, validate_dataset
from shopfloor.sample_fillpack import FAMILY, LINE, OPTIONS, SEQ, STUDY, WC, build_fillpack_sample
from shopfloor.time_study import format_map, parse_map


@pytest.fixture(scope="module")
def fill():
    return build_fillpack_sample()


def _option(d, letter: str) -> dict:
    return sw.evaluate_crew(d, STUDY, co.options_for(d.crew_options, LINE).set_index("option_id").loc[f"{LINE}-{letter}"])


def _run_hours(d, actions=()) -> float:
    rt = sw.with_actions(d, list(actions)).routings.set_index(["product_family", "seq"])
    return float(rt.loc[(FAMILY, SEQ), "run_hours_per_unit"])


# ---- acceptance 1: the sample line gives the standard times and crew results of the spec's tables
def test_expected_standard_times(fill):
    assert not validate_dataset(fill)
    assert "simulated" in fill.settings.company
    res = sw.study_result(fill, STUDY)
    got = {r.element_id: (r.cycles_valid, round(r.observed_sec, 2), round(r.standard_sec, 2), r.cycles_needed)
           for r in res["elements"].itertuples()}
    assert got == {"E1": (10, 3.00, 3.36, 3), "E2": (9, 6.04, 6.43, 3), "E3": (10, 4.00, 4.70, 4), "E4": (10, 2.30, 2.58, 36),
                   "E5": (10, 7.00, 7.84, 3)}
    assert round(res["standard_sec"], 2) == 24.91
    info = sw.line_setup(fill, LINE)
    takt = info["available_min"] * 60 / info["demand"]
    assert takt == pytest.approx(6.0) and co.minimum_people(res["standard_sec"], takt) == 5


def test_expected_crew_comparison(fill):
    def shown(e):
        return (e["stations"], e["people"], round(e["line_cycle_sec"], 2), round(e["units_per_hour"]), e["units_per_shift"],
                round(e["units_per_labour_hour"], 1), round(e["balance_efficiency_pct"], 1), round(e["labour_cost_per_unit"], 3),
                e["meets_demand"])
    assert shown(_option(fill, "A")) == (5, 5, 7.84, 459, 3443, 91.8, 63.5, 0.240, False)
    assert shown(_option(fill, "B")) == (3, 5, 5.21, 691, 5184, 138.2, 95.7, 0.159, True)


# ---- acceptance 2: leaving out E2 cycle 7
def test_excluding_a_cycle_keeps_its_reason_on_record(fill):
    def e2(d):
        return sw.study_result(d, STUDY)["elements"].set_index("element_id").loc["E2"]
    all_in = replace(fill, observations=sw.flag_cycle(fill, STUDY, "E2", 7, ""))
    assert round(e2(all_in)["observed_sec"], 2) == 6.89 and e2(all_in)["cycles_valid"] == 10
    out = replace(all_in, observations=sw.flag_cycle(all_in, STUDY, "E2", 7, "dropped part"))
    assert round(e2(out)["observed_sec"], 2) == 6.04
    left_out = sw.study_result(out, STUDY)["abnormal"]
    assert left_out[["element_id", "cycle_no", "seconds", "abnormal_reason"]].values.tolist() == [["E2", 7, 14.5, "dropped part"]]


# ---- acceptance 3: E4 needs 26 more cycles, and it is the only warning
def test_e4_warns_that_26_more_cycles_are_needed(fill):
    w = sw.study_result(fill, STUDY)["warnings"]
    assert len(w) == 1 and w[0].startswith("E4") and "26 more cycles needed" in w[0]


# ---- acceptance 4 (saving side; Undo is in tests/test_stopwatch.py): ten laps save ten cycles
def _laps(n: int, bad: dict[int, str] | None = None) -> list[dict]:
    return [dict(seconds=2.0 + k / 10, reason=(bad or {}).get(k, ""), recorded_at=f"2026-12-29T10:00:{k:02d}.500Z") for k in range(n)]


def test_ten_laps_save_ten_cycles_once(fill):
    n0 = len(fill.observations)
    d = replace(fill, observations=sw.add_laps(fill, STUDY, "E4", _laps(10, {3: "machine stop"})))
    new = d.observations.iloc[n0:]
    assert len(new) == 10 and new["cycle_no"].tolist() == list(range(11, 21))
    assert (new["source"] == "stopwatch").all() and (new["recorded_at"] != "").all()
    assert new.loc[new["abnormal"], "abnormal_reason"].tolist() == ["machine stop"]
    again = sw.add_laps(d, STUDY, "E4", _laps(10))                       # the browser sends the same laps again
    assert len(again) == n0 + 10
    closed = replace(d, time_studies=d.time_studies.assign(status="Approved"))
    with pytest.raises(ValueError, match="no longer open"):
        sw.add_laps(closed, STUDY, "E4", _laps(1))


# ---- acceptance 5 and 6: only approval changes the schedule; the old version keeps its date
def test_only_an_approved_standard_changes_the_schedule(fill, tmp_path):
    store = PlanStore(tmp_path / "s.db")
    key = company_state_key(fill.settings.company)
    d = replace(fill, crew_options=co.save_options(fill.crew_options, LINE, OPTIONS, chosen=f"{LINE}-B"))
    before = run(d, Scenario(plan_actions=store.load_plan_actions(key))).schedule.orders

    row, act = sw.standard_action(d, STUDY)
    assert row["crew_size"] == 5 and row["version"] == 2 and row["estimate_sec"] == pytest.approx(24.07)
    did = store.save_draft(key, "Standard", [act])
    store.propose_draft(did, "Engineer")
    d = replace(d, standards=sw.add_standard(d.standards, dict(row, status="Proposed", draft_id=did)))
    waiting = run(d, Scenario(plan_actions=store.load_plan_actions(key))).schedule.orders
    pd.testing.assert_frame_equal(before, waiting)                       # a draft changes nothing
    assert _run_hours(d, store.load_plan_actions(key)) * 3600 == pytest.approx(7.0)
    assert sw.waiting_standard(d, FAMILY, SEQ, WC, "run")["standard_id"] == row["standard_id"]

    with pytest.raises(ValueError):
        store.decide_draft(did, True, "Engineer")                        # not by the person who proposed it
    store.decide_draft(did, True, "Plant manager")
    store.save_plan_actions(key, [act])
    info = {did: ("Approved", "Plant manager", None)}
    st, ts, changed = sw.sync_standards(d.standards, d.time_studies, info, d.settings.as_of_date)
    assert changed and ts.set_index("study_id").loc[STUDY, "status"] == "Approved"
    after = run(d, Scenario(plan_actions=store.load_plan_actions(key))).schedule.orders
    assert (after["scheduled_finish"] <= before["scheduled_finish"]).all() and (after["scheduled_finish"] < before["scheduled_finish"]).any()
    assert (before["schedule_status"] == "Late").any() and not (after["schedule_status"] == "Late").any()
    assert _run_hours(d, [act]) * 3600 == pytest.approx(5.208, abs=1e-4)

    by = st.set_index("version")
    assert by["status"].to_dict() == {1: "Retired", 2: "Approved"}
    assert by.loc[1, "effective_date"] == d.standards.set_index("version").loc[1, "effective_date"]
    assert by.loc[2, "effective_date"] == pd.Timestamp(d.settings.as_of_date)


def test_a_rejected_crew_change_leaves_the_approved_study_alone(fill):
    d = replace(fill, time_studies=fill.time_studies.assign(status="Approved"))
    row, _ = sw.standard_action(d, STUDY)
    d = replace(d, standards=sw.add_standard(d.standards, dict(row, status="Proposed", draft_id=4)))
    st, ts, _ = sw.sync_standards(d.standards, d.time_studies, {4: ("Rejected", "Boss", None)}, d.settings.as_of_date)
    assert ts["status"].tolist() == ["Approved"] and st["status"].tolist() == ["Provisional", "Rejected"]


def test_standards_saved_under_the_old_name_become_retired(fill):
    st, _, changed = sw.sync_standards(fill.standards.assign(status="Superseded"), fill.time_studies, {}, fill.settings.as_of_date)
    assert changed and st["status"].tolist() == ["Retired"]


# ---- line trial
def test_line_trial_estimate_against_timed(fill):
    reg = sw.standards_register(fill).iloc[0]
    assert reg["status"] == "Provisional" and reg["standard_sec"] == 24.07
    t = sw.trial_comparison(fill, STUDY).set_index("element_id")
    assert t.loc["E5", "estimate_sec"] == 7.0 and t.loc["E5", "standard_sec"] == pytest.approx(7.84)
    assert t.loc["E5", "diff_sec"] == pytest.approx(0.84) and t.loc["E5", "diff_pct"] == pytest.approx(12.0)
    assert t.loc["Total", "diff_sec"] == pytest.approx(24.9113 - 24.07, abs=1e-4)


def test_a_new_product_from_estimate_to_line(fill):
    blank = replace(fill, **{n: getattr(fill, n).iloc[0:0] for n in ("work_elements", "time_studies", "observations", "standards",
                                                                     "line_balance", "crew_options")})
    grid = pd.DataFrame([dict(element_id="", description="Load", type="manual", value_add="VA", estimate=4.0, rating=None, cycles="", abnormal=""),
                         dict(element_id="N2", description="Pack", type="manual", value_add="VA", estimate=6.0, rating=90, cycles="", abnormal="")])
    we, ids = sw.elements_from_grid(blank, FAMILY, SEQ, WC, "run", grid)
    assert len(we) == 2 and ids[1] == "N2"
    d = replace(blank, work_elements=we)
    row = sw.provisional_standard(d, FAMILY, SEQ, WC, dict(zip(ids, [4.0, 6.0], strict=True)), "IE")
    assert row["status"] == "Provisional" and row["estimate_sec"] == 10.0
    d = replace(d, standards=sw.add_standard(d.standards, row))
    header = dict(product_family=FAMILY, seq=SEQ, wc_id=WC, kind="run", operator_id="SIM-OP1", observer="IE", study_type="line trial",
                  date=pd.Timestamp("2026-11-23"), method="snapback", units_observed=1.0, rating_pct=100.0, allowance_pct=12.0, notes="")
    ts, ob, we, sid = sw.new_study_tables(d, header, grid.assign(element_id=ids), need_cycles=False)   # to time with the stopwatch
    d = replace(d, time_studies=ts, observations=ob, work_elements=we)
    assert len(ob) == 0 and sw.untimed_elements(d, sid) == ids
    d = replace(d, observations=sw.add_laps(d, sid, "N2", _laps(10)))
    assert sw.untimed_elements(d, sid) == ids[:1]
    assert sw.study_result(d, sid)["elements"]["rating_pct"].tolist() == [90.0]
    lb = sw.new_line(d, FAMILY, SEQ, WC, 450, 4500, "IE")
    assert lb["station"].tolist() == [1, 2] and sw.line_for_step(replace(d, line_balance=lb), FAMILY, SEQ)


# ---- crew options
def test_crew_option_rules(fill):
    secs = {"A": 4.0, "B": 6.0}
    e = co.evaluate_option([(["A"], 1), (["B"], 2)], secs, 3600, 900, 30)
    assert e["line_cycle_sec"] == 4.0 and e["units_per_shift"] == 900 and e["meets_demand"]   # 4 s and 6 / 2 = 3 s
    assert e["labour_cost_per_unit"] == pytest.approx(30 * 3 / 900)
    for bad in ([(["A"], 1)], [(["A", "B"], 0)], [(["A", "B"], 1), (["B"], 1)]):
        with pytest.raises(ValueError):
            co.evaluate_option(bad, secs, 3600, 900, 30)
    st = [(["E1", "E2"], 2), (["E3"], 1)]
    f = co.format_stations(st)
    assert co.parse_stations(f["elements"], f["people"]) == st
    with pytest.raises(ValueError):
        co.save_options(fill.crew_options, LINE, [OPTIONS[0]] * 5)
    assert co.order_warnings([(["E2"], 1), (["E1"], 1)], fill.work_elements) == ["E2 is before its predecessor E1"]


def test_fields_added_to_the_tables(tmp_path, fill):
    cols = {t: {c for c, *_ in SCHEMA[t]} for t in SCHEMA}
    assert {"source", "recorded_at"} <= cols["observations"]
    assert {"study_type", "element_ratings"} <= cols["time_studies"]
    assert {"status", "estimate_sec"} <= cols["standards"]
    assert cols["crew_options"] == {"option_id", "line_id", "name", "stations", "elements", "people", "labour_rate", "chosen"}
    store = PlanStore(tmp_path / "s.db")
    store.save_table("k", "crew_options", fill.crew_options)
    pd.testing.assert_frame_equal(store.load_table("k", "crew_options"), fill.crew_options)
    assert parse_map(format_map({"E2": 95, "E3": 105.5})) == {"E2": 95.0, "E3": 105.5}
