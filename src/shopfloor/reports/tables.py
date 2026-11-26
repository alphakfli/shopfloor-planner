"""Collect output DataFrames from PlanResult for Excel and Power Query exports."""

from __future__ import annotations

import pandas as pd

from shopfloor.engine import PlanResult


def output_tables(r: PlanResult) -> dict[str, pd.DataFrame]:
    return {
        "alerts": r.alerts,
        "master_schedule": r.schedule.orders,
        "shift_dispatch_list": r.dispatch_list,
        "routing_operations": r.schedule.operations,
        "sub_work_orders": r.mrp.sub_work_orders,
        "weekly_wc_load": r.schedule.weekly_wc_load,
        "tradeoff_matrix": r.levelling.tradeoff_matrix,
        "order_prescriptions": r.levelling.order_prescriptions,
        "levelling_candidates": r.levelling.levelling_candidates,
        "campaign_batches": r.levelling.campaign_batches,
        "rebalance_moves": r.levelling.rebalance_moves,
        "order_readiness": r.mrp.order_readiness,
        "shortages": r.mrp.shortages,
        "po_exceptions": r.mrp.po_exceptions,
        "long_lead_radar": r.mrp.long_lead_radar,
        "suppliers": r.mrp.supplier_summary,
        "sqdcc_board": r.shop_ops.sqdcc_board,
        "today_shop_floor": r.shop_ops.today_wc,
        "skills_matrix": r.shop_ops.skills_matrix,
        "training_plan": r.shop_ops.training_plan,
        "erp_variances": r.shop_ops.erp_open,
    }
