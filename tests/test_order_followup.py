"""Order Promise step B: re-promise, confirmations, close-out, delivery KPIs (hand-checked) and demo scenario 4."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from shopfloor.bom_mrp import rolled_material_cost
from shopfloor.models import normalize
from shopfloor.order_followup import (
    close_lines,
    closeout_table,
    confirm_order,
    confirmation_lines,
    confirmation_queue,
    confirmation_text,
    delivery_kpis,
    repromise,
    standard_hours,
)
from shopfloor.order_promise import CONFIRMED_STATUSES, order_book, order_frames
from shopfloor.reports.confirmation import confirmation_pdf
from shopfloor.sample import build_sample
from shopfloor.workbench import Action, evaluate, validate


@pytest.fixture(scope="module")
def data():
    return build_sample()


# ---------------------------------------------------------------- KPIs on a 10-line test set, checked by hand
def _ten_lines(data):
    so = normalize("sales_orders", pd.DataFrame([
        dict(order_id="SO-A", customer_id="CU-01", order_date="2026-11-02"),
        dict(order_id="SO-B", customer_id="CU-13", order_date="2026-11-03"),
        dict(order_id="SO-C", customer_id="CU-05", order_date="2026-11-04")]))
    rows = [  # order, line, item, requested, promise, shipped, work order
        ("SO-A", 1, "FG-CHAN-SET", "11-10", "11-10", "11-10", "WO-1"),
        ("SO-A", 2, "FG-AFRAME-STD", "11-10", "11-12", "11-12", ""),
        ("SO-A", 3, "FG-AFRAME-STD", "11-11", "11-13", "11-16", ""),
        ("SO-B", 1, "FG-WAY-PKG", "11-12", "11-12", "11-11", "WO-4"),
        ("SO-B", 2, "FG-AFRAME-STD", "11-12", "11-12", "11-13", ""),
        ("SO-B", 3, "FG-AFRAME-STD", "11-13", "11-17", "11-17", ""),
        ("SO-C", 1, "FG-CHAN-SET", "11-16", "11-16", "11-16", "WO-7"),
        ("SO-C", 2, "FG-AFRAME-STD", "11-16", "11-16", "11-16", ""),
        ("SO-C", 3, "FG-AFRAME-STD", "11-17", "11-18", "11-18", ""),
        ("SO-C", 4, "FG-AFRAME-STD", "11-17", "11-17", "11-17", ""),
    ]
    ol = normalize("order_lines", pd.DataFrame([dict(order_id=o, line_no=n, item_id=i, qty=1, requested_date=f"2026-{r}",
                                                      promise_date=f"2026-{p}", shipped_date=f"2026-{s}", work_order_id=w,
                                                      line_status="Closed") for o, n, i, r, p, s, w in rows]))
    log = [dict(order_id=o, line_no=n, timestamp="2026-11-05 09:00 UTC", reason_code="First promise", new_date=f"2026-{p}")
           for o, n, _, _, p, _, _ in rows]
    log += [dict(order_id="SO-A", line_no=3, timestamp="2026-11-06 09:00 UTC", old_date="2026-11-11", new_date="2026-11-13", reason_code="Capacity"),
            dict(order_id="SO-B", line_no=3, timestamp="2026-11-06 09:00 UTC", old_date="2026-11-13", new_date="2026-11-17", reason_code="Customer change"),
            dict(order_id="SO-C", line_no=3, timestamp="2026-11-06 09:00 UTC", old_date="2026-11-17", new_date="2026-11-18", reason_code="Material shortage")]
    ev = normalize("order_events", pd.DataFrame([dict(order_id="SO-A", event="Entered", errors=0),
                                                  dict(order_id="SO-B", event="Entered", errors=2),
                                                  dict(order_id="SO-C", event="Entered", errors=0)]))
    act = normalize("wo_actuals", pd.DataFrame([dict(work_order_id="WO-1", release_date="2026-11-02", completed_date="2026-11-09"),
                                                 dict(work_order_id="WO-4", release_date="2026-11-03", completed_date="2026-11-10"),
                                                 dict(work_order_id="WO-7", release_date="2026-11-09", completed_date="2026-11-13")]))
    return so, ol, normalize("promise_log", pd.DataFrame(log)), ev, act


def test_kpis_match_a_hand_calculation(data):
    so, ol, log, ev, act = _ten_lines(data)
    k = delivery_kpis(data, so, ol, log, ev, act)
    assert k.lines_shipped == 10
    assert k.otd_promise == 80.0          # lines 3 and 5 shipped after their promise
    assert k.otd_request == 50.0          # lines 1, 4, 7, 8, 10 on or before the request
    assert k.promise_accuracy == 80.0     # lines 3 (capacity) and 9 (material) re-promised for internal reasons
    assert k.entry_accuracy == 66.7       # SO-B had 2 errors on first entry
    assert k.quoted_lead_days == 11.2     # (8+10+11+9+9+14+12+12+14+13) / 10
    assert k.lead_time_days == 4.7        # 5, 5 and 4 working days
    fam = k.lead_time_by_family.set_index("product_family")["avg_days"].to_dict()
    assert fam == {"Channel Letters": 4.5, "Wayfinding": 5.0}
    assert k.pareto.set_index("cause")["lines"].to_dict() == {
        "Capacity": 1, "Customer change": 1, "Material shortage": 1, "Missed the promise": 1, "Promised later than requested": 1}
    assert k.pareto["cum_pct"].iloc[-1] == 100.0


def test_kpis_filter_by_ship_date(data):
    so, ol, log, ev, act = _ten_lines(data)
    k = delivery_kpis(data, so, ol, log, ev, act, start=date(2026, 11, 16), end=date(2026, 11, 30))
    assert k.lines_shipped == 6 and k.otd_promise == 83.3   # lines 3, 6, 7, 8, 9, 10; line 3 shipped after its promise


def test_sample_kpis_are_in_a_believable_range(data):
    k = delivery_kpis(data, data.sales_orders, data.order_lines, data.promise_log, data.order_events, data.wo_actuals)
    assert 500 < k.lines_shipped < 600
    assert 80 < k.otd_promise < 95 and 60 < k.otd_request < 85
    assert 85 < k.promise_accuracy < 95 and 90 < k.entry_accuracy < 100
    assert set(k.lead_time_by_family["product_family"]) == {"Channel Letters", "Digital Totem", "Pylon Sign", "Retail Rollout", "Wayfinding"}


# ---------------------------------------------------------------- re-promise and confirmations
def test_repromise_needs_a_reason_and_logs_it(data):
    with pytest.raises(ValueError):
        repromise(data.order_lines, data.promise_log, data.order_events, "SO-5116", 1, date(2026, 12, 18), "Because", "A")
    with pytest.raises(ValueError):
        repromise(data.order_lines, data.promise_log, data.order_events, "SO-5116", 1, date(2026, 12, 18), "Capacity", " ")
    out = repromise(data.order_lines, data.promise_log, data.order_events, "SO-5116", 1, date(2026, 12, 18), "Capacity", "Planner A")
    row = out["promise_log"].iloc[-1]
    assert (row["reason_code"], pd.Timestamp(row["new_date"]).date()) == ("Capacity", date(2026, 12, 18))
    assert pd.Timestamp(out["order_lines"].query("order_id == 'SO-5116'").iloc[0]["promise_date"]).date() == date(2026, 12, 18)


def test_confirmation_queue_and_confirm(data):
    q = confirmation_queue(data.sales_orders, data.order_lines, data.promise_log, data.order_events)
    assert set(q["kind"]) == {"Confirmation"}
    oid = q["order_id"].iloc[0]
    out = confirm_order(data.sales_orders, data.order_lines, data.order_events, oid, "Planner A")
    assert (out["order_lines"].query("order_id == @oid")["line_status"] == "Confirmed").all()
    q2 = confirmation_queue(out["sales_orders"], out["order_lines"], data.promise_log, out["order_events"])
    assert oid not in set(q2["order_id"])
    # a re-promise after the confirmation asks for a revised one
    rp = repromise(out["order_lines"], data.promise_log, out["order_events"], oid, 1, date(2026, 12, 21), "Material shortage", "B")
    q3 = confirmation_queue(out["sales_orders"], rp["order_lines"], rp["promise_log"], rp["order_events"])
    assert q3.set_index("order_id").loc[oid, "kind"] == "Revised confirmation"


def test_confirmation_shows_requested_and_promised_for_every_line(data):
    ol = data.order_lines.copy()
    ol = pd.concat([ol, normalize("order_lines", pd.DataFrame([
        dict(order_id="SO-T", line_no=1, item_id="FG-AFRAME-STD", qty=16, uom="EA", requested_date="2026-11-26",
             promise_date="2026-11-26", promise_method="ATP", line_status="Promised", notes="Split shipment: rest on line 2"),
        dict(order_id="SO-T", line_no=2, item_id="FG-AFRAME-STD", qty=24, uom="EA", requested_date="2026-11-26",
             promise_date="2026-12-04", promise_method="CTP", work_order_id="CO-2417", line_status="Promised",
             notes="Split shipment of line 1")]))], ignore_index=True)
    header = dict(order_id="SO-T", customer_id="CU-01", po_number="T-1", requested_date="2026-11-26", order_date="2026-11-23")
    lines = confirmation_lines(data, ol, "SO-T")
    text = confirmation_text(data, header, lines)
    assert text.count("requested Thu 26 Nov 2026") == 2 and "promised Fri 04 Dec 2026" in text and "Split shipment of line 1" in text
    pdf = confirmation_pdf(data, header, lines, revised=True, reasons="Capacity")
    assert pdf[:4] == b"%PDF" and len(pdf) > 1500


# ---------------------------------------------------------------- close-out
def test_closeout_flags_each_variance(data):
    item, q = "FG-CHAN-SET", 4.0
    std = standard_hours(data, item, q)
    ol = normalize("order_lines", pd.DataFrame([
        dict(order_id="SO-X", line_no=n, item_id=item, qty=q, work_order_id=f"WO-{n}", line_status="Shipped",
             shipped_date="2026-11-20") for n in range(1, 5)] + [
        dict(order_id="SO-X", line_no=5, item_id=item, qty=q, work_order_id="WO-5", line_status="Shipped", shipped_date="2026-11-10")]))
    bom = rolled_material_cost(data)[item] * q
    act = normalize("wo_actuals", pd.DataFrame([
        dict(work_order_id="WO-1", qty_produced=q, actual_hours=std, material_issued=bom),            # clean
        dict(work_order_id="WO-2", qty_produced=3.0, actual_hours=std * 0.75, material_issued=bom * 0.75),   # short 25%
        dict(work_order_id="WO-3", qty_produced=q, actual_hours=std * 1.2, material_issued=bom),      # hours +20%
        dict(work_order_id="WO-4", qty_produced=q, actual_hours=std, material_issued=bom * 1.1),      # material +10%
        dict(work_order_id="WO-5", qty_produced=q, actual_hours=std, material_issued=bom)]))          # open 13 days
    co = closeout_table(data, ol, act, as_of=date(2026, 11, 23)).set_index("line_no")["findings"]
    assert co[1] == "" and "Qty short 25" in co[2] and "Hours +20" in co[3] and "Material +10" in co[4]
    assert "Open 13 days" in co[5]
    out = close_lines(ol, data.order_events, [("SO-X", 1)], "Planner A")
    assert out["closed"] == 1 and out["order_lines"].set_index("line_no").loc[1, "line_status"] == "Closed"


def test_sample_closeout_has_work_to_do(data):
    co = closeout_table(data, data.order_lines, data.wo_actuals)
    assert len(co) > 20 and (co["findings"] != "").sum() >= 3
    mto = data.order_lines[(data.order_lines["work_order_id"] != "") & data.order_lines["line_status"].isin(["Shipped", "Closed"])]
    assert set(mto["work_order_id"]) <= set(data.wo_actuals["work_order_id"])


# ---------------------------------------------------------------- demo scenario 4: a breakdown, re-promise, revised confirmations
def test_downtime_action_is_checked(data):
    assert validate(Action("downtime", dict(wc_id="WC-99", date_from="2026-11-24", date_to="2026-11-25")), data)
    assert validate(Action("downtime", dict(wc_id="WC-02", date_from="2026-11-25", date_to="2026-11-24")), data)
    assert validate(Action("downtime", dict(wc_id="WC-02", date_from="2026-11-24", date_to="2026-11-27")), data) is None


def test_scenario_4_breakdown_and_repromise(data):
    def at_risk(ev, ol):
        b = order_book(data, data.sales_orders, ol, ev.schedule.orders)
        return b[b["at_risk"] & b["status"].isin(CONFIRMED_STATUSES)]

    before = set(at_risk(evaluate(data), data.order_lines)["work_order_id"])
    down = evaluate(data, None, [Action("downtime", dict(wc_id="WC-02", date_from="2026-11-24", date_to="2026-11-27",
                                                         available_pct=0, reason="CNC spindle failure"))])
    risky = at_risk(down, data.order_lines)
    assert set(risky["work_order_id"]) - before == {"CO-2409", "CO-2411", "CO-2414"}
    ol, log, ev = data.order_lines, data.promise_log, data.order_events
    new = risky[~risky["work_order_id"].isin(before)]
    for r in new.itertuples():
        out = repromise(ol, log, ev, r.order_id, int(r.line_no), pd.Timestamp(r.planned_ship).date(), "Capacity", "Planner A")
        ol, log, ev = out["order_lines"], out["promise_log"], out["order_events"]
    assert not set(at_risk(down, ol)["work_order_id"]) & {"CO-2409", "CO-2411", "CO-2414"}
    q = confirmation_queue(data.sales_orders, ol, log, ev).set_index("order_id")
    for oid in new["order_id"]:
        assert q.loc[oid, "kind"] == "Revised confirmation" and q.loc[oid, "reasons"] == "Capacity"
        h, _ = order_frames(data.sales_orders, ol, oid)
        assert "Revised order confirmation" in confirmation_text(data, h, confirmation_lines(data, ol, oid), True, "Capacity")
