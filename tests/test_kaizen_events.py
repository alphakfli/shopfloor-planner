"""Kaizen & Standard Work, Step B: kaizen events on an A3, sustain checks, portfolio, standard work documents, scenario 1."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from shopfloor import kaizen as kz
from shopfloor import standard_docs as sd
from shopfloor import standard_work as sw
from shopfloor.reports.standard_work import PDF_BUILDERS
from shopfloor.sample import build_sample
from shopfloor.sample_boxplant import build_box_sample
from shopfloor.workbench import Action, evaluate


@pytest.fixture(scope="module")
def box():
    return build_box_sample()


@pytest.fixture(scope="module")
def sign():
    return build_sample()


def _ev(d, eid):
    return d.kaizen_events.set_index("event_id").loc[eid].rename(eid).pipe(lambda s: pd.concat([pd.Series({"event_id": eid}), s]))


def test_three_events_per_company_with_a3_and_countermeasures(box, sign):
    for d in (box, sign):
        assert len(d.kaizen_events) == 3 and set(d.a3["event_id"]) == set(d.kaizen_events["event_id"])
        assert set(d.kaizen_events["event_type"]) <= set(kz.EVENT_TYPES)
    # each kaizen countermeasure is an action in the countermeasure log (the SQDCC board reads that log)
    cm = box.countermeasures
    assert set(cm.loc[cm["event_id"] == "KZ-01", "cm_id"]) == {"CM-03", "CM-04", "CM-05"}
    assert cm.set_index("cm_id").loc["CM-01", "event_id"] == "KZ-03"              # the board's glue action joins the event
    assert set(sign.countermeasures.loc[sign.countermeasures["event_id"] != "", "event_id"]) == {"KZ-02", "KZ-03"}


def test_countermeasures_entered_on_the_a3_go_into_the_log(box):
    ev = _ev(box, "KZ-03")
    rows = pd.DataFrame([dict(cm_id="CM-01", countermeasure="Quarantine lot GL-2611", root_cause="Glue lot GL-2611 low tack",
                              owner="Quality lead", due_date=None, status="Done", expected_effect=""),
                         dict(cm_id="", countermeasure="Tack test on every new glue lot", root_cause="No tack test on new lots",
                              owner="Quality lead", due_date=pd.Timestamp("2026-12-04"), status="Open", expected_effect="No bad lots used")])
    log = kz.add_countermeasures(box.countermeasures, ev, rows, box.settings.as_of_date)
    assert len(log) == len(box.countermeasures) + 1
    new = log[log["cm_id"] == "CM-07"].iloc[0]
    assert new["event_id"] == "KZ-03" and new["wc_id"] == "SFG-1" and new["tier"] == "Quality" and new["status"] == "Open"
    assert log.set_index("cm_id").loc["CM-01", "status"] == "Done"


def test_current_state_is_pulled_from_the_data(box, sign):
    rdc = kz.current_state_kpi(box, _ev(box, "KZ-01"))
    assert len(rdc) == 8 and 60 < rdc["value"].mean() < 75                        # job log: 68 min with sequencing losses
    feed = kz.current_state_kpi(box, _ev(box, "KZ-02"))
    assert feed["value"].max() > 2000                                              # the humid September spike
    pa = kz.pareto(box, "FFG-2")
    assert pa.iloc[0]["cause"] == "Feed jam" and pa["cum_pct"].iloc[-1] == pytest.approx(100.0)
    assert len(kz.current_state_kpi(sign, _ev(sign, "KZ-02"))) == 8
    ba = kz.before_after(box, _ev(box, "KZ-02"))
    assert ba["after_avg"] < 150 < ba["before_avg"]


def test_scenario_1_setup_kaizen_end_to_end(box):
    ev = _ev(box, "KZ-01")
    split = kz.smed_split(box, ev["study_before"], ev["study_after"])
    tot = split.groupby(["method", "smed"])["minutes"].sum()
    assert tot[("Before", "internal")] == pytest.approx(42.0, abs=0.1)
    assert tot[("After", "internal")] == pytest.approx(26.0, abs=0.1)
    assert "EL-RDC-17" in set(split.loc[split["smed"] == "external", "element_id"])   # staging moved outside the setup
    row, act = sw.standard_action(box, "TS-B02")
    base, new = evaluate(box), evaluate(box, actions=[Action.from_dict(act)])
    freed = sw.freed_capacity(base.schedule.daily_wc_load, new.schedule.daily_wc_load, "RDC-1", box.settings.as_of_date)
    assert freed["hours_freed"].iloc[:2].sum() > 0                                 # capacity freed in the next weeks
    assert kz.savings(ev) == pytest.approx(16 * ev["annual_volume"] * ev["savings_rate"], abs=1)


def test_sustain_checks_reopen_or_close_an_event(box):
    ev = _ev(box, "KZ-02")
    s = kz.sustain_status(ev, box.settings.as_of_date)
    assert list(s["checks"]["state"]) == ["Done", "Done", "Not yet"] and not s["slipped"]
    events = box.kaizen_events.copy()
    i = events.index[events["event_id"] == "KZ-02"][0]
    slipped = events.copy()
    slipped.at[i, "sustain_60"] = float(ev["target"]) + 0.6 * (float(ev["baseline"]) - float(ev["target"]))
    out, notes = kz.apply_sustain(slipped, box.settings.as_of_date)
    assert out.at[i, "status"] == "Running" and "reopened" in notes[0]
    held = events.copy()
    held.at[i, "sustain_90"] = 90.0
    out, notes = kz.apply_sustain(held, date(2027, 1, 5))
    assert out.at[i, "status"] == "Closed"
    due = kz.sustain_due(events, date(2027, 1, 5))
    assert list(due["check"]) == ["90 days"]


def test_portfolio_and_savings(box):
    pf = kz.portfolio(box).set_index("event_id")
    assert pf.loc["KZ-01", "annual_savings"] > 0 and pf.loc["KZ-03", "annual_savings"] == 0     # not measured yet
    assert pf.loc["KZ-01", "countermeasures_open"] == 2
    assert pf.loc["KZ-02", "kpi"] == "Downtime minutes per week"


def test_standard_work_documents_and_versions(sign):
    key = ("Retail Rollout", 70, "WC-07", "run")
    revs = sd.revisions(sign, *key)
    assert set(revs["doc_type"]) == set(sd.DOC_TYPES)
    wi = sd.content(sign, *key, doc_type="Work instruction")
    assert wi["revision"] == 2 and wi["approved_by"] == "Quality manager"
    old = sd.content(sign, *key, doc_type="Work instruction", on=date(2026, 11, 1))
    assert old["revision"] == 1                                                    # the one current on that date
    sws = sd.content(sign, *key)
    assert sws["total_sec"] == pytest.approx(1980.0, abs=0.5) and sws["takt_sec"] == pytest.approx(1125.0)
    assert list(sws["elements"]["step_no"]) == list(range(1, 7))
    for dt in sd.DOC_TYPES:
        assert PDF_BUILDERS[dt](sd.content(sign, *key, doc_type=dt))[:4] == b"%PDF"
    dr = sd.new_revision(sign.doc_revisions, *key, sd.DOC_TYPES, "Plant manager", "New fixture", date(2026, 11, 30), "STD-02", "TS-S02")
    new = dr[(dr["product_family"] == "Retail Rollout") & (dr["seq"] == 70)].groupby("doc_type")["revision"].max()
    assert new.to_dict() == {"Combination sheet": 2, "Standard work sheet": 2, "Work instruction": 3}
    last = dr.iloc[-1]
    assert last["approved_by"] == "Plant manager" and pd.Timestamp(last["revision_date"]) == pd.Timestamp("2026-11-30")
    with pytest.raises(ValueError):
        sd.new_revision(sign.doc_revisions, *key, sd.DOC_TYPES, " ", "x", date(2026, 11, 30))


def test_setup_documents_list_external_steps(box):
    c = sd.content(box, "", 0, "RDC-1", "setup", on=date(2026, 11, 23))
    assert c["revision"] == 1 and c["study_id"] == "TS-B01" and c["total_sec"] == pytest.approx(2520.0, abs=1)
    assert PDF_BUILDERS["Combination sheet"](c)[:4] == b"%PDF"
