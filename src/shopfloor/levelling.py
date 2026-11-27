"""Data-driven interactive load levelling, line balancing, campaign grouping, and trade-off advisor."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from shopfloor.bom_mrp import MRPResult, run_mrp
from shopfloor.exchange import apply_material_status
from shopfloor.models import COMPLETED_STATUS, Dataset, Settings
from shopfloor.scheduler import ScheduleConfig, ScheduleResult, compute_staffing_and_rebalance, run_schedule


@dataclass
class LevellingResult:
    line_balance: pd.DataFrame
    rebalance_moves: pd.DataFrame
    levelling_candidates: pd.DataFrame
    campaign_batches: pd.DataFrame
    tradeoff_matrix: pd.DataFrame
    order_prescriptions: pd.DataFrame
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
    respect_frozen_zone: bool = True,
    frozen_plan_ops: pd.DataFrame | None = None,
) -> LevellingResult:
    # 1. 4-Week Tactical Line Balance across Work Centres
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
        wc_order = {w: i for i, w in enumerate(data.work_centers["wc_id"])}
        lb = lb.assign(_o=lb["wc_id"].map(wc_order).fillna(99)).sort_values("_o").drop(columns="_o").reset_index(drop=True)
        peak_u = float(lb["avg_util_pct"].max()) if len(lb) else 0.0
        balance_eff = round(float(lb["avg_util_pct"].mean() / peak_u * 100.0), 1) if peak_u > 0 else 100.0
    else:
        lb = pd.DataFrame()
        balance_eff = 100.0

    _, moves_df = compute_staffing_and_rebalance(data)

    # 2. Data-driven Load Levelling Candidates (reads Settings.levelling_*)
    b_ords = base_sched.orders
    act_base = b_ords[b_ords["status"] != COMPLETED_STATUS].copy() if not b_ords.empty else pd.DataFrame()
    lev_rows: list[dict] = []
    if not act_base.empty:
        min_cal_slack = int(round(s.levelling_min_slack_days * 7.0 / 5.0))
        cands = act_base[
            (act_base["priority"] >= int(s.levelling_min_priority))
            & (act_base["slack_days"] >= min_cal_slack)
            & (act_base["status"] != "In progress")
            & (~act_base["pinned"])
            & (~act_base["frozen"])
        ]
        for c in cands.sort_values("slack_days", ascending=False).itertuples():
            raw_wd = c.slack_days * (5.0 / 7.0)
            defer_wd = min(
                int(s.levelling_max_defer_days),
                max(1, int((raw_wd - float(s.levelling_safety_buffer_days)) * float(s.levelling_defer_fraction))),
            )
            rec_defer = int(round(defer_wd * 7.0 / 5.0))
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
                    benefit=f"Frees early bottleneck capacity for Priority <{s.levelling_min_priority} orders",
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

    # 3. Data-driven Campaign Batching Opportunities (reads work_centers.campaign_mode & campaign_setup_factor!)
    camp_wcs = data.work_centers[
        (data.work_centers["campaign_mode"].str.lower() != "none")
        & (data.work_centers["campaign_setup_factor"] < 0.999)
    ]
    camp_wc_factors = dict(zip(camp_wcs["wc_id"], camp_wcs["campaign_setup_factor"], strict=False))
    camp_wc_labels = ", ".join(f"{r.wc_id} {r.name}" for r in camp_wcs.itertuples())

    bom_make_subs: dict[str, list[str]] = {}
    items_type = dict(zip(data.items["item_id"], data.items["item_type"], strict=False))
    for b in data.bom.itertuples():
        if items_type.get(b.component_item) == "Make":
            bom_make_subs.setdefault(b.parent_item, []).append(b.component_item)

    camp_rows: list[dict] = []
    open_raw = data.orders[data.orders["status"] != COMPLETED_STATUS]
    if not open_raw.empty and camp_wc_factors:
        for cgrp, grp in open_raw.groupby("colour_group"):
            if len(grp) < 2:
                continue
            unbatched_setup = 0.0
            weighted_save = 0.0
            n_jobs = len(grp)
            for o in grp.itertuples():
                fams_used = [o.product_family, *bom_make_subs.get(o.item_id, [])]
                rt = data.routings[
                    (data.routings["product_family"].isin(fams_used))
                    & (data.routings["wc_id"].isin(camp_wc_factors))
                ]
                for r in rt.itertuples():
                    sh = float(r.setup_hours)
                    fac = float(camp_wc_factors[r.wc_id])
                    unbatched_setup += sh
                    weighted_save += sh * ((n_jobs - 1) / n_jobs) * (1.0 - fac)
            saved = round(weighted_save, 1)
            if saved >= 1.0:
                camp_rows.append(
                    dict(
                        colour_campaign=cgrp,
                        matching_orders=n_jobs,
                        order_list=", ".join(grp["order_id"].tolist()),
                        unbatched_setup_hrs=round(unbatched_setup, 1),
                        campaign_setup_hrs=round(unbatched_setup - saved, 1),
                        hours_saved=saved,
                        affected_work_centers=camp_wc_labels,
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

    # 4. Multi-Option Trade-Off Simulator (7 Strategies, dynamic descriptions, no hard-coded WC IDs)
    rebal_targets = ", ".join(sorted(set(moves_df["to_wc"]))) if not moves_df.empty else "bottleneck cells"
    # with FlowLine material status loaded, FlowLine's dates gate those orders in this scenario too
    exp_mrp = apply_material_status(run_mrp(data, s, supplier_delay=supplier_delay, expedite_pos=True), data, s)[0]
    fz_kw = dict(respect_frozen_zone=respect_frozen_zone, frozen_plan_ops=frozen_plan_ops)

    strategies: list[tuple[str, bool, ScheduleConfig, str]] = [
        (
            "0. Base Schedule (As-Is)",
            False,
            ScheduleConfig(dispatch_rule="Priority then Due Date", **fz_kw),
            "Current unlevelled baseline",
        ),
        (
            "1. Level Slack Jobs ($0)",
            False,
            ScheduleConfig(dispatch_rule="Priority then Due Date", level_load=True, **fz_kw),
            f"Defer Priority >={s.levelling_min_priority} high-slack jobs out of peak weeks",
        ),
        (
            "2. Campaign Colour Batching ($0)",
            False,
            ScheduleConfig(dispatch_rule="Setup / Colour Campaign", batch_setups=True, **fz_kw),
            "Sequence matching campaign families consecutively",
        ),
        (
            "3. Rebalance Cross-Trained Crew ($0)",
            False,
            ScheduleConfig(dispatch_rule="Priority then Due Date", rebalance_operators=True, **fz_kw),
            f"Transfer certified Level 3+ operators to {rebal_targets}",
        ),
        (
            "4. Combined Lean Levers ($0)",
            False,
            ScheduleConfig(
                dispatch_rule="Priority then Due Date",
                level_load=True,
                batch_setups=True,
                rebalance_operators=True,
                **fz_kw,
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
                **fz_kw,
            ),
            f"Unlock 60% bottleneck overtime ({s.overtime_trigger} trigger)",
        ),
        (
            "6. Full Recovery (Lean + Expedite + OT/Sub)",
            True,
            ScheduleConfig(
                dispatch_rule="Critical Ratio (CR)",
                level_load=True,
                batch_setups=True,
                rebalance_operators=True,
                overtime_cap_pct=85.0,
                subcontract_overflow=True,
                **fz_kw,
            ),
            "Expedite gating POs + targeted OT & capped vendor subcontracting",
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
                beyond_horizon=int(k.get("orders_beyond_horizon", 0)),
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

    # 5. Per-Order Trade-Off Prescriptions (data-driven bottleneck references)
    wc_ot_rates = dict(zip(data.work_centers["wc_id"], data.work_centers["ot_hourly_rate"], strict=False))
    default_bneck = str(base_sched.kpis.get("peak_bottleneck", "bottleneck WC")).split(" ")[0]
    pres_rows: list[dict] = []
    if not act_base.empty:
        risky = act_base[act_base["schedule_status"].isin(["Beyond horizon", "Late", "At risk (<=2d buffer)"])].sort_values(
            ["variance_days", "priority"], ascending=[False, True]
        )
        po_exp = base_mrp.po_exceptions
        for r in risky.itertuples():
            if r.schedule_status == "Beyond horizon":
                root = f"Capacity exceeded across {s.horizon_weeks}-wk horizon ({r.unscheduled_hours:.1f}h unscheduled)"
                primary = "Extend horizon, offload overflow to subcontract vendor, or renegotiate delivery tranche"
                alt = "Unlock weekend/shift overtime on primary bottleneck work centres"
                est_cost = 0.0
            elif r.ctb_status == "Design hold":
                root = f"Design/proof hold ({r.gating_factor})"
                primary = f"Escalate customer artwork/CAD sign-off within 24h ({s.currency}0)"
                alt = "Pre-kit stocked raw material so cutting starts same day sign-off clears"
                est_cost = 0.0
            elif r.ctb_status == "Material delay":
                pegged = po_exp[po_exp["pegged_order_id"] == r.order_id] if not po_exp.empty else pd.DataFrame()
                exp_fee = float(pegged["expedite_cost"].sum()) if not pegged.empty else 0.0
                root = f"Long-lead material gate ({r.gating_factor})"
                primary = (
                    f"Expedite gating PO (~{s.currency}{exp_fee:,.0f}) vs {s.currency}{r.penalty_exposure:,.0f} late exposure"
                    if exp_fee > 0
                    else "Expedite supplier delivery or request split-shipment of initial batch"
                )
                alt = "Run unaffected sub-assemblies ahead so final assembly starts upon receipt"
                est_cost = exp_fee
            else:
                bwc = r.bottleneck_wc.split(" ")[0] if (r.bottleneck_wc and r.bottleneck_wc != "None") else default_bneck
                ot_est = round(8.0 * float(wc_ot_rates.get(bwc, 95.0)), 0)
                root = f"Shop capacity queue at {r.bottleneck_wc if r.bottleneck_wc != 'None' else bwc}"
                primary = f"Level Priority >={s.levelling_min_priority} slack jobs + rebalance cross-trained crew ({s.currency}0)"
                alt = f"Authorize ~8h targeted overtime on {bwc} (~{s.currency}{ot_est:,.0f})"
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
