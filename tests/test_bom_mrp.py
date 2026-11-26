"""Tests for multi-level BOM explosion, stock netting, PO pegging, and PO expediting."""

from __future__ import annotations

import pandas as pd

from shopfloor.bom_mrp import rolled_material_cost, run_mrp
from shopfloor.sample import build_sample


def test_rolled_material_cost_multi_level():
    ds = build_sample()
    costs = rolled_material_cost(ds)
    # FG-PYLON-8M rolls up Level 1 sub-assemblies + Level 2 components > $2,500
    assert costs["FG-PYLON-8M"] > 2500.0
    assert costs["SUB-CAB-ALU"] > 1000.0
    assert costs["BUY-LCD-55HB"] == 2950.0


def test_mrp_order_readiness_and_design_hold():
    ds = build_sample()
    mrp = run_mrp(ds, ds.settings)
    rd = mrp.order_readiness.set_index("order_id")

    assert len(rd) == len(ds.orders)
    # CO-2411 has design_approved = False -> Design hold
    assert rd.loc["CO-2411", "ctb_status"] == "Design hold"
    # CO-2405 is gated by PO-8804 (55-in outdoor LCD panels) arriving after planned release
    assert rd.loc["CO-2405", "ctb_status"] == "Material delay"
    assert "BUY-LCD-55HB" in rd.loc["CO-2405", "gating_factor"]
    # Past-due PO-8806 is flagged in po_exceptions
    po_ex = mrp.po_exceptions.set_index("po_number")
    assert "Past due" in po_ex.loc["PO-8806", "action"]


def test_mrp_expedite_pulls_in_material_ready_date():
    ds = build_sample()
    base = run_mrp(ds, ds.settings, expedite_pos=False)
    exp = run_mrp(ds, ds.settings, expedite_pos=True)

    b_dt = pd.Timestamp(base.order_readiness.set_index("order_id").loc["CO-2405", "material_ready_date"])
    e_dt = pd.Timestamp(exp.order_readiness.set_index("order_id").loc["CO-2405", "material_ready_date"])
    assert e_dt < b_dt
    assert exp.expedite_cost_used > 0.0
    assert exp.expedited_po_count >= 1
