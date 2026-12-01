"""Kaizen & Standard Work: time study maths, labour standards and line balancing on hand-checked examples."""

from __future__ import annotations

import pandas as pd
import pytest

from shopfloor.line_balance import (
    assign_stations,
    balance_metrics,
    precedence_violations,
    station_loads,
    takt_seconds,
    theoretical_min_stations,
)
from shopfloor.time_study import (
    abnormal_cycles,
    default_allowance_pct,
    earned_hours,
    efficiency_pct,
    element_standard,
    parse_cycles,
    required_cycles,
    snapback_from_continuous,
    std_labour_hours_per_unit,
    study_summary,
    utilization_pct,
)


def _obs(eid: str, secs: list[float], bad: dict[int, str] | None = None) -> pd.DataFrame:
    bad = bad or {}
    return pd.DataFrame([dict(element_id=eid, cycle_no=i + 1, seconds=s, abnormal=(i + 1) in bad,
                              abnormal_reason=bad.get(i + 1, "")) for i, s in enumerate(secs)])


def test_standard_time_on_a_hand_checked_example():
    # 10 valid cycles averaging 20.0 s, one dropped part at 45 s left out; rated 110%, allowances 12%
    secs = [19, 21, 20, 20, 22, 18, 20, 21, 19, 20, 45]
    r = element_standard("E1", _obs("E1", secs, {11: "Dropped part"}), rating_pct=110, allowance_pct=12)
    assert r.observed_sec == pytest.approx(20.0)
    assert r.normal_sec == pytest.approx(22.0)            # 20 x 110 / 100
    assert r.standard_sec == pytest.approx(24.64)         # 22 x 1.12
    assert r.cycles_valid == 10 and r.cycles_abnormal == 1
    assert r.abnormal == [(11, 45.0, "Dropped part")]


def test_default_allowances_are_12_pct():
    assert default_allowance_pct() == 12.0
    r = element_standard("E1", _obs("E1", [10.0] * 10))
    assert r.standard_sec == pytest.approx(11.2)


def test_abnormal_cycles_are_excluded_and_listed_with_reasons():
    o = pd.concat([_obs("A", [5, 5, 5, 30], {4: "Machine fault"}), _obs("B", [8, 8, 60, 8], {3: "Dropped part"})])
    s = study_summary(o)
    assert s.set_index("element_id")["observed_sec"].to_dict() == {"A": 5.0, "B": 8.0}
    ab = abnormal_cycles(o)
    assert list(zip(ab["element_id"], ab["abnormal_reason"], strict=False)) == [("A", "Machine fault"), ("B", "Dropped part")]


def test_sample_size_check():
    # mean 20, s = 2 -> n = (1.96 x 2 / (0.05 x 20))^2 = 15.37 -> 16 cycles
    cycles = [17, 23, 18, 22, 20, 20, 17, 23, 18, 22]
    s = pd.Series(cycles, dtype=float)
    expected = (1.96 * s.std(ddof=1) / (0.05 * s.mean())) ** 2
    assert required_cycles(cycles) == int(-(-expected // 1))
    r = element_standard("E", _obs("E", cycles))
    assert not r.enough_cycles                          # 10 timed, more needed
    assert element_standard("E", _obs("E", [20.0] * 10)).enough_cycles


def test_pasting_and_continuous_timing():
    assert parse_cycles("12.5, 13\n12.8\t13.1; x") == [12.5, 13.0, 12.8, 13.1]
    assert snapback_from_continuous([10, 21, 30.5]) == [10.0, 11.0, 9.5]


def test_labour_standards():
    lh = std_labour_hours_per_unit(36.0, 2)             # 36 s x 2 people = 0.02 h
    assert lh == pytest.approx(0.02)
    eh = earned_hours(400, lh)
    assert eh == pytest.approx(8.0)
    assert efficiency_pct(eh, 10.0) == pytest.approx(80.0)
    assert utilization_pct(7.0, 8.0) == pytest.approx(87.5)
    assert efficiency_pct(1.0, 0.0) == 0.0


def test_takt_and_minimum_stations():
    assert takt_seconds(450, 900) == 30.0                # 450 min x 60 / 900 units
    assert theoretical_min_stations(100, 30) == 4
    assert theoretical_min_stations(90, 30) == 3


ELEMENTS = pd.DataFrame([
    dict(element_id="A", seconds=12, predecessors=""),
    dict(element_id="B", seconds=8, predecessors="A"),
    dict(element_id="C", seconds=15, predecessors="A"),
    dict(element_id="D", seconds=10, predecessors="B, C"),
    dict(element_id="E", seconds=6, predecessors="D"),
])


def test_balancing_never_exceeds_takt_and_keeps_precedence():
    a = assign_stations(ELEMENTS, 30)
    st_of = dict(zip(a["element_id"], a["station"], strict=False))
    assert st_of == {"A": 1, "C": 1, "B": 2, "D": 2, "E": 2}     # largest candidate first: C before B
    el, st = station_loads(a, 30)
    assert not st["over_takt"].any() and not el["overridden"].any()
    assert precedence_violations(el) == []
    m = balance_metrics(st, 30)
    assert m["stations"] == 2 and m["theoretical_min"] == 2
    assert m["efficiency_pct"] == pytest.approx(51 / 60 * 100, abs=0.1)
    assert m["balance_delay_pct"] == pytest.approx(100 - m["efficiency_pct"], abs=0.1)


def test_overrides_beyond_takt_are_flagged():
    a = assign_stations(ELEMENTS, 30)
    el, st = station_loads(a, 30, overrides={"B": 1})
    assert el.set_index("element_id").loc["B", "overridden"]
    s1 = st.set_index("station").loc[1]
    assert s1["seconds"] == 35 and s1["over_takt"] and s1["bottleneck"]
    assert balance_metrics(st, 30)["over_takt"] == 1


def test_an_element_longer_than_takt_gets_its_own_station():
    a = assign_stations(pd.DataFrame([dict(element_id="X", seconds=40, predecessors=""),
                                      dict(element_id="Y", seconds=10, predecessors="X")]), 30)
    assert dict(zip(a["element_id"], a["station"], strict=False)) == {"X": 1, "Y": 2}
