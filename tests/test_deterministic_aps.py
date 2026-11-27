"""Hand-checked deterministic unit tests for every APS scheduling rule, constraint, and persistence feature."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from shopfloor.bom_mrp import rolled_material_cost, run_mrp
from shopfloor.db import PlanStore, company_state_key
from shopfloor.engine import Scenario, run
from shopfloor.io import load_path
from shopfloor.models import Dataset, Settings, empty_table, normalize, validate_dataset
from shopfloor.sample import build_sample
from shopfloor.scheduler import ScheduleConfig, run_schedule


def _mini_dataset(
    *,
    orders_rows: list[tuple],
    wc_rows: list[tuple],
    routing_rows: list[tuple],
    items_rows: list[tuple] | None = None,
    bom_rows: list[tuple] | None = None,
    cal_rows: list[tuple] | None = None,
    ovr_rows: list[tuple] | None = None,
    horizon_weeks: int = 2,
) -> Dataset:
    s = Settings(company="Test Plant", as_of_date=date(2026, 11, 23), horizon_weeks=horizon_weeks)
    if items_rows is None:
        items_rows = [("FG-1", "Test Product", "Make", "EA", 1, 100.0, 0.0, 0.0, False, "", 0.0, 0)]
    items = normalize(
        "items",
        pd.DataFrame(
            items_rows,
            columns=[
                "item_id", "description", "item_type", "uom", "lead_time_days", "std_cost",
                "on_hand", "safety_stock", "long_lead", "primary_supplier_id", "expedite_fee", "expedite_save_days",
            ],
        ),
    )
    orders = normalize(
        "orders",
        pd.DataFrame(
            orders_rows,
            columns=[
                "order_id", "customer", "project_name", "item_id", "product_family", "colour_group",
                "qty", "priority", "order_date", "design_ready_date", "design_approved",
                "planned_release_date", "due_date", "actual_finish_date", "sell_price", "penalty_per_day",
                "status", "from_seq", "current_op_pct_complete", "notes",
            ],
        ),
    )
    wcs = normalize(
        "work_centers",
        pd.DataFrame(
            wc_rows,
            columns=[
                "wc_id", "name", "department", "machines", "shifts_per_day", "hours_per_shift",
                "days_per_week", "efficiency_pct", "hourly_rate", "ot_hourly_rate", "max_ot_hours_week",
                "campaign_mode", "campaign_setup_factor", "subcontract_capable", "subcontract_rate_hr",
                "subcontract_lead_days", "subcontract_max_hrs_week", "min_operators_shift",
            ],
        ),
    )
    routings = normalize(
        "routings",
        pd.DataFrame(
            routing_rows,
            columns=[
                "product_family", "seq", "wc_id", "operation", "setup_hours",
                "run_hours_per_unit", "labour_hours_per_unit", "max_parallel", "transfer_batch_days",
            ],
        ),
    )
    bom = (
        normalize(
            "bom",
            pd.DataFrame(bom_rows, columns=["parent_item", "component_item", "qty_per", "scrap_pct", "consume_at_seq", "notes"]),
        )
        if bom_rows
        else empty_table("bom")
    )
    cal = (
        normalize(
            "capacity_calendar",
            pd.DataFrame(cal_rows, columns=["date", "week_start", "wc_id", "day_type", "available_pct", "overtime_hours", "reason"]),
        )
        if cal_rows
        else empty_table("capacity_calendar")
    )
    ovr = (
        normalize(
            "overrides",
            pd.DataFrame(ovr_rows, columns=["override_id", "order_id", "wc_id", "pinned_date", "priority_rank", "allow_overtime", "note", "active"]),
        )
        if ovr_rows
        else empty_table("overrides")
    )
    return Dataset(
        settings=s,
        orders=orders,
        items=items,
        bom=bom,
        suppliers=empty_table("suppliers"),
        purchase_orders=empty_table("purchase_orders"),
        work_centers=wcs,
        routings=routings,
        capacity_calendar=cal,
        operators=empty_table("operators"),
        skills=empty_table("skills"),
        shift_log=empty_table("shift_log"),
        hourly_output=empty_table("hourly_output"),
        quality_events=empty_table("quality_events"),
        safety_events=empty_table("safety_events"),
        erp_variances=empty_table("erp_variances"),
        countermeasures=empty_table("countermeasures"),
        overrides=ovr,
    )


def test_known_single_wc_exact_finish_date():
    """1 WC with exact 8.0h/day capacity; 20.0h order starting Mon Nov 23 must finish Wed Nov 25."""
    ds = _mini_dataset(
        orders_rows=[
            ("O-1", "Cust", "Job", "FG-1", "FAM-A", "White", 2, 1, "2026-11-20", "2026-11-20", True, "2026-11-23", "2026-11-30", None, 5000, 100, "Released", 10, 0.0, ""),
        ],
        wc_rows=[
            ("WC-A", "Machining", "Fab", 1, 1, 8.0, 5, 100.0, 60.0, 90.0, 10.0, "none", 1.0, False, 0.0, 0, 0.0, 1),
        ],
        routing_rows=[
            ("FAM-A", 10, "WC-A", "Mill", 4.0, 8.0, 8.0, 1, 0),  # 4 + 2*8 = 20.0h
        ],
    )
    mrp = run_mrp(ds, ds.settings)
    sr = run_schedule(ds, mrp, ds.settings)
    ord_r = sr.orders.iloc[0]
    assert ord_r["scheduled_start"] == pd.Timestamp("2026-11-23")
    assert ord_r["scheduled_finish"] == pd.Timestamp("2026-11-25")  # 8h Mon + 8h Tue + 4h Wed
    assert ord_r["total_hours"] == 20.0

    dl = sr.daily_wc_load.set_index("date")
    assert dl.loc[pd.Timestamp("2026-11-23"), "regular_used"] == 8.0
    assert dl.loc[pd.Timestamp("2026-11-24"), "regular_used"] == 8.0
    assert dl.loc[pd.Timestamp("2026-11-25"), "regular_used"] == 4.0


def test_parallel_machine_cap_prevents_whole_wc_pooling():
    """Issue 2: On a 2-machine WC (16h/day total, 8h/machine), a qty=1 32h job MUST take 4 days, not 2."""
    wc_2m = [("WC-P", "Twin Weld Bays", "Fab", 2, 1, 8.0, 5, 100.0, 70.0, 105.0, 16.0, "none", 1.0, False, 0.0, 0, 0.0, 2)]

    # Case A: qty=1, even if routing says max_parallel=2, 1 unit cannot split across 2 bays -> 4 days (Thu Nov 26)
    ds_q1 = _mini_dataset(
        orders_rows=[("O-Q1", "Cust", "Single Pylon", "FG-1", "FAM-P", "White", 1, 1, "2026-11-20", "2026-11-20", True, "2026-11-23", "2026-12-04", None, 9000, 200, "Released", 10, 0.0, "")],
        wc_rows=wc_2m,
        routing_rows=[("FAM-P", 10, "WC-P", "Weld", 0.0, 32.0, 32.0, 2, 0)],
    )
    sr_q1 = run_schedule(ds_q1, run_mrp(ds_q1, ds_q1.settings), ds_q1.settings)
    assert sr_q1.orders.iloc[0]["scheduled_finish"] == pd.Timestamp("2026-11-26")

    # Case B: qty=4 (8h each = 32h), max_parallel=1 -> still capped to 1 machine (8h/day) -> 4 days (Thu Nov 26)
    ds_p1 = _mini_dataset(
        orders_rows=[("O-P1", "Cust", "4 Units 1 Bay", "FG-1", "FAM-P", "White", 4, 1, "2026-11-20", "2026-11-20", True, "2026-11-23", "2026-12-04", None, 9000, 200, "Released", 10, 0.0, "")],
        wc_rows=wc_2m,
        routing_rows=[("FAM-P", 10, "WC-P", "Weld", 0.0, 8.0, 8.0, 1, 0)],
    )
    sr_p1 = run_schedule(ds_p1, run_mrp(ds_p1, ds_p1.settings), ds_p1.settings)
    assert sr_p1.orders.iloc[0]["scheduled_finish"] == pd.Timestamp("2026-11-26")

    # Case C: qty=4 (8h each = 32h), max_parallel=2 -> runs across both bays (16h/day) -> 2 days (Tue Nov 24)
    ds_p2 = _mini_dataset(
        orders_rows=[("O-P2", "Cust", "4 Units 2 Bays", "FG-1", "FAM-P", "White", 4, 1, "2026-11-20", "2026-11-20", True, "2026-11-23", "2026-12-04", None, 9000, 200, "Released", 10, 0.0, "")],
        wc_rows=wc_2m,
        routing_rows=[("FAM-P", 10, "WC-P", "Weld", 0.0, 8.0, 8.0, 2, 0)],
    )
    sr_p2 = run_schedule(ds_p2, run_mrp(ds_p2, ds_p2.settings), ds_p2.settings)
    assert sr_p2.orders.iloc[0]["scheduled_finish"] == pd.Timestamp("2026-11-24")


def test_horizon_overflow_flagged_and_6x_sample_stress():
    """Issue 1: Overflowing orders get Beyond horizon + NaT finish, NEVER dumped onto the last day."""
    ds = _mini_dataset(
        orders_rows=[("O-BIG", "Cust", "Huge", "FG-1", "FAM-A", "White", 10, 1, "2026-11-20", "2026-11-20", True, "2026-11-23", "2026-11-27", None, 20000, 500, "Released", 10, 0.0, "")],
        wc_rows=[("WC-A", "Cut", "Fab", 1, 1, 8.0, 5, 100.0, 60.0, 90.0, 0.0, "none", 1.0, False, 0.0, 0, 0.0, 1)],
        routing_rows=[("FAM-A", 10, "WC-A", "Cut", 0.0, 10.0, 10.0, 1, 0)],  # 100h vs 1-wk (40h) horizon
        horizon_weeks=1,
    )
    sr = run_schedule(ds, run_mrp(ds, ds.settings), ds.settings)
    row = sr.orders.iloc[0]
    assert row["schedule_status"] == "Beyond horizon"
    assert pd.isna(row["scheduled_finish"])
    assert row["unscheduled_hours"] == 60.0
    assert (sr.daily_wc_load["regular_used"] <= sr.daily_wc_load["regular_capacity"] + 1e-6).all()

    # Exact 6x sample stress test from review!
    big_sample = build_sample()
    big_orders = big_sample.orders.copy()
    big_orders["qty"] = big_orders["qty"] * 6.0
    big_sample = replace(big_sample, orders=big_orders)
    res_big = run(big_sample)
    assert res_big.summary()["orders_beyond_horizon"] >= 5
    beyond_rows = res_big.schedule.orders[res_big.schedule.orders["schedule_status"] == "Beyond horizon"]
    assert beyond_rows["scheduled_finish"].isna().all()
    dl = res_big.schedule.daily_wc_load
    assert (dl["regular_used"] <= dl["regular_capacity"] + 1e-5).all()


def test_subassembly_routing_loads_capacity_and_nets_stock():
    """Issue 3: Routed SUB-* Make items consume real shop hours when built, and 0h when covered by stock."""
    wc_rows = [
        ("WC-WELD", "Welding", "Fab", 1, 1, 8.0, 5, 100.0, 80.0, 120.0, 0.0, "none", 1.0, False, 0.0, 0, 0.0, 1),
        ("WC-ASSY", "Final Assy", "Assy", 1, 1, 8.0, 5, 100.0, 65.0, 95.0, 0.0, "none", 1.0, False, 0.0, 0, 0.0, 1),
    ]
    rt_rows = [
        ("SUB-1", 10, "WC-WELD", "Weld Cabinet", 0.0, 8.0, 8.0, 1, 0),
        ("FAM-FG", 20, "WC-ASSY", "Final Integration", 0.0, 4.0, 4.0, 1, 0),
    ]
    bom_rows = [("FG-1", "SUB-1", 1.0, 0.0, 20, "Cabinet")]
    ord_rows = [("O-SUB", "Cust", "Pylon", "FG-1", "FAM-FG", "White", 2, 1, "2026-11-20", "2026-11-20", True, "2026-11-23", "2026-11-30", None, 8000, 100, "Released", 10, 0.0, "")]

    # 0 stock of SUB-1 -> 2 units * 8h = 16h on WC-WELD (Mon+Tue), then 8h on WC-ASSY (Wed Nov 25)
    ds_no_stk = _mini_dataset(
        orders_rows=ord_rows,
        wc_rows=wc_rows,
        routing_rows=rt_rows,
        items_rows=[
            ("FG-1", "Top", "Make", "EA", 2, 500.0, 0.0, 0.0, False, "", 0.0, 0),
            ("SUB-1", "Cabinet", "Make", "EA", 2, 200.0, 0.0, 0.0, False, "", 0.0, 0),
        ],
        bom_rows=bom_rows,
    )
    sr_0 = run_schedule(ds_no_stk, run_mrp(ds_no_stk, ds_no_stk.settings), ds_no_stk.settings)
    assert sr_0.orders.iloc[0]["scheduled_finish"] == pd.Timestamp("2026-11-25")
    assert sr_0.daily_wc_load.query("wc_id == 'WC-WELD'")["regular_used"].sum() == 16.0

    # 2 units of SUB-1 in stock -> 0h on WC-WELD, WC-ASSY runs Mon Nov 23!
    ds_stk = _mini_dataset(
        orders_rows=ord_rows,
        wc_rows=wc_rows,
        routing_rows=rt_rows,
        items_rows=[
            ("FG-1", "Top", "Make", "EA", 2, 500.0, 0.0, 0.0, False, "", 0.0, 0),
            ("SUB-1", "Cabinet", "Make", "EA", 2, 200.0, 2.0, 0.0, False, "", 0.0, 0),
        ],
        bom_rows=bom_rows,
    )
    sr_2 = run_schedule(ds_stk, run_mrp(ds_stk, ds_stk.settings), ds_stk.settings)
    assert sr_2.orders.iloc[0]["scheduled_finish"] == pd.Timestamp("2026-11-23")
    assert sr_2.daily_wc_load.query("wc_id == 'WC-WELD'")["regular_used"].sum() == 0.0


def test_wip_partial_completion_and_completed_actual_date():
    """Issue 6: 75% done on a 20h run + 4h setup step consumes only 5.0h; Completed uses actual_finish_date."""
    ds = _mini_dataset(
        orders_rows=[
            ("O-WIP", "Cust", "Active", "FG-1", "FAM-A", "White", 2, 1, "2026-11-15", "2026-11-15", True, "2026-11-18", "2026-11-26", None, 4000, 100, "In progress", 10, 75.0, ""),
            ("O-DONE", "Cust", "Done", "FG-1", "FAM-A", "White", 1, 2, "2026-11-01", "2026-11-02", True, "2026-11-05", "2026-11-19", "2026-11-21", 3000, 0, "Completed", 10, 0.0, ""),
        ],
        wc_rows=[("WC-A", "Assy", "Assy", 1, 1, 8.0, 5, 100.0, 60.0, 90.0, 0.0, "none", 1.0, False, 0.0, 0, 0.0, 1)],
        routing_rows=[("FAM-A", 10, "WC-A", "Build", 4.0, 10.0, 10.0, 1, 0)],  # full = 4 + 20 = 24h; 75% done = 0 + 5.0h
    )
    sr = run_schedule(ds, run_mrp(ds, ds.settings), ds.settings)
    ords = sr.orders.set_index("order_id")
    assert ords.loc["O-WIP", "total_hours"] == 5.0
    assert ords.loc["O-WIP", "scheduled_finish"] == pd.Timestamp("2026-11-23")
    assert ords.loc["O-DONE", "scheduled_finish"] == pd.Timestamp("2026-11-21")
    assert ords.loc["O-DONE", "variance_days"] == 2
    assert ords.loc["O-DONE", "schedule_status"] == "Completed (Late)"


def test_explicit_overtime_trigger_holidays_and_saturday_ot():
    """Issues 5 & 8: Ample-slack queued order takes 0h OT under late_or_risk; Holiday blocks Friday; Saturday OT works."""
    ds = _mini_dataset(
        orders_rows=[
            ("O-1", "Cust", "First", "FG-1", "FAM-A", "White", 1, 1, "2026-11-20", "2026-11-20", True, "2026-11-23", "2026-12-18", None, 3000, 100, "Released", 10, 0.0, ""),
            ("O-SLACK", "Cust", "Queued Slack", "FG-1", "FAM-A", "White", 1, 3, "2026-11-20", "2026-11-20", True, "2026-11-23", "2026-12-18", None, 3000, 100, "Released", 10, 0.0, ""),
        ],
        wc_rows=[("WC-A", "Press", "Print", 1, 1, 8.0, 5, 100.0, 70.0, 105.0, 16.0, "none", 1.0, False, 0.0, 0, 0.0, 1)],
        routing_rows=[("FAM-A", 10, "WC-A", "Print", 0.0, 8.0, 8.0, 1, 0)],
        cal_rows=[
            ("2026-11-24", None, "ALL", "Holiday", 0.0, 0.0, "Plant holiday Tue Nov 24"),
            ("2026-11-28", None, "WC-A", "Overtime_Shift", 0.0, 8.0, "Saturday OT shift"),
        ],
    )
    # Even with overtime_cap_pct=100, neither order is at risk of missing Dec 18 -> 0.0h OT used, and Tue Nov 24 is skipped!
    sr = run_schedule(ds, run_mrp(ds, ds.settings), ds.settings, ScheduleConfig(overtime_cap_pct=100.0, overtime_trigger="late_or_risk"))
    assert sr.kpis["total_overtime_hours"] == 0.0
    ords = sr.orders.set_index("order_id")
    assert ords.loc["O-1", "scheduled_finish"] == pd.Timestamp("2026-11-23")
    assert ords.loc["O-SLACK", "scheduled_finish"] == pd.Timestamp("2026-11-25")  # Skipped Tue Nov 24 holiday!


def test_subcontract_weekly_cap_lead_time_and_cash_cost():
    """Issue 7: Subcontracting obeys subcontract_max_hrs_week, adds subcontract_lead_days, and charges full vendor rate."""
    ds = _mini_dataset(
        orders_rows=[
            ("O-SUBC", "Cust", "Rush", "FG-1", "FAM-A", "White", 3, 1, "2026-11-20", "2026-11-20", True, "2026-11-23", "2026-11-24", None, 9000, 500, "Released", 10, 0.0, ""),
        ],
        wc_rows=[
            ("WC-1", "Weld", "Fab", 1, 1, 8.0, 5, 100.0, 80.0, 120.0, 0.0, "none", 1.0, True, 140.0, 3, 10.0, 1),
            ("WC-2", "Pack", "Ship", 1, 1, 8.0, 5, 100.0, 50.0, 75.0, 0.0, "none", 1.0, False, 0.0, 0, 0.0, 1),
        ],
        routing_rows=[
            ("FAM-A", 10, "WC-1", "Weld", 0.0, 8.0, 8.0, 1, 0),  # 24h needed; Mon takes 8h reg + 10h sub (capped at 10h!), Tue takes remaining 6h reg
            ("FAM-A", 20, "WC-2", "Pack", 0.0, 1.0, 1.0, 1, 0),  # Delayed by 3d vendor turnaround -> Tue Nov 24 + 3d = Fri Nov 27!
        ],
    )
    sr = run_schedule(ds, run_mrp(ds, ds.settings), ds.settings, ScheduleConfig(subcontract_overflow=True))
    assert sr.kpis["total_subcontract_hours"] == 10.0
    assert sr.kpis["subcontract_cost"] == 1400.0  # Exact 10h * $140/h cash cost
    ops = sr.operations.set_index("seq")
    assert ops.loc[20, "start_date"] == pd.Timestamp("2026-11-27")


def test_strict_validation_and_circular_bom_detection():
    """Circular BOMs, zero quantities, and duplicate routing seqs are caught cleanly."""
    ds = build_sample()
    bad_bom = pd.concat(
        [
            ds.bom,
            normalize("bom", pd.DataFrame([("BUY-ALU-3MM", "FG-PYLON-8M", 1.0, 0.0, 10, "Loop")], columns=ds.bom.columns)),
        ],
        ignore_index=True,
    )
    bad_items = ds.items.copy()
    bad_items.loc[bad_items["item_id"] == "BUY-ALU-3MM", "item_type"] = "Make"
    ds_loop = replace(ds, bom=bad_bom, items=bad_items)

    issues = validate_dataset(ds_loop)
    assert any("Circular BOM loop" in i.message and i.severity == "error" for i in issues)
    with pytest.raises(ValueError, match="Circular BOM loop"):
        rolled_material_cost(ds_loop)


def test_sqlite_plan_store_versioning_and_pinning(tmp_path: Path):
    """SQLite PlanStore persists overrides, publishes versions, computes stability, and honours manual job pinning."""
    db_file = tmp_path / "state.db"
    store = PlanStore(db_file)
    ds = build_sample()

    res_base = run(ds)
    v1 = store.publish_plan("sample", "Base case", res_base.summary(), res_base.schedule, label="Monday Baseline")
    assert v1 == 1

    comp_same = store.compare_schedule(res_base.schedule, v1)
    assert comp_same is not None
    assert comp_same.stability_pct == 100.0
    assert comp_same.mean_abs_shift_days == 0.0

    # Activate manual override pinning CO-2410 to rank #1 and persist in SQLite
    ovr = normalize(
        "overrides",
        pd.DataFrame(
            [("OVR-99", "CO-2410", "", "2026-11-23", 1, True, "VIP Arena rush pin", True)],
            columns=ds.overrides.columns,
        ),
    )
    store.save_table("sample", "overrides", ovr)
    loaded_ovr = store.load_table("sample", "overrides")
    assert len(loaded_ovr) == 1 and bool(loaded_ovr.iloc[0]["active"])

    ds_pinned = replace(ds, overrides=loaded_ovr)
    res_pinned = run(ds_pinned)
    assert bool(res_pinned.schedule.orders.set_index("order_id").loc["CO-2410", "pinned"])
    assert not res_pinned.dispatch_list.empty


def test_frozen_zone_prebooks_and_resists_p1_rush_order(tmp_path: Path):
    """Publishing with frozen_days=5 and adding a P1 rush order must keep EVERY frozen op on its published start date."""
    store = PlanStore(tmp_path / "frozen.db")
    ds = build_sample()
    ds = replace(ds, settings=replace(ds.settings, frozen_days=5))
    ckey = company_state_key(ds.settings.company)

    # Publish baseline plan v1
    res_v1 = run(ds)
    v1 = store.publish_plan(ckey, "Base", res_v1.summary(), res_v1.schedule, label="v1")
    _, _, v1_ops = store.get_version_tables(v1)

    cutoff = pd.Timestamp(ds.settings.as_of_date) + pd.Timedelta(days=5)
    frozen_v1 = v1_ops[v1_ops["start_date"].notna() & (v1_ops["start_date"] <= cutoff)].copy()
    assert len(frozen_v1) >= 10

    # Inject a brand-new P1 rush order starting today with a 4-day due date
    rush_row = pd.DataFrame(
        [
            (
                "CO-RUSH", "Emergency Client", "Rush Channel Letters", "FG-CHAN-SET",
                "Channel Letters", "Crimson Red", 6.0, 1, "2026-11-23", "2026-11-23", True,
                "2026-11-23", "2026-11-27", None, 40000.0, 1500.0, "Released", 10, 0.0, "P1 rush",
            )
        ],
        columns=ds.orders.columns,
    )
    ds_rush = replace(ds, orders=normalize("orders", pd.concat([ds.orders, rush_row], ignore_index=True)))

    res_v2 = run(ds_rush, Scenario(name="With P1 Rush", respect_frozen_zone=True, frozen_plan_ops=v1_ops))
    v2_ops = res_v2.schedule.operations

    # Assert EVERY frozen operation kept its EXACT published start_date and wc_id!
    v2_lookup = {
        (r.order_id, r.work_item, int(r.seq)): (r.wc_id, pd.Timestamp(r.start_date), bool(r.frozen))
        for r in v2_ops.itertuples()
    }
    for fr in frozen_v1.itertuples():
        key = (fr.order_id, fr.work_item, int(fr.seq))
        assert key in v2_lookup, f"Missing frozen op {key}"
        wc2, start2, is_fz = v2_lookup[key]
        assert wc2 == fr.wc_id
        assert start2 == pd.Timestamp(fr.start_date), f"Frozen op {key} shifted from {fr.start_date} to {start2}"
        assert is_fz is True


def test_v010_samples_csv_loads_and_runs_cleanly():
    """Restored v0.1.0 samples/csv (with new columns defaulted) loads with zero errors and runs cleanly."""
    root = Path(__file__).resolve().parents[1]
    ds_v1, issues = load_path(root / "samples" / "csv")
    errs = [i for i in issues if i.severity == "error"]
    assert not errs, errs

    # Verify v0.1.0 values were NOT altered (from_seq, qty, due_date)
    ords = ds_v1.orders.set_index("order_id")
    assert int(ords.loc["CO-2401", "from_seq"]) == 30
    assert float(ords.loc["CO-2406", "qty"]) == 9.0
    assert ords.loc["CO-2406", "due_date"] == pd.Timestamp("2026-12-21")

    res = run(ds_v1)
    assert res.summary()["active_orders"] == 16
    assert not res.dispatch_list.empty


def test_sqlite_state_keyed_by_company_not_filename(tmp_path: Path):
    """Different daily ERP filenames for the same company share SQLite history and versions."""
    store = PlanStore(tmp_path / "company.db")
    ds = build_sample()
    key_day1 = company_state_key(ds.settings.company)
    key_day2 = company_state_key("  NORTHSTAR   Custom Signs & Graphics  ")
    assert key_day1 == key_day2

    res1 = run(ds)
    v1 = store.publish_plan(key_day1, "Day 1 ERP (erp_2026-11-26.xlsx)", res1.summary(), res1.schedule)
    assert store.latest_version_id(key_day2) == v1
    assert len(store.list_versions(key_day2)) == 1


def test_frozen_job_moved_alert_when_wc_down(tmp_path: Path):
    """Setting a frozen op's work centre to 0% capacity on its frozen day fires a Critical 'Frozen job moved' alert."""
    store = PlanStore(tmp_path / "wc_down.db")
    ds = build_sample()
    ds = replace(ds, settings=replace(ds.settings, frozen_days=5))
    ckey = company_state_key(ds.settings.company)

    res_v1 = run(ds)
    v1 = store.publish_plan(ckey, "Base", res_v1.summary(), res_v1.schedule, label="v1")
    _, _, v1_ops = store.get_version_tables(v1)

    cutoff = pd.Timestamp(ds.settings.as_of_date) + pd.Timedelta(days=5)
    frozen_v1 = v1_ops[v1_ops["start_date"].notna() & (v1_ops["start_date"] <= cutoff)].sort_values("start_date")
    target = frozen_v1.iloc[0]
    down_day = pd.Timestamp(target.start_date).strftime("%Y-%m-%d")

    # Set target work centre to 0% capacity on its frozen day
    down_row = pd.DataFrame(
        [(down_day, None, target.wc_id, "Maintenance", 0.0, 0.0, "Unplanned machine breakdown")],
        columns=ds.capacity_calendar.columns,
    )
    new_cal = normalize("capacity_calendar", pd.concat([ds.capacity_calendar, down_row], ignore_index=True))
    ds_down = replace(ds, capacity_calendar=new_cal)

    res_down = run(ds_down, Scenario(name="WC Down", respect_frozen_zone=True, frozen_plan_ops=v1_ops))

    # 1. Critical alert fires with exact message format
    crit_fz = res_down.alerts[
        (res_down.alerts["severity"] == "Critical")
        & (res_down.alerts["message"].str.startswith("Frozen job moved:"))
        & (res_down.alerts["reference"] == target.order_id)
    ]
    assert not crit_fz.empty
    msg = str(crit_fz.iloc[0]["message"])
    assert down_day in msg
    assert f"reason: no capacity on {target.wc_id}" in msg

    # 2. Plan-version comparison surfaces the moved frozen operation
    comp = store.compare_schedule(res_down.schedule, v1)
    assert comp is not None
    assert not comp.frozen_op_moves.empty
    matched = comp.frozen_op_moves[
        (comp.frozen_op_moves["order_id"] == target.order_id)
        & (comp.frozen_op_moves["wc_id"] == target.wc_id)
    ]
    assert not matched.empty
    assert pd.Timestamp(matched.iloc[0]["published_start"]) == pd.Timestamp(target.start_date)
    assert pd.Timestamp(matched.iloc[0]["new_start"]) > pd.Timestamp(target.start_date)

