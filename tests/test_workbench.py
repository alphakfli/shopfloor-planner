"""Planning workbench: draft actions change the schedule as described; urgent order check; propose / approve rules."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from shopfloor.db import PlanStore
from shopfloor.engine import Scenario, run
from shopfloor.sample import build_sample
from shopfloor.workbench import Action, evaluate, movers, urgent_order_check, validate


@pytest.fixture(scope="module")
def data():
    return build_sample()


@pytest.fixture(scope="module")
def base(data):
    return evaluate(data)


def _order(ev, oid):
    return ev.schedule.orders.set_index("order_id").loc[oid]


def test_empty_draft_matches_the_engine(data, base):
    r = run(data)
    assert base.kpis["otd_pct"] == r.summary()["otd_pct"]
    assert base.kpis["penalty_exposure"] == r.summary()["penalty_exposure"]


def test_hold_delays_the_order(data, base):
    hold = date(2026, 12, 7)
    ev = evaluate(data, None, [Action("hold", {"order_id": "CO-2413", "date": hold.isoformat()})])
    ops = ev.schedule.operations
    assert (ops.loc[ops["order_id"] == "CO-2413", "start_date"].dropna() >= pd.Timestamp(hold)).all()


def test_rank_first_pulls_a_late_order_in(data, base):
    ev = evaluate(data, None, [Action("rank", {"order_id": "CO-2407", "rank": 1})])
    assert pd.Timestamp(_order(ev, "CO-2407")["scheduled_finish"]) < pd.Timestamp(_order(base, "CO-2407")["scheduled_finish"])
    mv = movers(base, ev)
    assert "CO-2407" in set(mv["order_id"])


def test_authorised_overtime_is_used_and_costed(data, base):
    ev = evaluate(data, None, [Action("overtime", {"wc_id": "WC-02", "date_from": "2026-11-23", "date_to": "2026-11-27",
                                                   "hours_per_day": 4, "weekdays_only": True})])
    assert ev.kpis["overtime_hours"] > base.kpis["overtime_hours"]
    assert ev.kpis["extra_cost"] > base.kpis["extra_cost"]
    used = ev.schedule.daily_wc_load
    assert used.loc[used["wc_id"] == "WC-02", "overtime_hours"].sum() <= 20 + 1e-6


def test_subcontract_sends_the_operation_out(data):
    ok = Action("subcontract", {"order_id": "CO-2407", "seq": 20})
    assert validate(ok, data) is None
    ev = evaluate(data, None, [ok])
    op = ev.schedule.operations
    row = op[(op["order_id"] == "CO-2407") & (op["seq"] == 20)]
    assert row["subcontract_hours"].sum() > 0
    bad = Action("subcontract", {"order_id": "CO-2407", "seq": 10})      # WC-01 is not subcontract-capable
    assert "cannot subcontract" in validate(bad, data)


def test_urgent_order_three_options(data):
    order = dict(order_id="CO-RUSH", customer="Harbour Stadium", product_family="Channel Letters", qty=4,
                 due_date="2026-12-04", priority=1, penalty_per_day=900, sell_price=22000)
    r = urgent_order_check(data, None, order)
    names = [o["name"] for o in r["options"]]
    assert names[:2] == ["Fit in free capacity", "Top priority"]
    free, top = r["options"][0], r["options"][1]
    assert free["others_later"] == 0                       # fitting in free capacity moves nobody
    assert top["finish"] <= free["finish"]
    assert r["quote_date"] is not None
    assert "CO-RUSH" in set(top["eval"].schedule.orders["order_id"])


def test_urgent_order_needs_an_existing_family(data):
    r = urgent_order_check(data, None, dict(order_id="X-1", customer="c", product_family="Neon Art", qty=1, due_date="2026-12-10"))
    assert "no routing" in r["error"]


def test_material_date_gates_an_urgent_order(data):
    mat = date(2026, 12, 3)
    ev = evaluate(data, None, [Action("urgent_order", dict(order_id="CO-MAT", customer="c", product_family="Wayfinding", qty=2,
                                                           due_date="2026-12-20", priority=1, material_ready=mat.isoformat()))])
    ops = ev.schedule.operations
    assert (ops.loc[ops["order_id"] == "CO-MAT", "start_date"].dropna() >= pd.Timestamp(mat)).all()


def test_propose_approve_rules(tmp_path, data):
    store = PlanStore(tmp_path / "wb.db")
    acts = [Action("rank", {"order_id": "CO-2407", "rank": 1}).to_dict()]
    did = store.save_draft("demo", "Pull in CO-2407", acts)
    with pytest.raises(ValueError):
        store.decide_draft(did, True, "Sam")              # not proposed yet
    store.propose_draft(did, "Alex")
    with pytest.raises(ValueError):
        store.decide_draft(did, True, "alex")             # proposer cannot approve
    store.decide_draft(did, True, "Sam", "ok", version_id=3)
    d = store.get_draft(did)
    assert d["status"] == "Approved" and d["proposed_by"] == "Alex" and d["decided_by"] == "Sam" and d["version_id"] == 3
    store.save_plan_actions("demo", acts)
    assert store.load_plan_actions("demo") == acts


def test_approved_decisions_stay_in_the_plan(data):
    acts = [Action("rank", {"order_id": "CO-2407", "rank": 1}).to_dict()]
    with_dec = run(data, Scenario(plan_actions=acts))
    without = run(data)
    f1 = pd.Timestamp(with_dec.schedule.orders.set_index("order_id").loc["CO-2407", "scheduled_finish"])
    f0 = pd.Timestamp(without.schedule.orders.set_index("order_id").loc["CO-2407", "scheduled_finish"])
    assert f1 < f0


def test_urgent_order_already_in_the_data_is_flagged(data):
    acts = [Action("urgent_order", dict(order_id="CO-2401", customer="c", product_family="Pylon Sign", qty=1,
                                        due_date=(data.settings.as_of_date + timedelta(days=20)).isoformat())).to_dict()]
    r = run(data, Scenario(plan_actions=acts))
    assert any("already exists" in w for w in r.plan_action_warnings)


def test_rerunning_a_published_plan_moves_no_frozen_job(data):
    """Publish, re-run locked to it, publish again: the frozen zone replays the published booking order exactly."""
    acts = [Action("urgent_order", dict(order_id="CO-NEW-19", customer="c", product_family="Channel Letters", qty=4,
                                        due_date="2026-12-07", priority=1, penalty_per_day=900)).to_dict(),
            Action("rank", {"order_id": "CO-NEW-19", "rank": 1}).to_dict()]
    frozen = None
    for _ in range(3):
        r = run(data, Scenario(plan_actions=acts, frozen_plan_ops=frozen, respect_frozen_zone=True))
        assert int((r.alerts["area"] == "Frozen Zone").sum()) == 0
        frozen = r.schedule.operations
