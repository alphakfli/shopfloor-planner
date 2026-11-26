"""Tests for daily SQDCC shop-floor board, competency matrix, ERP hygiene, and alerts."""

from __future__ import annotations

from shopfloor.engine import run
from shopfloor.sample import build_sample


def test_sqdcc_board_and_shop_ops():
    ds = build_sample()
    res = run(ds)
    ops = res.shop_ops

    assert len(ops.sqdcc_board) == 5
    assert list(ops.sqdcc_board["pillar"]) == [
        "S - Safety", "Q - Quality", "D - Delivery", "C - Cost", "C - Cash"
    ]
    assert not ops.today_wc.empty
    assert not ops.skills_matrix.empty
    assert not ops.training_plan.empty
    assert ops.kpis["erp_overdue_count"] >= 1


def test_alerts_sorted_by_severity_and_populated():
    ds = build_sample()
    res = run(ds)
    al = res.alerts

    assert not al.empty
    assert set(al["severity"]).issubset({"Critical", "Warning", "Info"})
    # Critical alerts appear before Warning and Info
    rank = {"Critical": 0, "Warning": 1, "Info": 2}
    ranks = [rank[x] for x in al["severity"]]
    assert ranks == sorted(ranks)
