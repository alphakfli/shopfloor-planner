"""Tests for finite-capacity scheduling, interactive load levelling, campaign batching, and trade-offs."""

from __future__ import annotations

from shopfloor.bom_mrp import run_mrp
from shopfloor.engine import Scenario, run
from shopfloor.sample import build_sample
from shopfloor.scheduler import ScheduleConfig, run_schedule


def test_campaign_batching_reduces_setup_hours():
    ds = build_sample()
    mrp = run_mrp(ds, ds.settings)
    base_s = run_schedule(ds, mrp, ds.settings, ScheduleConfig(batch_setups=False))
    camp_s = run_schedule(ds, mrp, ds.settings, ScheduleConfig(dispatch_rule="Setup / Colour Campaign", batch_setups=True))

    assert camp_s.kpis["total_setup_hours"] < base_s.kpis["total_setup_hours"]


def test_load_levelling_defers_high_slack_orders():
    ds = build_sample()
    mrp = run_mrp(ds, ds.settings)
    lev_s = run_schedule(ds, mrp, ds.settings, ScheduleConfig(level_load=True))
    ords = lev_s.orders.set_index("order_id")

    # Flexible Priority 3 order CO-2406 or CO-2408 has generous slack and is shifted later
    assert (ords["levelled_days"] > 0).any()
    assert ords.loc["CO-2408", "schedule_status"] == "On time"


def test_crew_rebalancing_and_tradeoff_matrix():
    ds = build_sample()
    base_res = run(ds, Scenario(name="Base case"))
    tm = base_res.levelling.tradeoff_matrix

    assert len(tm) == 7
    assert base_res.levelling.best_zero_cost_option != ""
    assert base_res.levelling.best_roi_option != ""
    assert len(base_res.levelling.rebalance_moves) >= 1

    # Full recovery achieves equal or higher OTD and fewer or equal late days than baseline
    b_row = tm.iloc[0]
    f_row = tm.iloc[-1]
    assert f_row["otd_pct"] >= b_row["otd_pct"]
    assert f_row["late_days"] <= b_row["late_days"]


def test_overtime_and_subcontract_levers():
    ds = build_sample()
    res = run(
        ds,
        Scenario(
            name="Recovery",
            level_load=True,
            batch_setups=True,
            rebalance_operators=True,
            overtime_cap_pct=75.0,
            subcontract_overflow=True,
            expedite_pos=True,
        ),
    )
    S = res.summary()
    assert S["otd_pct"] >= base_otd(ds)
    assert S["incremental_cost"] > 0


def base_otd(ds) -> float:
    return run(ds).summary()["otd_pct"]
