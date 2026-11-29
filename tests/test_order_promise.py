"""Order Promise: intake checks, ATP, CTP and levers, booking, order book, and the demo scenarios in the sample."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pandas as pd
import pytest

from shopfloor.engine import Scenario, run
from shopfloor.exchange import production_schedule
from shopfloor.order_promise import (
    add_workdays,
    atp_check,
    book_order,
    customer_row,
    entry_to_tables,
    order_book,
    order_frames,
    projected_available,
    promise_line,
    promise_order,
    sync_bookings,
    uncommitted_on,
    validate_order,
)
from shopfloor.sample import build_sample
from shopfloor.workbench import Action, evaluate, frozen_moves


@pytest.fixture(scope="module")
def data():
    return build_sample()


@pytest.fixture(scope="module")
def base(data):
    return evaluate(data)


def _issues(data, oid):
    h, ln = order_frames(data.sales_orders, data.order_lines, oid)
    return validate_order(data, h, ln, data.sales_orders, data.order_lines)


def _promise(data, base, oid, **kw):
    h, ln = order_frames(data.sales_orders, data.order_lines, oid)
    return promise_order(data, None, h, ln, data.order_lines, sched_orders=base.schedule.orders, **kw)


# ---------------------------------------------------------------- sample data
def test_sample_size_and_customer_classes(data):
    assert len(data.customers) == 20
    assert data.customers["priority_class"].value_counts().to_dict() == {"A": 4, "B": 8, "C": 8}
    assert 550 <= len(data.order_lines) <= 650
    fg = data.items[data.items["item_id"].str.startswith("FG-") & ~data.items["obsolete"]]
    assert round((fg["make_to"] == "Stock").mean(), 2) == pytest.approx(0.29, abs=0.02)
    # every open work order of the core sample is an order line
    assert set(data.orders["order_id"]) <= set(data.order_lines["work_order_id"])


def test_sample_extension_leaves_the_schedule_unchanged(data, base):
    assert base.kpis["otd_pct"] == 81.2
    assert base.kpis["penalty_exposure"] == 12950.0


# ---------------------------------------------------------------- intake
def test_entry_errors_are_found(data):
    assert any("not in the item list" in m for m in _issues(data, "SO-5204")["message"])
    assert any("already exists" in m for m in _issues(data, "SO-5205")["message"])
    assert any("above 0" in m for m in _issues(data, "SO-5206")["message"])
    i7 = _issues(data, "SO-5207")
    assert ("warning", "Item") in set(zip(i7["severity"], i7["check"], strict=False))     # obsolete
    assert any("pack size 10" in m for m in i7.loc[i7["severity"] == "error", "message"])
    for oid in ("SO-5201", "SO-5202", "SO-5203", "SO-5208"):
        assert not (_issues(data, oid)["severity"] == "error").any(), oid


def test_date_and_duplicate_rules(data):
    h, ln = order_frames(data.sales_orders, data.order_lines, "SO-5208")
    early = validate_order(data, dict(h, requested_date=pd.Timestamp(h["order_date"]) - pd.Timedelta(days=1)), ln.assign(requested_date=None))
    assert (early["check"] == "Dates").any() and (early["severity"] == "error").any()
    rush = validate_order(data, dict(h, requested_date=pd.Timestamp(h["order_date"]) + pd.Timedelta(days=2)), ln.assign(requested_date=None))
    assert ((rush["check"] == "Dates") & (rush["severity"] == "warning")).any()
    unknown = validate_order(data, dict(h, customer_id="CU-99"), ln)
    assert ((unknown["check"] == "Customer") & (unknown["severity"] == "error")).any()


def test_entry_file_becomes_orders_and_lines():
    raw = pd.DataFrame([dict(order_id="SO-9", customer_id="CU-01", po_number="P1", order_date="2026-11-23", requested_date="2026-12-10",
                             ship_to="", line_no=None, item_id="FG-AFRAME-STD", qty=2, uom="EA"),
                        dict(order_id="SO-9", customer_id="CU-01", po_number="P1", order_date="2026-11-23", requested_date="2026-12-08",
                             ship_to="", line_no=None, item_id="FG-ROLL-KIT", qty=5, uom="KIT")])
    hdr, lines = entry_to_tables(raw, "Tester")
    assert len(hdr) == 1 and hdr.iloc[0]["requested_date"] == "2026-12-08"
    assert lines["line_no"].tolist() == [1, 2]


# ---------------------------------------------------------------- ATP
@pytest.mark.parametrize("qty", [1, 5, 12, 16, 30, 46, 80])
def test_atp_never_promises_more_than_uncommitted(data, qty):
    req = date(2026, 12, 3)
    a = atp_check(data, "FG-AFRAME-STD", qty, req, 1)
    assert a["qty_by_request"] <= uncommitted_on(a["projection"], a["need_date"]) + 1e-9
    if a["full_date"] is not None:
        assert uncommitted_on(a["projection"], a["full_date"]) >= qty
        # booking it at the promise date leaves no later day short
        ol = pd.concat([data.order_lines, pd.DataFrame([dict(order_id="SO-T", line_no=1, item_id="FG-AFRAME-STD", qty=float(qty),
                        promise_date=pd.Timestamp(a["promise_date"]), promise_method="ATP", line_status="Promised", work_order_id="")])],
                       ignore_index=True)
        assert projected_available(data, "FG-AFRAME-STD", ol)["balance"].min() >= -1e-9


def test_atp_counts_free_purchase_orders_and_stock_work_orders(data):
    po = pd.concat([data.purchase_orders, pd.DataFrame([dict(po_number="PO-T", po_line=1, supplier_id="SUP-01", item_id="FG-AFRAME-STD",
                    order_id="", qty_open=50.0, promised_date=pd.Timestamp("2026-12-07"))])], ignore_index=True)
    d2 = replace(data, purchase_orders=po)
    pa = projected_available(d2, "FG-AFRAME-STD")
    assert pa.loc[pa["date"] == date(2026, 12, 7), "supply"].iloc[0] == 50.0
    assert atp_check(d2, "FG-AFRAME-STD", 60, date(2026, 12, 3), 1)["full_date"] == date(2026, 12, 7)


# ---------------------------------------------------------------- CTP and levers
def test_ctp_keeps_frozen_jobs_and_waits_for_material(data, base):
    frozen = base.schedule.operations.copy()
    cust = customer_row(data, "CU-03")
    r = promise_line(data, None, dict(order_id="SO-T", line_no=1, item_id="FG-ROLL-KIT", qty=10, requested_date=date(2026, 12, 3)),
                     cust, data.order_lines, frozen_ops=frozen, sched_orders=base.schedule.orders)
    for o in r["options"]:
        if o.eval is None:
            continue
        assert frozen_moves(o.eval, frozen, data).empty, o.key
        ops = o.eval.schedule.operations
        ops = ops[(ops["order_id"] == r["wo_id"]) & ops["start_date"].notna()]
        for (oid, seq), gate in o.eval.mrp.step_material_gates.items():
            if oid == r["wo_id"]:
                assert (pd.to_datetime(ops.loc[ops["seq"] == seq, "start_date"]) >= pd.Timestamp(gate)).all(), (o.key, seq)


def test_ctp_alone_moves_no_other_order(data, base):
    r = promise_line(data, None, dict(order_id="SO-T", line_no=1, item_id="FG-WAY-PKG", qty=3, requested_date=date(2026, 12, 18)),
                     customer_row(data, "CU-15"), data.order_lines, sched_orders=base.schedule.orders)
    ctp = next(o for o in r["options"] if o.key == "ctp")
    assert ctp.others_later == [] and ctp.extra_cost == 0
    assert ctp.promise_date == max(add_workdays(ctp.finish, 1), date(2026, 12, 18))


def test_split_shipment_when_stock_is_short(data, base):
    r = promise_line(data, None, dict(order_id="SO-T", line_no=1, item_id="FG-AFRAME-STD", qty=40, requested_date=date(2026, 11, 26)),
                     customer_row(data, "CU-01"), data.order_lines, sched_orders=base.schedule.orders)
    split = next(o for o in r["options"] if o.key == "split")
    assert split.shipments[0]["method"] == "ATP" and split.shipments[0]["date"] == date(2026, 11, 26)
    assert split.shipments[0]["qty"] + split.shipments[1]["qty"] == 40
    wo = next(a for a in split.actions if a.kind == "urgent_order")
    assert wo.params["qty"] == split.shipments[1]["qty"]


def test_c_customers_cannot_pull_ahead(data, base):
    r = _promise(data, base, "SO-5202")[0]
    assert "pull_ahead" not in [o.key for o in r["options"]]


# ---------------------------------------------------------------- demo scenarios
def test_scenario_1_atp_hit(data, base):
    r = _promise(data, base, "SO-5201")[0]
    assert r["recommended"] == "atp"
    assert r["options"][0].promise_date == r["line"]["requested_date"]


def test_scenario_2_promise_set_by_material(data, base):
    r = _promise(data, base, "SO-5202")[0]
    ctp = next(o for o in r["options"] if o.key == "ctp")
    assert r["recommended"] == "ctp"
    assert "PO-8820" in ctp.gating and ctp.material_ready == date(2026, 12, 1)
    assert ctp.promise_date > r["line"]["requested_date"]


def test_scenario_3_levers_with_cost(data, base):
    r = _promise(data, base, "SO-5203")[0]
    keys = {o.key: o for o in r["options"]}
    assert not keys["ctp"].meets_request
    assert keys["overtime"].meets_request and keys["overtime"].extra_cost > 0 and not keys["overtime"].breaks_confirmed
    assert keys["pull_ahead"].meets_request and keys["pull_ahead"].breaks_confirmed   # pulling ahead breaks a promise
    assert r["recommended"] == "overtime"
    assert keys["overtime"].promise_date == r["line"]["requested_date"]   # met early: promise the requested date


# ---------------------------------------------------------------- booking and the order book
def test_booking_logs_and_reaches_the_plan(data, base):
    h, ln = order_frames(data.sales_orders, data.order_lines, "SO-5203")
    res = _promise(data, base, "SO-5203")
    out = book_order(h, res, data.sales_orders, data.order_lines, data.promise_log, data.order_events, "Planner A", "Draft #7")
    line = out["order_lines"].query("order_id == 'SO-5203'").iloc[0]
    assert line["line_status"] == "Promised" and line["promise_method"] == "CTP" and line["work_order_id"] == res[0]["wo_id"]
    log = out["promise_log"]
    new = log.iloc[len(data.promise_log):]
    assert len(new) == 1 and new.iloc[0]["reason_code"] == "First promise" and new.iloc[0]["plan_version"] == "Draft #7"
    # approved: the work order is part of the plan and goes out in production_schedule.csv (FlowLine sees it next exchange)
    plan = run(data, Scenario(plan_actions=out["actions"]))
    assert res[0]["wo_id"] in set(production_schedule(plan)["project_id"])
    # rejected: the line goes back for a new promise
    ol2, ev2, changed = sync_bookings(out["order_lines"], log, out["order_events"], {7: "Rejected"})
    assert changed and ol2.query("order_id == 'SO-5203'").iloc[0]["line_status"] == "Validated"


def test_booking_a_split_writes_two_lines(data, base):
    hdr = dict(order_id="SO-T", customer_id="CU-01", po_number="T", order_date=pd.Timestamp("2026-11-23"),
               requested_date=pd.Timestamp("2026-11-26"))
    so = pd.concat([data.sales_orders, pd.DataFrame([dict(hdr, status="Validated")])], ignore_index=True)
    ol = pd.concat([data.order_lines, pd.DataFrame([dict(order_id="SO-T", line_no=1, item_id="FG-AFRAME-STD", qty=40.0,
                                                        requested_date=pd.Timestamp("2026-11-26"), line_status="Validated")])],
                   ignore_index=True)
    d2 = replace(data, sales_orders=so, order_lines=ol)
    res = promise_order(d2, None, hdr, ol[ol["order_id"] == "SO-T"], ol, choices={1: "split"}, sched_orders=base.schedule.orders)
    out = book_order(hdr, res, so, ol, data.promise_log, data.order_events, "Planner A", "Draft #1")
    mine = out["order_lines"][out["order_lines"]["order_id"] == "SO-T"].sort_values("line_no")
    assert mine["promise_method"].tolist() == ["ATP", "CTP"] and mine["qty"].sum() == 40
    assert len(out["promise_log"]) - len(data.promise_log) == 2


def test_order_book_flags_late_lines(data, base):
    book = order_book(data, data.sales_orders, data.order_lines, base.schedule.orders, data.promise_log, {})
    late = book[book["work_order_id"] == "CO-2405"].iloc[0]
    assert bool(late["at_risk"]) and late["days_late"] > 0 and late["risk_cause"].startswith("Material")
    on_time = book[book["work_order_id"] == "CO-2406"].iloc[0]
    assert not bool(on_time["at_risk"])
    assert not book["status"].isin(["Shipped", "Closed"]).any()


def test_in_force_promise_becomes_a_work_order(data):
    act = Action("urgent_order", dict(order_id="CO-2417", customer="Pinehurst Grocery Co", product_family="Retail Rollout",
                                      item_id="FG-ROLL-KIT", qty=10, due_date="2026-12-02", priority=4))
    plan = run(data, Scenario(plan_actions=[act.to_dict()]))
    assert "CO-2417" in set(plan.schedule.orders["order_id"])
