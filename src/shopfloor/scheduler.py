"""Finite-capacity multi-step production scheduler for make-to-order operations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from shopfloor.bom_mrp import MRPResult
from shopfloor.models import COMPLETED_STATUS, Dataset, Settings

DISPATCH_RULES = (
    "Earliest Due Date (EDD)",
    "Priority then Due Date",
    "Critical Ratio (CR)",
    "Setup / Colour Campaign",
)


@dataclass
class ScheduleConfig:
    dispatch_rule: str = "Priority then Due Date"
    level_load: bool = False
    batch_setups: bool = False
    rebalance_operators: bool = False
    overtime_cap_pct: float = 0.0          # 0..100 % of max_ot_hours_week unlocked on bottlenecks
    subcontract_overflow: bool = False
    respect_planned_release: bool = True


@dataclass
class ScheduleResult:
    orders: pd.DataFrame                   # One row per customer order with dates, lateness, slack, bottleneck
    operations: pd.DataFrame               # One row per order x routing operation (Gantt bars)
    weekly_wc_load: pd.DataFrame           # Work centre x week: capacity, regular_load, setup_hours, ot_hours, sub_hours, util_pct
    daily_wc_load: pd.DataFrame            # Work centre x working day load & capacity
    rebalance_moves: pd.DataFrame          # Concrete cross-trained operator moves applied or available
    kpis: dict = field(default_factory=dict)


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _working_days(start_monday: date, n_weeks: int) -> list[date]:
    days: list[date] = []
    for w in range(n_weeks):
        mon = start_monday + timedelta(weeks=w)
        for k in range(5):
            days.append(mon + timedelta(days=k))
    return days


def compute_staffing_and_rebalance(data: Dataset) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Evaluate shift staffing per work centre and identify optimal cross-trained operator transfers.

    Returns:
        coverage_df: wc_id x shift staffing vs min_operators_shift
        moves_df: concrete operator transfers from surplus/non-bottleneck centres to short/bottleneck centres
    """
    wc_df = data.work_centers.copy()
    ops = data.operators[data.operators["active"]].copy()
    sk = data.skills.copy()
    sk_map = {(r.operator_id, r.wc_id): int(r.skill_level) for r in sk.itertuples()}
    wc_names = data.wc_names()

    # Estimate raw routing demand per WC across open orders to know true bottlenecks
    open_ords = data.orders[data.orders["status"] != COMPLETED_STATUS]
    rt_load: dict[str, float] = {w: 0.0 for w in wc_df["wc_id"]}
    for o in open_ords.itertuples():
        sub = data.routings[
            (data.routings["product_family"] == o.product_family) & (data.routings["seq"] >= int(o.from_seq))
        ]
        for r in sub.itertuples():
            rt_load[r.wc_id] = rt_load.get(r.wc_id, 0.0) + float(r.setup_hours) + float(r.run_hours_per_unit) * float(o.qty)

    cov_rows: list[dict] = []
    for wc in wc_df.itertuples():
        shifts = ["Day"] if wc.shifts_per_day == 1 else (["Day", "Afternoon"] if wc.shifts_per_day == 2 else ["Day", "Afternoon", "Night"])
        weekly_cap = float(wc.machines) * float(wc.shifts_per_day) * float(wc.hours_per_shift) * float(wc.days_per_week) * (float(wc.efficiency_pct) / 100.0)
        load_ratio = rt_load.get(wc.wc_id, 0.0) / max(weekly_cap, 1.0)
        for sh in shifts:
            home_ops = ops[(ops["shift"] == sh) & (ops["home_wc_id"] == wc.wc_id)]
            qual_all = [
                op.operator_id
                for op in ops[ops["shift"] == sh].itertuples()
                if sk_map.get((op.operator_id, wc.wc_id), 0) >= 3
            ]
            cov_rows.append(
                dict(
                    wc_id=wc.wc_id,
                    work_center=wc.name,
                    shift=sh,
                    min_required=int(wc.min_operators_shift),
                    home_assigned=len(home_ops),
                    qualified_pool=len(qual_all),
                    shortfall=max(0, int(wc.min_operators_shift) - len(home_ops)),
                    surplus=max(0, len(home_ops) - int(wc.min_operators_shift)),
                    weeks_of_backlog=round(load_ratio, 2),
                )
            )
    cov_df = pd.DataFrame(cov_rows)

    # Identify high-value cross-training transfers on the same shift:
    # 1) Cover direct shift shortfalls first, 2) Boost heaviest backlog bottlenecks (>2.2 weeks backlog)
    moves: list[dict] = []
    used_ops: set[str] = set()
    if not cov_df.empty:
        # Candidate receivers: shortfalls > 0 or heavy backlog
        receivers = cov_df[(cov_df["shortfall"] > 0) | (cov_df["weeks_of_backlog"] >= 2.2)].sort_values(
            ["shortfall", "weeks_of_backlog"], ascending=False
        )
        cov_lookup = {(r.wc_id, r.shift): r for r in cov_df.itertuples()}
        donor_used: dict[tuple[str, str], int] = {}

        for rec in receivers.itertuples():
            sh_ops = ops[(ops["shift"] == rec.shift) & (ops["home_wc_id"] != rec.wc_id)]
            for cand in sh_ops.itertuples():
                if cand.operator_id in used_ops:
                    continue
                lvl = sk_map.get((cand.operator_id, rec.wc_id), 0)
                if lvl < 3:
                    continue
                donor_info = cov_lookup.get((cand.home_wc_id, rec.shift))
                if donor_info is None:
                    continue
                already_taken = donor_used.get((cand.home_wc_id, rec.shift), 0)
                rem_home = donor_info.home_assigned - already_taken
                # Allow transfer if donor has surplus OR donor has much lighter backlog (< 1.8 wks) and keeps >=1 operator
                can_spare = (rem_home > donor_info.min_required) or (
                    rec.shortfall > 0 and donor_info.weeks_of_backlog + 0.5 < rec.weeks_of_backlog and rem_home >= max(1, donor_info.min_required - 1)
                )
                if can_spare:
                    used_ops.add(cand.operator_id)
                    donor_used[(cand.home_wc_id, rec.shift)] = already_taken + 1
                    hrs_gain = round(8.0 * 5.0 * 0.88, 1)  # ~35.2 effective std hrs/week unlocked
                    moves.append(
                        dict(
                            operator_id=cand.operator_id,
                            operator_name=cand.name,
                            shift=rec.shift,
                            from_wc=cand.home_wc_id,
                            from_wc_name=wc_names.get(cand.home_wc_id, cand.home_wc_id),
                            to_wc=rec.wc_id,
                            to_wc_name=rec.work_center,
                            skill_level=lvl,
                            weekly_hours_gained=hrs_gain,
                            reason="Covers shift staffing gap" if rec.shortfall > 0 else "Relieves bottleneck queue",
                        )
                    )
                    break

    moves_df = pd.DataFrame(
        moves,
        columns=[
            "operator_id", "operator_name", "shift", "from_wc", "from_wc_name",
            "to_wc", "to_wc_name", "skill_level", "weekly_hours_gained", "reason",
        ],
    )
    return cov_df, moves_df


def run_schedule(
    data: Dataset,
    mrp: MRPResult,
    s: Settings,
    cfg: ScheduleConfig | None = None,
) -> ScheduleResult:
    cfg = cfg or ScheduleConfig()
    w0 = _monday(s.as_of_date)
    n_weeks = max(4, int(s.horizon_weeks))
    work_days = _working_days(w0, n_weeks)
    weeks = [w0 + timedelta(weeks=w) for w in range(n_weeks)]

    def next_work_idx(dt: date) -> int:
        if dt <= work_days[0]:
            return 0
        for i, wd in enumerate(work_days):
            if wd >= dt:
                return i
        return len(work_days) - 1

    cov_df, moves_df = compute_staffing_and_rebalance(data)
    wc_idx = data.work_centers.set_index("wc_id")

    # Compute staffing factor per WC (before and after rebalancing)
    staff_factor: dict[str, float] = {}
    rebal_bonus_wk: dict[str, float] = {w: 0.0 for w in wc_idx.index}
    for wc_id, grp in cov_df.groupby("wc_id"):
        req = float(grp["min_required"].sum())
        ass = float(grp["home_assigned"].sum())
        staff_factor[wc_id] = min(1.0, ass / req) if req > 0 else 1.0

    if cfg.rebalance_operators and not moves_df.empty:
        # Adjust assigned counts per WC
        adj_ass = cov_df.groupby("wc_id")["home_assigned"].sum().to_dict()
        req_tot = cov_df.groupby("wc_id")["min_required"].sum().to_dict()
        for mv in moves_df.itertuples():
            adj_ass[mv.from_wc] = max(1, adj_ass.get(mv.from_wc, 1) - 1)
            adj_ass[mv.to_wc] = adj_ass.get(mv.to_wc, 0) + 1
            # If receiver already meets min_required, extra cross-trained operator adds 35% of a shift cell output via assist/setup prep
            if adj_ass[mv.to_wc] > req_tot.get(mv.to_wc, 0):
                rebal_bonus_wk[mv.to_wc] = rebal_bonus_wk.get(mv.to_wc, 0.0) + 14.0
        for wc_id in wc_idx.index:
            req = float(req_tot.get(wc_id, 1))
            staff_factor[wc_id] = min(1.0, float(adj_ass.get(wc_id, req)) / max(req, 1.0))

    # Build calendar lookup: (wc_id, week_monday) -> factor
    cal_map: dict[tuple[str, date], float] = {}
    for c in data.capacity_calendar.itertuples():
        if pd.isna(c.week_start):
            continue
        wm = _monday(pd.Timestamp(c.week_start).date())
        targets = list(wc_idx.index) if str(c.wc_id).upper() in ("ALL", "") else [str(c.wc_id)]
        for t in targets:
            cal_map[(t, wm)] = float(c.available_pct) / 100.0

    # Daily regular & max overtime capacity matrices: wc_id -> array of len(work_days)
    reg_cap: dict[str, np.ndarray] = {}
    ot_cap: dict[str, np.ndarray] = {}
    for wc in data.work_centers.itertuples():
        daily_base = (
            float(wc.machines)
            * float(wc.shifts_per_day)
            * float(wc.hours_per_shift)
            * (float(wc.efficiency_pct) / 100.0)
            * staff_factor.get(wc.wc_id, 1.0)
            + rebal_bonus_wk.get(wc.wc_id, 0.0) / 5.0
        )
        rc = np.zeros(len(work_days), dtype=float)
        oc = np.zeros(len(work_days), dtype=float)
        daily_ot_max = (float(wc.max_ot_hours_week) * (float(cfg.overtime_cap_pct) / 100.0)) / 5.0
        for i, wd in enumerate(work_days):
            wm = _monday(wd)
            cf = cal_map.get((wc.wc_id, wm), 1.0)
            rc[i] = round(daily_base * cf, 3)
            oc[i] = round(daily_ot_max * cf, 3)
        reg_cap[wc.wc_id] = rc
        ot_cap[wc.wc_id] = oc

    reg_left = {k: v.copy() for k, v in reg_cap.items()}
    ot_left = {k: v.copy() for k, v in ot_cap.items()}
    reg_used = {k: np.zeros(len(work_days), dtype=float) for k in reg_cap}
    setup_used = {k: np.zeros(len(work_days), dtype=float) for k in reg_cap}
    ot_used = {k: np.zeros(len(work_days), dtype=float) for k in reg_cap}
    sub_used = {k: np.zeros(len(work_days), dtype=float) for k in reg_cap}
    last_group_on_wc_week: dict[tuple[str, int], str] = {}

    # Prepare active orders with readiness gates and estimated work content
    mrp_idx = mrp.order_readiness.set_index("order_id") if not mrp.order_readiness.empty else pd.DataFrame()
    ords = data.orders.copy()

    work_est_days: dict[str, float] = {}
    work_est_hrs: dict[str, float] = {}
    for o in ords.itertuples():
        sub = data.routings[
            (data.routings["product_family"] == o.product_family) & (data.routings["seq"] >= int(o.from_seq))
        ]
        tot_h = 0.0
        est_d = 0.0
        for r in sub.itertuples():
            h = float(r.setup_hours) + float(r.run_hours_per_unit) * float(o.qty)
            tot_h += h
            wc_daily = max(float(reg_cap.get(r.wc_id, np.array([8.0])).mean()), 4.0)
            est_d += max(0.5, h / wc_daily) + float(r.transfer_batch_days)
        work_est_hrs[o.order_id] = tot_h
        work_est_days[o.order_id] = est_d

    # Build scheduling table for active orders
    active_list: list[dict] = []
    completed_rows: list[dict] = []
    for o in ords.itertuples():
        due_dt = pd.Timestamp(o.due_date).date() if pd.notna(o.due_date) else (s.as_of_date + timedelta(days=30))
        rel_dt = pd.Timestamp(o.planned_release_date).date() if pd.notna(o.planned_release_date) else s.as_of_date
        gate_dt = (
            pd.Timestamp(mrp_idx.loc[o.order_id, "release_gate_date"]).date()
            if (not mrp_idx.empty and o.order_id in mrp_idx.index)
            else s.as_of_date
        )
        ctb_st = (
            str(mrp_idx.loc[o.order_id, "ctb_status"])
            if (not mrp_idx.empty and o.order_id in mrp_idx.index)
            else "Ready now"
        )
        gating_fac = (
            str(mrp_idx.loc[o.order_id, "gating_factor"])
            if (not mrp_idx.empty and o.order_id in mrp_idx.index)
            else ""
        )

        if o.status == COMPLETED_STATUS:
            completed_rows.append(
                dict(
                    order_id=o.order_id,
                    customer=o.customer,
                    project_name=o.project_name,
                    product_family=o.product_family,
                    colour_group=o.colour_group,
                    qty=float(o.qty),
                    priority=int(o.priority),
                    status=o.status,
                    ctb_status="Completed",
                    release_gate_date=pd.Timestamp(s.as_of_date),
                    planned_start=pd.Timestamp(rel_dt),
                    scheduled_start=pd.Timestamp(rel_dt),
                    scheduled_finish=pd.Timestamp(due_dt),
                    due_date=pd.Timestamp(due_dt),
                    variance_days=0,
                    slack_days=0,
                    total_hours=0.0,
                    setup_hours=0.0,
                    overtime_hours=0.0,
                    subcontract_hours=0.0,
                    schedule_status="Completed",
                    bottleneck_wc="",
                    gating_factor="Completed",
                    sell_price=float(o.sell_price),
                    penalty_per_day=float(o.penalty_per_day),
                    penalty_exposure=0.0,
                    levelled_days=0,
                )
            )
            continue

        earliest = max(s.as_of_date, gate_dt)
        if cfg.respect_planned_release and o.status == "Open":
            earliest = max(earliest, rel_dt)

        avail_cal_days = max(1.0, float((due_dt - earliest).days) * (5.0 / 7.0))
        est_d = max(1.0, work_est_days.get(o.order_id, 3.0))
        cr = avail_cal_days / est_d
        raw_slack_workdays = avail_cal_days - est_d

        # Interactive Load Levelling: pace flexible high-slack jobs (priority >= 3, slack >= 7 workdays)
        # so they don't clog Weeks 1-2 ahead of tight rush / material-gated orders!
        levelled_shift_days = 0
        if cfg.level_load and int(o.priority) >= 3 and o.status != "In progress" and raw_slack_workdays >= 7.0:
            # Hold back up to 55% of excess slack (capped at 12 calendar days), keeping >= 5 workdays safety buffer
            defer_workdays = min(8, int((raw_slack_workdays - 5.0) * 0.6))
            if defer_workdays >= 2:
                levelled_shift_days = int(round(defer_workdays * 7.0 / 5.0))
                earliest = earliest + timedelta(days=levelled_shift_days)

        active_list.append(
            dict(
                row=o,
                due_dt=due_dt,
                rel_dt=rel_dt,
                gate_dt=gate_dt,
                earliest=earliest,
                ctb_st=ctb_st,
                gating_fac=gating_fac,
                cr=cr,
                raw_slack=raw_slack_workdays,
                levelled_days=levelled_shift_days,
            )
        )

    # Sequence active orders according to dispatch_rule (In progress always goes first!)
    rule = cfg.dispatch_rule
    if cfg.batch_setups or rule == "Setup / Colour Campaign":
        # Group within 8-day urgency buckets by colour_group & product_family while keeping In-progress & P1 safe
        active_list.sort(
            key=lambda x: (
                0 if x["row"].status == "In progress" else 1,
                1 if (cfg.level_load and x["levelled_days"] > 0) else 0,
                int((x["due_dt"] - s.as_of_date).days // 9),
                x["row"].colour_group,
                x["row"].product_family,
                int(x["row"].priority),
                x["due_dt"],
            )
        )
    elif rule == "Earliest Due Date (EDD)":
        active_list.sort(
            key=lambda x: (
                0 if x["row"].status == "In progress" else 1,
                1 if (cfg.level_load and x["levelled_days"] > 0) else 0,
                x["due_dt"],
                int(x["row"].priority),
                x["earliest"],
            )
        )
    elif rule == "Critical Ratio (CR)":
        active_list.sort(
            key=lambda x: (
                0 if x["row"].status == "In progress" else 1,
                1 if (cfg.level_load and x["levelled_days"] > 0) else 0,
                x["cr"],
                int(x["row"].priority),
                x["due_dt"],
            )
        )
    else:  # "Priority then Due Date"
        active_list.sort(
            key=lambda x: (
                0 if x["row"].status == "In progress" else 1,
                # Without load levelling, already-released floor jobs queue ahead of Open orders
                0 if (not cfg.level_load and x["row"].status == "Released") else 1,
                1 if (cfg.level_load and x["levelled_days"] > 0) else 0,
                int(x["row"].priority),
                x["due_dt"],
                x["earliest"],
            )
        )

    op_rows: list[dict] = []
    ord_out: list[dict] = []

    for item in active_list:
        o = item["row"]
        due_dt: date = item["due_dt"]
        due_idx = next_work_idx(due_dt)
        cur_idx = next_work_idx(item["earliest"])
        steps = data.routings[
            (data.routings["product_family"] == o.product_family) & (data.routings["seq"] >= int(o.from_seq))
        ].sort_values("seq")

        ord_start_dt: date | None = None
        ord_finish_dt: date = item["earliest"]
        tot_hrs = 0.0
        tot_setup = 0.0
        tot_ot = 0.0
        tot_sub = 0.0
        wait_by_wc: dict[str, int] = {}

        for stp in steps.itertuples():
            wc_id = str(stp.wc_id)
            wc_row = wc_idx.loc[wc_id]
            # Setup reduction if matching colour_group (on Paint/Print) or product_family in same week
            grp_key = f"{o.colour_group}" if wc_id in ("WC-04", "WC-05") else f"{o.product_family}:{o.colour_group}"
            wk_num = cur_idx // 5
            prev_grp = last_group_on_wc_week.get((wc_id, wk_num))
            same_campaign = prev_grp == grp_key
            setup_mult = 0.35 if same_campaign else 1.0
            eff_setup = round(float(stp.setup_hours) * setup_mult, 2)
            run_hrs = round(float(stp.run_hours_per_unit) * float(o.qty), 2)
            req_hrs = eff_setup + run_hrs
            rem = req_hrs
            setup_rem = eff_setup

            d_idx = cur_idx
            step_start_idx: int | None = None
            step_end_idx = cur_idx
            step_ot = 0.0
            step_sub = 0.0
            waited_days = 0

            while rem > 1e-6 and d_idx < len(work_days):
                avail_reg = reg_left[wc_id][d_idx]
                if avail_reg > 0.05:
                    if step_start_idx is None:
                        step_start_idx = d_idx
                    take_reg = min(rem, avail_reg)
                    reg_left[wc_id][d_idx] -= take_reg
                    reg_used[wc_id][d_idx] += take_reg
                    s_take = min(setup_rem, take_reg)
                    setup_used[wc_id][d_idx] += s_take
                    setup_rem -= s_take
                    rem -= take_reg
                    step_end_idx = d_idx
                else:
                    if step_start_idx is None:
                        waited_days += 1

                # Use overtime if regular capacity on this day is full and order is tight / behind
                if rem > 1e-6 and ot_left[wc_id][d_idx] > 0.05 and (d_idx + 2 >= due_idx or int(o.priority) <= 2 or waited_days >= 1):
                    if step_start_idx is None:
                        step_start_idx = d_idx
                    take_ot = min(rem, ot_left[wc_id][d_idx])
                    ot_left[wc_id][d_idx] -= take_ot
                    ot_used[wc_id][d_idx] += take_ot
                    s_take = min(setup_rem, take_ot)
                    setup_used[wc_id][d_idx] += s_take
                    setup_rem -= s_take
                    rem -= take_ot
                    step_ot += take_ot
                    step_end_idx = d_idx

                # Subcontract overflow if enabled, WC supports it, and order is approaching/past due date
                if (
                    rem > 1e-6
                    and cfg.subcontract_overflow
                    and bool(wc_row["subcontract_capable"])
                    and (d_idx >= max(0, due_idx - 2) or waited_days >= 3)
                ):
                    if step_start_idx is None:
                        step_start_idx = d_idx
                    take_sub = rem
                    sub_used[wc_id][d_idx] += take_sub
                    rem = 0.0
                    step_sub += take_sub
                    step_end_idx = d_idx
                    break

                if rem > 1e-6:
                    d_idx += 1

            # Fallback if horizon exceeded: book remaining on last horizon day so nothing disappears
            if rem > 1e-6:
                last_i = len(work_days) - 1
                if step_start_idx is None:
                    step_start_idx = last_i
                reg_used[wc_id][last_i] += rem
                step_end_idx = last_i
                rem = 0.0

            s_idx = step_start_idx if step_start_idx is not None else cur_idx
            last_group_on_wc_week[(wc_id, step_end_idx // 5)] = grp_key
            wait_by_wc[wc_id] = wait_by_wc.get(wc_id, 0) + waited_days

            s_dt = work_days[s_idx]
            f_dt = work_days[step_end_idx]
            if ord_start_dt is None or s_dt < ord_start_dt:
                ord_start_dt = s_dt
            if f_dt > ord_finish_dt:
                ord_finish_dt = f_dt

            tot_hrs += req_hrs
            tot_setup += eff_setup
            tot_ot += step_ot
            tot_sub += step_sub

            op_rows.append(
                dict(
                    order_id=o.order_id,
                    customer=o.customer,
                    product_family=o.product_family,
                    colour_group=o.colour_group,
                    priority=int(o.priority),
                    seq=int(stp.seq),
                    wc_id=wc_id,
                    work_center=str(wc_row["name"]),
                    operation=str(stp.operation),
                    start_date=pd.Timestamp(s_dt),
                    finish_date=pd.Timestamp(f_dt + timedelta(days=1)),  # inclusive visual end for Gantt
                    work_days_span=max(1, step_end_idx - s_idx + 1),
                    queue_wait_days=waited_days,
                    setup_hours=round(eff_setup, 2),
                    run_hours=round(run_hrs, 2),
                    total_hours=round(req_hrs, 2),
                    overtime_hours=round(step_ot, 2),
                    subcontract_hours=round(step_sub, 2),
                    campaign_saved=same_campaign,
                )
            )

            # Advance cur_idx for next routing step (finish day + transfer/cure lag; small overlap allowed if multi-unit)
            lag = int(stp.transfer_batch_days)
            cur_idx = min(len(work_days) - 1, step_end_idx + lag)

        start_final = ord_start_dt or item["earliest"]
        var_days = (ord_finish_dt - due_dt).days
        slack_cal = (due_dt - ord_finish_dt).days
        bneck_wc = max(wait_by_wc.items(), key=lambda kv: kv[1])[0] if wait_by_wc and max(wait_by_wc.values()) > 0 else ""
        bneck_lbl = f"{bneck_wc} ({wc_idx.loc[bneck_wc, 'name']})" if bneck_wc else "None"

        if var_days > 0:
            sch_st = "Late"
        elif slack_cal <= 2:
            sch_st = "At risk (<=2d buffer)"
        else:
            sch_st = "On time"

        pen_exp = max(0, var_days) * float(o.penalty_per_day)
        ord_out.append(
            dict(
                order_id=o.order_id,
                customer=o.customer,
                project_name=o.project_name,
                product_family=o.product_family,
                colour_group=o.colour_group,
                qty=float(o.qty),
                priority=int(o.priority),
                status=o.status,
                ctb_status=item["ctb_st"],
                release_gate_date=pd.Timestamp(item["gate_dt"]),
                planned_start=pd.Timestamp(item["rel_dt"]),
                scheduled_start=pd.Timestamp(start_final),
                scheduled_finish=pd.Timestamp(ord_finish_dt),
                due_date=pd.Timestamp(due_dt),
                variance_days=int(var_days),
                slack_days=int(slack_cal),
                total_hours=round(tot_hrs, 1),
                setup_hours=round(tot_setup, 1),
                overtime_hours=round(tot_ot, 1),
                subcontract_hours=round(tot_sub, 1),
                schedule_status=sch_st,
                bottleneck_wc=bneck_lbl,
                gating_factor=item["gating_fac"],
                sell_price=float(o.sell_price),
                penalty_per_day=float(o.penalty_per_day),
                penalty_exposure=round(pen_exp, 2),
                levelled_days=int(item["levelled_days"]),
            )
        )

    all_orders_df = pd.DataFrame(ord_out + completed_rows)
    if not all_orders_df.empty:
        all_orders_df = data.orders[["order_id"]].merge(all_orders_df, on="order_id", how="left")

    # Build Daily & Weekly Work Centre Load Tables
    daily_rows: list[dict] = []
    weekly_rows: list[dict] = []
    ot_cost_total = 0.0
    sub_cost_total = 0.0

    for wc in data.work_centers.itertuples():
        wid = wc.wc_id
        for i, wd in enumerate(work_days):
            rc = float(reg_cap[wid][i])
            ru = float(reg_used[wid][i])
            ou = float(ot_used[wid][i])
            su = float(sub_used[wid][i])
            stu = float(setup_used[wid][i])
            inhouse_load = ru + ou
            util = (inhouse_load / rc * 100.0) if rc > 0 else 0.0
            daily_rows.append(
                dict(
                    date=pd.Timestamp(wd),
                    week_start=pd.Timestamp(_monday(wd)),
                    wc_id=wid,
                    work_center=wc.name,
                    regular_capacity=round(rc, 2),
                    regular_used=round(ru, 2),
                    setup_hours=round(stu, 2),
                    overtime_hours=round(ou, 2),
                    subcontract_hours=round(su, 2),
                    total_demand_hours=round(inhouse_load + su, 2),
                    utilization_pct=round(util, 1),
                )
            )

        for w_i, wm in enumerate(weeks):
            sl = slice(w_i * 5, (w_i + 1) * 5)
            w_rc = float(reg_cap[wid][sl].sum())
            w_ru = float(reg_used[wid][sl].sum())
            w_ou = float(ot_used[wid][sl].sum())
            w_su = float(sub_used[wid][sl].sum())
            w_st = float(setup_used[wid][sl].sum())
            # Demand placed on the WC in this week (including overtime + subcontract)
            w_dem = w_ru + w_ou + w_su
            # Utilization relative to regular capacity reveals overload before/after OT!
            inhouse_util = ((w_ru + w_ou) / w_rc * 100.0) if w_rc > 0 else 0.0
            eff_cap = w_rc + float(ot_cap[wid][sl].sum())
            eff_util = ((w_ru + w_ou) / eff_cap * 100.0) if eff_cap > 0 else 0.0
            ot_cost = w_ou * float(wc.ot_hourly_rate)
            # Incremental subcontract cost = subcontract rate minus internal hourly rate saved
            sub_prem = w_su * max(0.0, float(wc.subcontract_rate_hr) - float(wc.hourly_rate) * 0.5)
            ot_cost_total += ot_cost
            sub_cost_total += sub_prem
            weekly_rows.append(
                dict(
                    week_start=pd.Timestamp(wm),
                    week_label=wm.strftime("%d %b"),
                    wc_id=wid,
                    work_center=wc.name,
                    department=wc.department,
                    regular_capacity=round(w_rc, 1),
                    effective_capacity=round(eff_cap, 1),
                    scheduled_inhouse_hours=round(w_ru + w_ou, 1),
                    setup_hours=round(w_st, 1),
                    overtime_hours=round(w_ou, 1),
                    subcontract_hours=round(w_su, 1),
                    total_demand_hours=round(w_dem, 1),
                    utilization_vs_reg_pct=round(inhouse_util, 1),
                    utilization_vs_eff_pct=round(eff_util, 1),
                    overloaded=inhouse_util > float(s.max_util_pct),
                    ot_cost=round(ot_cost, 2),
                    subcontract_premium=round(sub_prem, 2),
                )
            )

    wk_df = pd.DataFrame(weekly_rows)
    act_df = all_orders_df[all_orders_df["status"] != COMPLETED_STATUS] if not all_orders_df.empty else pd.DataFrame()
    n_act = len(act_df)
    n_late = int((act_df["variance_days"] > 0).sum()) if n_act else 0
    n_ontime = n_act - n_late
    otd_pct = (n_ontime / n_act * 100.0) if n_act else 100.0
    late_days_sum = int(act_df.loc[act_df["variance_days"] > 0, "variance_days"].sum()) if n_act else 0
    late_rev = float(act_df.loc[act_df["variance_days"] > 0, "sell_price"].sum()) if n_act else 0.0
    pen_sum = float(act_df["penalty_exposure"].sum()) if n_act else 0.0

    # Peak utilization in the active 4-week tactical window
    first4 = wk_df[wk_df["week_start"] < pd.Timestamp(w0 + timedelta(weeks=4))] if not wk_df.empty else wk_df
    peak_util = float(first4["utilization_vs_eff_pct"].max()) if not first4.empty else 0.0
    peak_row = first4.sort_values("utilization_vs_eff_pct", ascending=False).iloc[0] if not first4.empty else None
    overload_cells = int((wk_df["utilization_vs_eff_pct"] > float(s.max_util_pct)).sum()) if not wk_df.empty else 0

    kpis = dict(
        active_orders=n_act,
        orders_on_time=n_ontime,
        orders_late=n_late,
        otd_pct=round(otd_pct, 1),
        total_late_days=late_days_sum,
        revenue_at_risk=round(late_rev, 2),
        penalty_exposure=round(pen_sum, 2),
        peak_util_pct=round(peak_util, 1),
        peak_bottleneck=f"{peak_row.wc_id} {peak_row.work_center}" if peak_row is not None else "",
        overload_wc_weeks=overload_cells,
        total_setup_hours=round(float(wk_df["setup_hours"].sum()) if not wk_df.empty else 0.0, 1),
        total_overtime_hours=round(float(wk_df["overtime_hours"].sum()) if not wk_df.empty else 0.0, 1),
        total_subcontract_hours=round(float(wk_df["subcontract_hours"].sum()) if not wk_df.empty else 0.0, 1),
        overtime_cost=round(ot_cost_total, 2),
        subcontract_cost=round(sub_cost_total, 2),
    )

    return ScheduleResult(
        orders=all_orders_df,
        operations=pd.DataFrame(op_rows),
        weekly_wc_load=wk_df,
        daily_wc_load=pd.DataFrame(daily_rows),
        rebalance_moves=moves_df,
        kpis=kpis,
    )
