"""Interactive load levelling, line balancing, setup campaign grouping, and multi-option trade-off advisor."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from shopfloor.bom_mrp import MRPResult, run_mrp
from shopfloor.models import COMPLETED_STATUS, Dataset, Settings
from shopfloor.scheduler import ScheduleConfig, ScheduleResult, compute_staffing_and_rebalance, run_schedule


@dataclass
class LevellingResult:
    line_balance: pd.DataFrame            # 4-week work-centre load vs capacity & balance index
    rebalance_moves: pd.DataFrame         # Concrete cross-trained operator shift moves
    levelling_candidates: pd.DataFrame    # Flexible orders with slack that can shift out of peak weeks
    campaign_batches: pd.DataFrame        # Colour / product family setup-saving campaign opportunities
    tradeoff_matrix: pd.DataFrame         # 7-strategy trade-off comparison (Cost vs OTD vs Peak Util vs Net Benefit)
    order_prescriptions: pd.DataFrame     # Per-late-order root cause & lowest-cost recovery prescription
    balance_efficiency_pct: float = 0.0
    best_zero_cost_option: str = ""
    best_roi_option: str = ""


def analyze_levelling_and_tradeoffs(
    data: Dataset,
    base_mrp: MRPResult,
    base_sched: ScheduleResult,
    cur_sched: ScheduleResult,
    s: Settings,
    supplier_delay: dict[str, int] | None = None,
) -> LevellingResult:
    # 1. 4-Week Tactical Line Balance across Work Centres (using active scenario cur_sched)
    wk = cur_sched.weekly_wc_load
    if not wk.empty:
        first4_weeks = sorted(wk["week_start"].unique())[:4]
        w4 = wk[wk["week_start"].isin(first4_weeks)]
        lb = (
            w4.groupby(["wc_id", "work_center", "department"], as_index=False)
            .agg(
                cap_4wk=("effective_capacity", "sum"),
                reg_cap_4wk=("regular_capacity", "sum"),
                demand_4wk=("total_demand_hours", "sum"),
                inhouse_4wk=("scheduled_inhouse_hours", "sum"),
                setup_4wk=("setup_hours", "sum"),
                ot_4wk=("overtime_hours", "sum"),
                sub_4wk=("subcontract_hours", "sum"),
                peak_week_util_pct=("utilization_vs_eff_pct", "max"),
            )
        )
        lb["avg_util_pct"] = np.where(lb["cap_4wk"] > 0, (lb["inhouse_4wk"] / lb["cap_4wk"] * 100.0).round(1), 0.0)
        lb["imbalance_status"] = np.where(
            lb["peak_week_util_pct"] > s.max_util_pct,
            "Bottleneck / Overloaded",
            np.where(lb["avg_util_pct"] < 55.0, "Under-loaded (Donor pool)", "Balanced"),
        )
        # Preserve WC order
        wc_order = {w: i for i, w in enumerate(data.work_centers["wc_id"])}
        lb = lb.assign(_o=lb["wc_id"].map(wc_order).fillna(99)).sort_values("_o").drop(columns="_o").reset_index(drop=True)
        peak_u = float(lb["avg_util_pct"].max()) if len(lb) else 0.0
        balance_eff = round(float(lb["avg_util_pct"].mean() / peak_u * 100.0), 1) if peak_u > 0 else 100.0
    else:
        lb = pd.DataFrame()
        balance_eff = 100.0

    _, moves_df = compute_staffing_and_rebalance(data)

    # 2. Load Levelling Candidates (from base_sched so user always sees which orders have slack to level)
    b_ords = base_sched.orders
    act_base = b_ords[b_ords["status"] != COMPLETED_STATUS].copy() if not b_ords.empty else pd.DataFrame()
    lev_rows: list[dict] = []
    if not act_base.empty:
        cands = act_base[(act_base["priority"] >= 3) & (act_base["slack_days"] >= 6) & (act_base["status"] != "In progress")]
        for c in cands.sort_values("slack_days", ascending=False).itertuples():
            rec_defer = min(10, max(3, int((c.slack_days - 5) * 0.6)))
            lev_rows.append(
                dict(
                    order_id=c.order_id,
                    customer=c.customer,
                    product_family=c.product_family,
                    priority=int(c.priority),
                    scheduled_start=c.scheduled_start,
                    scheduled_finish=c.scheduled_finish,
                    due_date=c.due_date,
                    current_slack_days=int(c.slack_days),
                    suggested_defer_days=rec_defer,
                    hours_shifted=float(c.total_hours),
                    benefit="Frees Week 1-2 Fabrication, Coating & Print capacity for Priority 1-2 rush orders",
                )
            )
    lev_df = pd.DataFrame(
        lev_rows,
        columns=[
            "order_id", "customer", "product_family", "priority", "scheduled_start",
            "scheduled_finish", "due_date", "current_slack_days", "suggested_defer_days",
            "hours_shifted", "benefit",
        ],
    )

    # 3. Colour / Product Campaign Batching Opportunities
    camp_rows: list[dict] = []
    open_raw = data.orders[data.orders["status"] != COMPLETED_STATUS]
    if not open_raw.empty:
        for cgrp, grp in open_raw.groupby("colour_group"):
            if len(grp) < 2:
                continue
            # Estimate setup hours at WC-04 and WC-05 across these orders
            unbatched_setup = 0.0
            for o in grp.itertuples():
                rt = data.routings[
                    (data.routings["product_family"] == o.product_family)
                    & (data.routings["wc_id"].isin(["WC-04", "WC-05", "WC-02"]))
                    & (data.routings["seq"] >= int(o.from_seq))
                ]
                unbatched_setup += float(rt["setup_hours"].sum())
            # First job pays full setup, subsequent jobs save 65%
            n_jobs = len(grp)
            saved = round(unbatched_setup * ((n_jobs - 1) / n_jobs) * 0.65, 1)
            if saved >= 1.5:
                camp_rows.append(
                    dict(
                        colour_campaign=cgrp,
                        matching_orders=n_jobs,
                        order_list=", ".join(grp["order_id"].tolist()),
                        unbatched_setup_hrs=round(unbatched_setup, 1),
                        campaign_setup_hrs=round(unbatched_setup - saved, 1),
                        hours_saved=saved,
                        affected_work_centers="WC-04 Powder Booth, WC-05 UV Print, WC-02 CNC",
                    )
                )
    camp_df = pd.DataFrame(
        camp_rows,
        columns=[
            "colour_campaign", "matching_orders", "order_list", "unbatched_setup_hrs",
            "campaign_setup_hrs", "hours_saved", "affected_work_centers",
        ],
    )
    if not camp_df.empty:
        camp_df = camp_df.sort_values("hours_saved", ascending=False).reset_index(drop=True)

    # 4. Multi-Option Trade-Off Simulator (7 Strategies)
    exp_mrp = run_mrp(data, s, supplier_delay=supplier_delay, expedite_pos=True)
    strategies: list[tuple[str, bool, ScheduleConfig, str]] = [
        (
            "0. Base Schedule (As-Is)",
            False,
            ScheduleConfig(dispatch_rule="Priority then Due Date"),
            "Current unlevelled baseline",
        ),
        (
            "1. Level Slack Jobs ($0)",
            False,
            ScheduleConfig(dispatch_rule="Priority then Due Date", level_load=True),
            "Defer Priority 3+ high-slack jobs out of Weeks 1-2",
        ),
        (
            "2. Campaign Colour Batching ($0)",
            False,
            ScheduleConfig(dispatch_rule="Setup / Colour Campaign", batch_setups=True),
            "Sequence matching colour & substrate families together",
        ),
        (
            "3. Rebalance Cross-Trained Crew ($0)",
            False,
            ScheduleConfig(dispatch_rule="Priority then Due Date", rebalance_operators=True),
            "Transfer certified cross-trained operators to WC-03 / WC-06",
        ),
        (
            "4. Combined Lean Levers ($0)",
            False,
            ScheduleConfig(
                dispatch_rule="Priority then Due Date",
                level_load=True,
                batch_setups=True,
                rebalance_operators=True,
            ),
            "Level + Campaign Batch + Crew Rebalance at zero cash outlay",
        ),
        (
            "5. Lean + Targeted Overtime",
            False,
            ScheduleConfig(
                dispatch_rule="Priority then Due Date",
                level_load=True,
                batch_setups=True,
                rebalance_operators=True,
                overtime_cap_pct=60.0,
            ),
            "Add up to 60% bottleneck overtime where Lean levers still queue",
        ),
        (
            "6. Full Recovery (Lean + Expedite + OT/Sub)",
            True,
            ScheduleConfig(
                dispatch_rule="Critical Ratio (CR)",
                level_load=True,
                batch_setups=True,
                rebalance_operators=True,
                overtime_cap_pct=75.0,
                subcontract_overflow=True,
            ),
            "Expedite gating long-lead POs + targeted OT & overflow subcontract",
        ),
    ]

    base_pen = float(base_sched.kpis.get("penalty_exposure", 0.0))
    tm_rows: list[dict] = []
    for label, use_exp, scfg, summary in strategies:
        m_used = exp_mrp if use_exp else base_mrp
        sr = run_schedule(data, m_used, s, scfg)
        k = sr.kpis
        exp_cost = float(m_used.expedite_cost_used) if use_exp else 0.0
        inc_cost = round(float(k["overtime_cost"]) + float(k["subcontract_cost"]) + exp_cost, 2)
        pen_exp = float(k["penalty_exposure"])
        pen_saved = round(max(0.0, base_pen - pen_exp), 2)
        net_gain = round(pen_saved - inc_cost, 2)
        tm_rows.append(
            dict(
                option=label,
                lever_summary=summary,
                otd_pct=float(k["otd_pct"]),
                late_orders=int(k["orders_late"]),
                late_days=int(k["total_late_days"]),
                peak_util_pct=float(k["peak_util_pct"]),
                setup_hours=float(k["total_setup_hours"]),
                overtime_hours=float(k["total_overtime_hours"]),
                subcontract_hours=float(k["total_subcontract_hours"]),
                expedite_cost=round(exp_cost, 2),
                incremental_cost=inc_cost,
                penalty_exposure=round(pen_exp, 2),
                penalties_avoided=pen_saved,
                net_benefit=net_gain,
            )
        )
    tm_df = pd.DataFrame(tm_rows)

    best_zero = ""
    best_roi = ""
    if not tm_df.empty:
        zero_df = tm_df[tm_df["incremental_cost"] <= 1.0]
        if not zero_df.empty:
            bz = zero_df.sort_values(["otd_pct", "late_days", "peak_util_pct"], ascending=[False, True, True]).iloc[0]
            best_zero = str(bz["option"])
        br = tm_df.sort_values(["net_benefit", "otd_pct"], ascending=[False, False]).iloc[0]
        best_roi = str(br["option"])
        verdicts = []
        for r in tm_df.itertuples():
            if r.option.startswith("0."):
                verdicts.append("Baseline")
            elif r.option == best_roi and r.option == best_zero:
                verdicts.append("Best Zero-Cost & Best ROI")
            elif r.option == best_zero:
                verdicts.append("Best $0 Lean Option")
            elif r.option == best_roi:
                verdicts.append("Highest Net Financial Gain")
            elif r.otd_pct >= tm_df["otd_pct"].max() - 1e-6:
                verdicts.append("Max Customer OTD")
            else:
                verdicts.append("Single-lever step")
        tm_df["recommendation_tag"] = verdicts

    # 5. Per-Order Trade-Off Prescriptions for Late or Tight Orders
    pres_rows: list[dict] = []
    if not act_base.empty:
        risky = act_base[act_base["schedule_status"].isin(["Late", "At risk (<=2d buffer)"])].sort_values(
            ["variance_days", "priority"], ascending=[False, True]
        )
        po_exp = base_mrp.po_exceptions
        for r in risky.itertuples():
            # Determine primary constraint
            if r.ctb_status == "Design hold":
                root = f"Design/proof hold ({r.gating_factor})"
                primary = "Escalate customer artwork/engineering proof sign-off within 24h ($0)"
                alt = "Pre-kit stocked aluminum & hardware so Laser starts same day sign-off arrives"
                est_cost = 0.0
            elif r.ctb_status == "Material delay":
                pegged = po_exp[po_exp["pegged_order_id"] == r.order_id] if not po_exp.empty else pd.DataFrame()
                exp_fee = float(pegged["expedite_cost"].sum()) if not pegged.empty else 850.0
                root = f"Long-lead material gate ({r.gating_factor})"
                primary = f"Expedite gating PO via air/rush slot (~${exp_fee:,.0f}) vs ${r.penalty_exposure:,.0f} late exposure"
                alt = "Request partial split-shipment from supplier to start chassis assembly early"
                est_cost = exp_fee
            else:
                root = f"Shop capacity queue at {r.bottleneck_wc or 'Fabrication/Print'}"
                primary = "Level Priority 3 slack jobs + rebalance cross-trained operator ($0)"
                alt = f"Authorize 6-10h targeted overtime on {r.bottleneck_wc.split(' ')[0] or 'WC-03'} (~$700-$1,100)"
                est_cost = 0.0

            pres_rows.append(
                dict(
                    order_id=r.order_id,
                    customer=r.customer,
                    priority=int(r.priority),
                    due_date=r.due_date,
                    base_finish=r.scheduled_finish,
                    days_late=max(0, int(r.variance_days)),
                    penalty_at_risk=float(r.penalty_exposure),
                    root_constraint=root,
                    recommended_action=primary,
                    tradeoff_alternative=alt,
                    est_action_cost=round(est_cost, 2),
                )
            )
    pres_df = pd.DataFrame(
        pres_rows,
        columns=[
            "order_id", "customer", "priority", "due_date", "base_finish", "days_late",
            "penalty_at_risk", "root_constraint", "recommended_action", "tradeoff_alternative", "est_action_cost",
        ],
    )

    return LevellingResult(
        line_balance=lb,
        rebalance_moves=moves_df,
        levelling_candidates=lev_df,
        campaign_batches=camp_df,
        tradeoff_matrix=tm_df,
        order_prescriptions=pres_df,
        balance_efficiency_pct=balance_eff,
        best_zero_cost_option=best_zero,
        best_roi_option=best_roi,
    )
