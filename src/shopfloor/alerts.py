"""Unified schedule, horizon-overflow, materials, capacity, staffing, quality, safety, and ERP alert generator."""

from __future__ import annotations

from datetime import timedelta

import pandas as pd

from shopfloor.bom_mrp import MRPResult
from shopfloor.levelling import LevellingResult
from shopfloor.models import COMPLETED_STATUS, Dataset, Settings
from shopfloor.scheduler import ScheduleResult
from shopfloor.shopfloor_ops import ShopOpsResult

SEV_RANK = {"Critical": 0, "Warning": 1, "Info": 2}


def build_alerts(
    data: Dataset,
    mrp: MRPResult,
    sched: ScheduleResult,
    lev: LevellingResult,
    ops: ShopOpsResult,
    s: Settings,
) -> pd.DataFrame:
    rows: list[dict] = []
    d0 = pd.Timestamp(s.as_of_date)

    def add(severity: str, area: str, ref: str, message: str, action: str, owner: str, due_days: int = 2, impact: float = 0.0) -> None:
        rows.append(
            dict(
                severity=severity,
                area=area,
                reference=ref,
                message=message,
                suggested_action=action,
                owner=owner,
                due_date=d0 + pd.Timedelta(days=due_days),
                financial_impact=round(float(impact), 2),
            )
        )

    # 0. Frozen Operations Forced to Move (e.g. machine breakdown / 0% capacity on frozen day)
    if not sched.operations.empty and "frozen_moved" in sched.operations.columns:
        f_moved = sched.operations[sched.operations["frozen_moved"]]
        for op in f_moved.itertuples():
            old_d = pd.Timestamp(op.frozen_published_start).strftime("%Y-%m-%d") if pd.notna(op.frozen_published_start) else "–"
            new_d = pd.Timestamp(op.start_date).strftime("%Y-%m-%d") if pd.notna(op.start_date) else "Beyond horizon"
            rsn = str(op.frozen_move_reason or f"no capacity on {op.wc_id}")
            add(
                "Critical",
                "Frozen Zone",
                str(op.order_id),
                f"Frozen job moved: {op.order_id} {op.operation} {old_d} → {new_d}, reason: {rsn}",
                f"Alert floor supervisor at {op.wc_id}, verify maintenance/overtime recovery, or re-publish plan.",
                "Production Supervisor",
                due_days=0,
            )

    # 1. Beyond-Horizon, Late & At-Risk Customer Orders
    act_ords = sched.orders[sched.orders["status"] != COMPLETED_STATUS] if not sched.orders.empty else pd.DataFrame()
    for o in act_ords.itertuples():
        if o.schedule_status == "Beyond horizon":
            add(
                "Critical",
                "Horizon Overflow",
                o.order_id,
                f"{o.order_id} ({o.customer}) exceeds the {s.horizon_weeks}-week finite capacity horizon ({o.unscheduled_hours:.1f}h unscheduled; no finish date assigned).",
                "Authorize overtime/subcontracting, add shift capacity, or split/renegotiate customer delivery schedule.",
                "Production Manager",
                due_days=0,
                impact=float(o.penalty_exposure or o.sell_price),
            )
        elif o.variance_days > 0:
            fin_str = f"{o.scheduled_finish:%d %b}" if pd.notna(o.scheduled_finish) else "unscheduled"
            add(
                "Critical",
                "Schedule",
                o.order_id,
                f"{o.order_id} ({o.customer}) finishes {o.variance_days}d past due ({fin_str} vs {o.due_date:%d %b}); bottleneck: {o.bottleneck_wc if o.bottleneck_wc != 'None' else o.gating_factor}.",
                "Apply Lean levelling + crew rebalance, or expedite gating PO / authorize targeted overtime.",
                "Sr. Production Scheduler",
                due_days=1,
                impact=float(o.penalty_exposure or o.sell_price * 0.1),
            )
        elif o.slack_days <= 2:
            add(
                "Warning",
                "Schedule",
                o.order_id,
                f"{o.order_id} ({o.customer}) has only {o.slack_days}d buffer before due date ({o.due_date:%d %b}).",
                "Protect job sequence in frozen window and pre-kit components 24h early.",
                "Sr. Production Scheduler",
                due_days=2,
                impact=float(o.sell_price * 0.05),
            )

    # 2. Job Release Gate Holds
    for r in mrp.order_readiness.itertuples():
        if r.status == COMPLETED_STATUS:
            continue
        if r.ctb_status == "Design hold":
            add(
                "Warning" if (r.due_date - d0).days > 14 else "Critical",
                "Release Gate",
                r.order_id,
                f"{r.order_id} blocked at Job Release Gate: customer/engineering proof sign-off pending until {r.design_ready_date:%d %b}.",
                "Escalate artwork/CAD approval with Project Management & Customer Service before releasing traveller.",
                "Project Management",
                due_days=1,
            )

    # 3. Past-Due & Gating Long-Lead POs
    if not mrp.po_exceptions.empty:
        for po in mrp.po_exceptions.itertuples():
            if "Past due" in po.action:
                add(
                    "Critical",
                    "Materials",
                    po.po_number,
                    f"{po.po_number} ({po.item_id} from {po.supplier_name}) is past promised date ({po.promised_date:%d %b}).",
                    "Contact supplier immediately to lock recovery delivery date or split-ship partial lot.",
                    "Purchasing / Buyer",
                    due_days=1,
                    impact=float(po.line_value),
                )
            elif po.action.startswith("Expedite to"):
                add(
                    "Warning",
                    "Materials",
                    po.po_number,
                    f"{po.po_number} ({po.item_id}, pegged {po.pegged_order_id or 'Shared'}) arrives {po.expected_date:%d %b}, after build need ({po.first_need_date:%d %b}).",
                    f"Evaluate air/rush expedite ({s.currency}{po.expedite_cost:,.0f}) or resequence non-gated jobs ahead.",
                    "Purchasing / Buyer",
                    due_days=2,
                    impact=float(po.expedite_cost),
                )
            elif po.action.startswith("Push out") or po.action.startswith("Excess"):
                add(
                    "Info",
                    "Working Capital",
                    po.po_number,
                    f"{po.po_number} ({po.item_id}) arrives earlier than required or exceeds open order demand ({s.currency}{po.line_value:,.0f}).",
                    f"Defer delivery ({po.action}) to preserve cash and floor storage.",
                    "Purchasing / Buyer",
                    due_days=5,
                    impact=float(po.line_value),
                )

    # 4. Work Centre Capacity Overloads & Campaign Opportunities (data-driven WC names)
    if not sched.weekly_wc_load.empty:
        w4 = sched.weekly_wc_load[sched.weekly_wc_load["week_start"] < d0 + timedelta(days=28)]
        over = w4[w4["utilization_vs_eff_pct"] > s.max_util_pct]
        for wc_id, grp in over.groupby("wc_id"):
            mx = grp.sort_values("utilization_vs_eff_pct", ascending=False).iloc[0]
            sev = "Critical" if mx.utilization_vs_eff_pct >= 99.5 else "Warning"
            add(
                sev,
                "Capacity",
                str(wc_id),
                f"{wc_id} ({mx.work_center}) peaks at {mx.utilization_vs_eff_pct:.0f}% utilization in week of {mx.week_label} ({len(grp)} high-load wk(s)).",
                f"Defer Priority >={s.levelling_min_priority} slack jobs, rebalance cross-trained crew, or add targeted overtime.",
                "Production Manager",
                due_days=2,
            )

    if not lev.campaign_batches.empty:
        tot_save = float(lev.campaign_batches["hours_saved"].sum())
        camp_wcs = ", ".join(
            data.work_centers.loc[data.work_centers["campaign_mode"].str.lower() != "none", "wc_id"].tolist()
        ) or "Campaign WCs"
        if tot_save >= 3.0 and not sched.operations["campaign_saved"].any():
            add(
                "Info",
                "Levelling",
                camp_wcs,
                f"Campaign family/colour batching across {len(lev.campaign_batches)} groups can save ~{tot_save:.1f}h of changeovers.",
                "Enable 'Batch colour / setup campaigns' before publishing the shift dispatch list.",
                "Sr. Production Scheduler",
                due_days=2,
            )

    # 5. Shift Staffing Shortfalls
    if not ops.shift_coverage.empty:
        shorts = ops.shift_coverage[ops.shift_coverage["shortfall"] > 0]
        for sh in shorts.itertuples():
            add(
                "Warning",
                "Staffing",
                f"{sh.wc_id} ({sh.shift})",
                f"{sh.wc_id} {sh.work_center} ({sh.shift} shift) has {sh.home_assigned} of {sh.min_required} required operators assigned.",
                "Reassign cross-trained Level 3 operator for the week and fast-track Level 2 trainee certification.",
                "Production Supervisor",
                due_days=1,
            )

    # 6. Safety, Quality CAPAs & ERP Hygiene
    if ops.kpis.get("open_safety_items", 0) > 0:
        add(
            "Critical",
            "Safety",
            "SQDCC-S",
            f"{ops.kpis['open_safety_items']} open shop-floor safety tag-out / near-miss action awaiting closure.",
            "Complete mechanical replacement and verify sign-off at Tier 1 shift huddle.",
            "Production Supervisor",
            due_days=0,
        )

    if not ops.open_capas.empty:
        for cp in ops.open_capas.head(2).itertuples():
            add(
                "Warning",
                "Quality",
                cp.event_id,
                f"Open CAPA ({cp.capa_status}) at {cp.wc_id} on {cp.order_id}: {cp.defect_type}.",
                f"Verify containment & root cause fix ({cp.root_cause}) with {cp.capa_owner}.",
                cp.capa_owner or "Quality Lead",
                due_days=2,
                impact=float(cp.scrap_cost),
            )

    if not ops.erp_open.empty:
        overdue_erp = ops.erp_open[ops.erp_open["overdue"]]
        if not overdue_erp.empty:
            val = float(overdue_erp["cost_var"].sum())
            add(
                "Warning",
                "ERP Hygiene",
                f"{len(overdue_erp)} items",
                f"{len(overdue_erp)} ERP job completions / variances aged > {s.erp_max_age_days} days ({s.currency}{val:,.0f} open).",
                "Reconcile clockings, scrap backflushes, and post shipped job completions before finance cutoff.",
                "Production Manager",
                due_days=1,
                impact=val,
            )

    out = pd.DataFrame(rows)
    if out.empty:
        return pd.DataFrame(
            columns=["severity", "area", "reference", "message", "suggested_action", "owner", "due_date", "financial_impact"]
        )
    out["_r"] = out["severity"].map(SEV_RANK).fillna(9)
    out = out.sort_values(["_r", "due_date", "financial_impact"], ascending=[True, True, False]).drop(columns="_r").reset_index(drop=True)
    return out
