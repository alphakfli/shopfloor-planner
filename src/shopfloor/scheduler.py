"""Finite-capacity multi-step production scheduler with:
- Per-day factory calendar (days_per_week, exact holidays, PM half-days, Saturday OT shifts)
- Single-job parallel machine limits (max_parallel)
- Routed Make sub-assembly capacity loading (SUB-* work orders precede parent assembly steps)
- Accurate WIP remaining hours (current_op_pct_complete) and Completed actual_finish_date
- Data-driven campaign setup rules, levelling parameters, and explicit overtime triggers
- Subcontract weekly vendor limits, turnaround lead times, and cash cost accounting
- Frozen horizon preservation & manual job/WC pinning overrides
- Honest beyond-horizon overflow flagging (no dumping onto the last horizon day)
"""

from __future__ import annotations

import math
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
    overtime_cap_pct: float = 0.0
    overtime_trigger: str | None = None        # None -> use Settings.overtime_trigger
    subcontract_overflow: bool = False
    respect_planned_release: bool = True
    respect_frozen_zone: bool = True
    frozen_plan_ops: pd.DataFrame | None = None
    # Planning workbench actions (all optional; empty = the plan as before)
    hold_until: dict | None = None            # order_id -> date: the order starts no earlier than this
    extra_ot: dict | None = None              # (wc_id, date) -> authorised overtime hours, outside the OT policy
    force_subcontract: set | None = None      # {(order_id, seq)}: send that operation to the vendor


@dataclass
class ScheduleResult:
    orders: pd.DataFrame
    operations: pd.DataFrame
    weekly_wc_load: pd.DataFrame
    daily_wc_load: pd.DataFrame
    rebalance_moves: pd.DataFrame
    kpis: dict = field(default_factory=dict)


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def compute_staffing_and_rebalance(data: Dataset) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Evaluate shift staffing per work centre and identify cross-trained operator transfers."""
    wc_df = data.work_centers.copy()
    ops = data.operators[data.operators["active"]].copy()
    sk = data.skills.copy()
    sk_map = {(r.operator_id, r.wc_id): int(r.skill_level) for r in sk.itertuples()}
    wc_names = data.wc_names()
    items_idx = data.items.set_index("item_id") if not data.items.empty else pd.DataFrame()

    # Estimate total routing hours per WC (including Make sub-assemblies!)
    open_ords = data.orders[data.orders["status"] != COMPLETED_STATUS]
    rt_load: dict[str, float] = {w: 0.0 for w in wc_df["wc_id"]}
    bom_kids: dict[str, list[tuple[str, float]]] = {}
    for b in data.bom.itertuples():
        bom_kids.setdefault(b.parent_item, []).append((b.component_item, float(b.qty_per)))

    # routings grouped once per family (this loop runs for every open order on every schedule run)
    rt_by_fam = {f: list(g.itertuples()) for f, g in data.routings.groupby("product_family")}
    item_type = dict(zip(data.items["item_id"], data.items["item_type"], strict=False)) if not items_idx.empty else {}
    for o in open_ords.itertuples():
        for r in rt_by_fam.get(o.product_family, []):
            if int(r.seq) < int(o.from_seq):
                continue
            rem_f = (1.0 - float(o.current_op_pct_complete) / 100.0) if int(r.seq) == int(o.from_seq) else 1.0
            s_h = 0.0 if (int(r.seq) == int(o.from_seq) and float(o.current_op_pct_complete) > 0) else float(r.setup_hours)
            rt_load[r.wc_id] = rt_load.get(r.wc_id, 0.0) + s_h + float(r.run_hours_per_unit) * float(o.qty) * rem_f
        if o.status != "In progress":
            for comp_id, q_per in bom_kids.get(o.item_id, []):
                if item_type.get(comp_id) == "Make":
                    for r in rt_by_fam.get(comp_id, []):
                        rt_load[r.wc_id] = rt_load.get(r.wc_id, 0.0) + float(r.setup_hours) + float(r.run_hours_per_unit) * float(o.qty) * q_per

    cov_rows: list[dict] = []
    for wc in wc_df.itertuples():
        shifts = ["Day"] if wc.shifts_per_day == 1 else (["Day", "Afternoon"] if wc.shifts_per_day == 2 else ["Day", "Afternoon", "Night"])
        weekly_cap = (
            float(wc.machines)
            * float(wc.shifts_per_day)
            * float(wc.hours_per_shift)
            * float(wc.days_per_week)
            * (float(wc.efficiency_pct) / 100.0)
        )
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
                    hours_per_shift=float(wc.hours_per_shift),
                    days_per_week=int(wc.days_per_week),
                    efficiency_pct=float(wc.efficiency_pct),
                    min_required=int(wc.min_operators_shift),
                    home_assigned=len(home_ops),
                    qualified_pool=len(qual_all),
                    shortfall=max(0, int(wc.min_operators_shift) - len(home_ops)),
                    surplus=max(0, len(home_ops) - int(wc.min_operators_shift)),
                    weeks_of_backlog=round(load_ratio, 2),
                )
            )
    cov_df = pd.DataFrame(cov_rows)

    moves: list[dict] = []
    used_ops: set[str] = set()
    if not cov_df.empty:
        receivers = cov_df[(cov_df["shortfall"] > 0) | (cov_df["weeks_of_backlog"] >= 2.0)].sort_values(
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
                can_spare = (rem_home > donor_info.min_required) or (
                    rec.shortfall > 0
                    and donor_info.weeks_of_backlog < 0.9
                    and rem_home >= max(1, donor_info.min_required - 1)
                )
                if can_spare:
                    used_ops.add(cand.operator_id)
                    donor_used[(cand.home_wc_id, rec.shift)] = already_taken + 1
                    # Computed dynamically from target WC shift hours x days x efficiency (no hard-coded 35.2!)
                    hrs_gain = round(
                        float(rec.hours_per_shift) * float(rec.days_per_week) * (float(rec.efficiency_pct) / 100.0)
                        * (1.0 if rec.shortfall > 0 else float(data.settings.rebalance_assist_factor)),
                        1,
                    )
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
    return cov_df.drop(columns=["hours_per_shift", "days_per_week", "efficiency_pct"], errors="ignore"), moves_df


def _campaign_key(mode: str, family: str, colour: str) -> str:
    m = str(mode or "none").strip().lower()
    if m == "colour":
        return str(colour)
    if m == "family_colour":
        return f"{family}:{colour}"
    if m == "family":
        return str(family)
    return ""


def run_schedule(
    data: Dataset,
    mrp: MRPResult,
    s: Settings,
    cfg: ScheduleConfig | None = None,
) -> ScheduleResult:
    cfg = cfg or ScheduleConfig()
    ot_mode = cfg.overtime_trigger or s.overtime_trigger
    n_weeks = max(1, int(s.horizon_weeks))
    cal_days = [s.as_of_date + timedelta(days=i) for i in range(n_weeks * 7)]
    day_idx_map = {d: i for i, d in enumerate(cal_days)}
    weeks_set: list[date] = []
    for d in cal_days:
        wm = _monday(d)
        if not weeks_set or weeks_set[-1] != wm:
            weeks_set.append(wm)

    def date_to_idx(dt: date) -> int:
        if dt <= cal_days[0]:
            return 0
        return day_idx_map.get(dt, len(cal_days))

    cov_df, moves_df = compute_staffing_and_rebalance(data)
    wc_idx = data.work_centers.set_index("wc_id")

    # Staffing multiplier per WC (only constrain by headcount when active operators are populated in the dataset!)
    has_operators = not data.operators[data.operators["active"]].empty if not data.operators.empty else False
    staff_factor: dict[str, float] = {}
    rebal_assist_mult: dict[str, float] = {w: 0.0 for w in wc_idx.index}
    if has_operators and not cov_df.empty:
        for wc_id, grp in cov_df.groupby("wc_id"):
            req = float(grp["min_required"].sum())
            ass = float(grp["home_assigned"].sum())
            staff_factor[wc_id] = min(1.0, ass / req) if req > 0 else 1.0

    if cfg.rebalance_operators and not moves_df.empty and not cov_df.empty:
        adj_ass = cov_df.groupby("wc_id")["home_assigned"].sum().to_dict()
        req_tot = cov_df.groupby("wc_id")["min_required"].sum().to_dict()
        for mv in moves_df.itertuples():
            adj_ass[mv.from_wc] = max(1, adj_ass.get(mv.from_wc, 1) - 1)
            adj_ass[mv.to_wc] = adj_ass.get(mv.to_wc, 0) + 1
            if adj_ass[mv.to_wc] > req_tot.get(mv.to_wc, 0):
                rebal_assist_mult[mv.to_wc] = rebal_assist_mult.get(mv.to_wc, 0.0) + float(s.rebalance_assist_factor)
        for wc_id in wc_idx.index:
            req = float(req_tot.get(wc_id, 1))
            staff_factor[wc_id] = min(1.0, float(adj_ass.get(wc_id, req)) / max(req, 1.0))

    # Parse per-week and per-day calendar rules
    week_cal: dict[tuple[str, date], float] = {}
    day_cal: dict[tuple[str, date], tuple[str, float, float]] = {}  # (day_type, avail_pct, ot_hours)
    for c in data.capacity_calendar.itertuples():
        targets = list(wc_idx.index) if str(c.wc_id).upper() in ("ALL", "") else [str(c.wc_id)]
        if pd.notna(c.date):
            cd = pd.Timestamp(c.date).date()
            for t in targets:
                day_cal[(t, cd)] = (str(c.day_type or "Working"), float(c.available_pct), float(c.overtime_hours))
        elif pd.notna(c.week_start):
            wm = _monday(pd.Timestamp(c.week_start).date())
            for t in targets:
                week_cal[(t, wm)] = float(c.available_pct) / 100.0

    # Build daily regular capacity & daily overtime ceiling per WC across all calendar days
    reg_cap: dict[str, np.ndarray] = {}
    ot_cap_global: dict[str, np.ndarray] = {}
    ot_cap_forced: dict[str, np.ndarray] = {}   # when a manual override sets allow_overtime=True
    for wc in data.work_centers.itertuples():
        wid = wc.wc_id
        dpw = max(1, min(7, int(wc.days_per_week)))
        one_shift_cell = float(wc.hours_per_shift) * (float(wc.efficiency_pct) / 100.0)
        daily_base = (
            float(wc.machines)
            * float(wc.shifts_per_day)
            * one_shift_cell
            * staff_factor.get(wid, 1.0)
            + one_shift_cell * rebal_assist_mult.get(wid, 0.0)
        )
        rc = np.zeros(len(cal_days), dtype=float)
        oc_g = np.zeros(len(cal_days), dtype=float)
        oc_f = np.zeros(len(cal_days), dtype=float)
        wk_ot_full = float(wc.max_ot_hours_week)
        wk_ot_scaled = wk_ot_full * (float(cfg.overtime_cap_pct) / 100.0)

        for i, d in enumerate(cal_days):
            wm = _monday(d)
            wf = week_cal.get((wid, wm), 1.0)
            is_std_workday = d.weekday() < dpw
            if (wid, d) in day_cal:
                dtype, apct, extra_ot = day_cal[(wid, d)]
                dtype_l = dtype.lower()
                if dtype_l == "holiday" or (apct <= 0.0 and extra_ot <= 0.0):
                    rc[i] = 0.0
                    oc_g[i] = 0.0
                    oc_f[i] = 0.0
                elif dtype_l == "overtime_shift":
                    rc[i] = 0.0
                    oc_g[i] = round(extra_ot * (float(cfg.overtime_cap_pct) / 100.0), 3)
                    oc_f[i] = round(extra_ot, 3)
                else:
                    rc[i] = round((daily_base if is_std_workday else 0.0) * (apct / 100.0), 3)
                    oc_g[i] = round((wk_ot_scaled / dpw if is_std_workday else 0.0) * (apct / 100.0), 3)
                    oc_f[i] = round((wk_ot_full / dpw if is_std_workday else 0.0) * (apct / 100.0), 3)
            else:
                if is_std_workday:
                    rc[i] = round(daily_base * wf, 3)
                    oc_g[i] = round((wk_ot_scaled / dpw) * wf, 3)
                    oc_f[i] = round((wk_ot_full / dpw) * wf, 3)
        reg_cap[wid] = rc
        ot_cap_global[wid] = oc_g
        ot_cap_forced[wid] = oc_f

    reg_left = {k: v.copy() for k, v in reg_cap.items()}
    # Workbench: authorised overtime per work centre and day, usable by any job queued there that day
    extra_left: dict[tuple[str, int], float] = {}
    for (x_wc, x_day), x_hrs in (cfg.extra_ot or {}).items():
        x_i = day_idx_map.get(pd.Timestamp(x_day).date())
        if x_wc in reg_cap and x_i is not None and float(x_hrs) > 0:
            extra_left[(x_wc, x_i)] = extra_left.get((x_wc, x_i), 0.0) + float(x_hrs)
    ot_used = {k: np.zeros(len(cal_days), dtype=float) for k in reg_cap}
    reg_used = {k: np.zeros(len(cal_days), dtype=float) for k in reg_cap}
    setup_used = {k: np.zeros(len(cal_days), dtype=float) for k in reg_cap}
    sub_used = {k: np.zeros(len(cal_days), dtype=float) for k in reg_cap}

    # Weekly vendor subcontract capacity tracker & weekly OT ceiling tracker
    sub_week_left: dict[tuple[str, date], float] = {}
    ot_week_left: dict[tuple[str, date], float] = {}
    for wc in data.work_centers.itertuples():
        for wm in weeks_set:
            sub_week_left[(wc.wc_id, wm)] = float(wc.subcontract_max_hrs_week) if bool(wc.subcontract_capable) else 0.0
            ot_week_left[(wc.wc_id, wm)] = float(wc.max_ot_hours_week)

    last_campaign_on_wc_week: dict[tuple[str, date], str] = {}

    # Parse active manual overrides & frozen-zone locks
    ovr_order: dict[str, tuple[int, date | None, bool]] = {}     # order_id -> (rank, pinned_date, allow_ot)
    ovr_wc_date: dict[tuple[str, str], date] = {}               # (order_id, wc_id) -> pinned_date
    if data.overrides is not None and not data.overrides.empty:
        for ov in data.overrides[data.overrides["active"]].sort_values("priority_rank").itertuples():
            p_dt = pd.Timestamp(ov.pinned_date).date() if pd.notna(ov.pinned_date) else None
            if ov.wc_id:
                if p_dt is not None:
                    ovr_wc_date[(ov.order_id, ov.wc_id)] = p_dt
                if ov.order_id not in ovr_order:
                    ovr_order[ov.order_id] = (int(ov.priority_rank), None, bool(ov.allow_overtime))
            else:
                ovr_order[ov.order_id] = (int(ov.priority_rank), p_dt, bool(ov.allow_overtime))

    frozen_cutoff = s.as_of_date + timedelta(days=max(0, int(s.frozen_days)))
    frozen_order_rank: dict[str, int] = {}
    frozen_op_start: dict[tuple[str, str, int], date] = {}
    frozen_ops_ordered: list[tuple[str, str, int, date]] = []
    if cfg.respect_frozen_zone and cfg.frozen_plan_ops is not None and not cfg.frozen_plan_ops.empty and s.frozen_days > 0:
        f_df = cfg.frozen_plan_ops.copy()
        f_df["start_date"] = pd.to_datetime(f_df["start_date"], errors="coerce")
        in_fz = f_df[f_df["start_date"].notna() & (f_df["start_date"].dt.date <= frozen_cutoff)]
        # Frozen orders keep their sequence by first published start
        for r_i, fr in enumerate(in_fz.sort_values(["start_date", "seq"]).itertuples()):
            if fr.order_id not in frozen_order_rank:
                frozen_order_rank[fr.order_id] = r_i
        # Re-book frozen operations in the order the published plan booked them (load_seq; row order for older plans),
        # not by date: on a fully booked day the partial-day split then matches the published plan exactly.
        # Orders that are not in the published plan (a rush order) still load after them.
        if "load_seq" in in_fz.columns:
            in_fz = in_fz.sort_values("load_seq", kind="stable", na_position="last")
        for fr in in_fz.itertuples():
            sub_tag = str(getattr(fr, "work_item", fr.product_family))
            f_start = pd.Timestamp(fr.start_date).date()
            key = (str(fr.order_id), sub_tag, int(fr.seq))
            if key not in frozen_op_start:
                frozen_op_start[key] = f_start
                frozen_ops_ordered.append((str(fr.order_id), sub_tag, int(fr.seq), f_start))

    # Estimate work content per order (including sub-assembly routings!)
    mrp_idx = mrp.order_readiness.set_index("order_id") if not mrp.order_readiness.empty else pd.DataFrame()
    mrp_rows = mrp_idx[~mrp_idx.index.duplicated(keep="first")].to_dict("index") if not mrp_idx.empty else {}
    sub_wos_by_ord: dict[str, list] = {}
    if not mrp.sub_work_orders.empty:
        for sw in mrp.sub_work_orders.itertuples():
            sub_wos_by_ord.setdefault(sw.order_id, []).append(sw)

    wc_rows = wc_idx.to_dict("index")   # plain dict lookups: these helpers run for every operation of every order
    _avg_day: dict[str, float] = {}

    def _est_step_days(wc_id: str, qty: float, stp_setup: float, stp_run: float, max_par: int) -> float:
        wc_row = wc_rows[wc_id]
        if wc_id not in _avg_day:
            pos_days = reg_cap[wc_id][reg_cap[wc_id] > 0]
            _avg_day[wc_id] = float(pos_days.mean()) if len(pos_days) else 8.0
        avg_wc_day = _avg_day[wc_id]
        eff_p = min(max(1, int(max_par)), int(wc_row["machines"]), max(1, int(math.ceil(qty))))
        job_day_cap = max(1.0, avg_wc_day * (eff_p / float(wc_row["machines"])))
        return (stp_setup + stp_run * qty) / job_day_cap

    # routing steps per family, sorted by seq, looked up once (the loops below run per order and per schedule run)
    _rt_steps: dict[str, list] = {f: list(g.sort_values("seq").itertuples()) for f, g in data.routings.groupby("product_family")}

    def _steps(family: str, from_seq: int | None = None) -> list:
        steps = _rt_steps.get(family, [])
        return steps if from_seq is None else [r for r in steps if int(r.seq) >= int(from_seq)]

    work_est_days: dict[str, float] = {}
    for o in data.orders.itertuples():
        est_d = 0.0
        for sw in sub_wos_by_ord.get(o.order_id, []):
            if sw.has_routing:
                sw_d = sum(
                    _est_step_days(r.wc_id, float(sw.net_qty), float(r.setup_hours), float(r.run_hours_per_unit), int(r.max_parallel))
                    + float(r.transfer_batch_days) * (5.0 / 7.0)
                    for r in _steps(sw.sub_item_id)
                )
                est_d = max(est_d, sw_d)
        for r in _steps(o.product_family, int(o.from_seq)):
            rem_f = (1.0 - float(o.current_op_pct_complete) / 100.0) if int(r.seq) == int(o.from_seq) else 1.0
            s_h = 0.0 if (int(r.seq) == int(o.from_seq) and float(o.current_op_pct_complete) > 0) else float(r.setup_hours)
            est_d += _est_step_days(r.wc_id, float(o.qty), s_h, float(r.run_hours_per_unit) * rem_f, int(r.max_parallel))
            est_d += float(r.transfer_batch_days) * (5.0 / 7.0)
        work_est_days[o.order_id] = max(0.5, est_d)

    active_list: list[dict] = []
    completed_rows: list[dict] = []
    for o in data.orders.itertuples():
        due_dt = pd.Timestamp(o.due_date).date() if pd.notna(o.due_date) else (s.as_of_date + timedelta(days=30))
        rel_dt = pd.Timestamp(o.planned_release_date).date() if pd.notna(o.planned_release_date) else s.as_of_date

        if o.status == COMPLETED_STATUS:
            # Issue 6 fix: NEVER invent scheduled_finish = due_date; use actual_finish_date!
            act_fin = pd.Timestamp(o.actual_finish_date).date() if pd.notna(o.actual_finish_date) else None
            var_d = (act_fin - due_dt).days if act_fin is not None else 0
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
                    release_gate_date=pd.Timestamp(rel_dt),
                    planned_start=pd.Timestamp(rel_dt),
                    scheduled_start=pd.Timestamp(rel_dt),
                    scheduled_finish=pd.Timestamp(act_fin) if act_fin is not None else pd.NaT,
                    due_date=pd.Timestamp(due_dt),
                    variance_days=var_d,
                    slack_days=-var_d if act_fin is not None else 0,
                    total_hours=0.0,
                    setup_hours=0.0,
                    overtime_hours=0.0,
                    subcontract_hours=0.0,
                    unscheduled_hours=0.0,
                    schedule_status="Completed" if (act_fin is None or var_d <= 0) else "Completed (Late)",
                    bottleneck_wc="",
                    gating_factor="Completed",
                    sell_price=float(o.sell_price),
                    penalty_per_day=float(o.penalty_per_day),
                    penalty_exposure=0.0,
                    levelled_days=0,
                    pinned=False,
                    frozen=False,
                )
            )
            continue

        mrow = mrp_rows.get(o.order_id)
        gate_dt = pd.Timestamp(mrow["release_gate_date"]).date() if mrow is not None else s.as_of_date
        ctb_st = str(mrow["ctb_status"]) if mrow is not None else "Ready now"
        gating_fac = str(mrow["gating_factor"]) if mrow is not None else ""
        des_dt = pd.Timestamp(o.design_ready_date).date() if pd.notna(o.design_ready_date) else s.as_of_date
        des_gate = max(s.as_of_date, des_dt) if not bool(o.design_approved) else s.as_of_date

        # Top-level earliest start: design sign-off + planned release (individual steps & sub-WOs check their own material gates!)
        earliest = max(s.as_of_date, des_gate)
        if cfg.respect_planned_release and o.status == "Open":
            earliest = max(earliest, rel_dt)

        is_pinned = o.order_id in ovr_order
        pin_rank, pin_dt, force_ot = ovr_order.get(o.order_id, (9999, None, False))
        if pin_dt is not None:
            earliest = max(s.as_of_date, des_gate, pin_dt)
        if cfg.hold_until and o.order_id in cfg.hold_until:
            earliest = max(earliest, pd.Timestamp(cfg.hold_until[o.order_id]).date())

        is_frozen = o.order_id in frozen_order_rank
        f_rank = frozen_order_rank.get(o.order_id, 9999)

        # Effective critical-path start considering material gate
        crit_start = max(earliest, gate_dt)
        avail_workdays = max(0.5, float((due_dt - crit_start).days) * (5.0 / 7.0))
        est_d = work_est_days.get(o.order_id, 2.0)
        cr = avail_workdays / est_d
        raw_slack = avail_workdays - est_d

        # Data-driven Load Levelling (skip pinned/frozen/in-progress orders!)
        levelled_shift_days = 0
        if (
            cfg.level_load
            and not is_pinned
            and not is_frozen
            and o.status != "In progress"
            and int(o.priority) >= int(s.levelling_min_priority)
            and raw_slack >= float(s.levelling_min_slack_days)
        ):
            defer_wd = min(
                int(s.levelling_max_defer_days),
                int((raw_slack - float(s.levelling_safety_buffer_days)) * float(s.levelling_defer_fraction)),
            )
            if defer_wd >= 1:
                levelled_shift_days = int(round(defer_wd * 7.0 / 5.0))
                earliest = earliest + timedelta(days=levelled_shift_days)

        active_list.append(
            dict(
                row=o,
                due_dt=due_dt,
                rel_dt=rel_dt,
                gate_dt=gate_dt,
                des_gate=des_gate,
                earliest=earliest,
                ctb_st=ctb_st,
                gating_fac=gating_fac,
                cr=cr,
                raw_slack=raw_slack,
                levelled_days=levelled_shift_days,
                is_pinned=is_pinned,
                pin_rank=pin_rank,
                force_ot=force_ot,
                is_frozen=is_frozen,
                f_rank=f_rank,
            )
        )

    # Sequence active orders: Pinned overrides -> Frozen horizon -> In progress -> Dispatch Rule
    rule = cfg.dispatch_rule
    if cfg.batch_setups or rule == "Setup / Colour Campaign":
        active_list.sort(
            key=lambda x: (
                0 if x["is_pinned"] else 1,
                x["pin_rank"],
                0 if x["is_frozen"] else 1,
                x["f_rank"],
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
                0 if x["is_pinned"] else 1,
                x["pin_rank"],
                0 if x["is_frozen"] else 1,
                x["f_rank"],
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
                0 if x["is_pinned"] else 1,
                x["pin_rank"],
                0 if x["is_frozen"] else 1,
                x["f_rank"],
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
                0 if x["is_pinned"] else 1,
                x["pin_rank"],
                0 if x["is_frozen"] else 1,
                x["f_rank"],
                0 if x["row"].status == "In progress" else 1,
                0 if (not cfg.level_load and x["row"].status == "Released") else 1,
                1 if (cfg.level_load and x["levelled_days"] > 0) else 0,
                int(x["row"].priority),
                x["due_dt"],
                x["earliest"],
            )
        )

    op_rows: list[dict] = []
    ord_out: list[dict] = []
    load_counter = [0]

    def _schedule_single_step(
        order_row,
        work_item: str,
        is_sub_assy: bool,
        stp,
        qty: float,
        earliest_dt: date,
        due_dt: date,
        rem_downstream_days: float,
        force_ot: bool,
        wip_pct_done: float = 0.0,
        is_pinned: bool = False,
        is_frozen: bool = False,
    ) -> tuple[date | None, date | None, dict]:
        """Finite-load one operation respecting max_parallel, per-day calendar, explicit OT trigger,
        subcontract limits/lead-time, and honest beyond-horizon overflow."""
        wc_id = str(stp.wc_id)
        wc_row = wc_rows[wc_id]
        machines = max(1, int(wc_row["machines"]))
        eff_par = min(max(1, int(stp.max_parallel)), machines, max(1, int(math.ceil(qty))))
        par_share = eff_par / float(machines)

        # Check WC-specific manual pin or frozen start date
        if (order_row.order_id, wc_id) in ovr_wc_date:
            earliest_dt = max(earliest_dt, ovr_wc_date[(order_row.order_id, wc_id)])
        if is_frozen and (order_row.order_id, work_item, int(stp.seq)) in frozen_op_start:
            earliest_dt = max(earliest_dt, frozen_op_start[(order_row.order_id, work_item, int(stp.seq))])

        d_idx = date_to_idx(earliest_dt)

        # Campaign setup calculation (data-driven from wc.campaign_mode & wc.campaign_setup_factor)
        camp_mode = str(wc_row["campaign_mode"])
        camp_key = _campaign_key(camp_mode, order_row.product_family, order_row.colour_group)
        wm_probe = _monday(cal_days[min(d_idx, len(cal_days) - 1)])
        same_campaign = bool(camp_key) and (last_campaign_on_wc_week.get((wc_id, wm_probe)) == camp_key)
        setup_mult = float(wc_row["campaign_setup_factor"]) if same_campaign else 1.0

        if wip_pct_done > 0.0:
            eff_setup = 0.0
            run_hrs = round(float(stp.run_hours_per_unit) * qty * (1.0 - wip_pct_done / 100.0), 3)
        else:
            eff_setup = round(float(stp.setup_hours) * setup_mult, 3)
            run_hrs = round(float(stp.run_hours_per_unit) * qty, 3)

        req_hrs = round(eff_setup + run_hrs, 3)
        rem = req_hrs
        setup_rem = eff_setup

        step_start_idx: int | None = None
        step_end_idx: int | None = None
        step_ot = 0.0
        step_sub = 0.0
        waited_days = 0
        used_subcontract = False

        pos_days = reg_cap[wc_id][reg_cap[wc_id] > 0]
        avg_job_day = max(1.0, (float(pos_days.mean()) if len(pos_days) else 8.0) * par_share)
        forced_sub = (
            bool(cfg.force_subcontract)
            and (order_row.order_id, int(stp.seq)) in cfg.force_subcontract
            and not is_sub_assy
            and bool(wc_row["subcontract_capable"])
        )

        while rem > 1e-6 and d_idx < len(cal_days):
            cur_date = cal_days[d_idx]
            wm = _monday(cur_date)

            # Workbench: this operation goes to the vendor (weekly vendor limit still applies)
            if forced_sub:
                take_sub = min(rem, sub_week_left[(wc_id, wm)])
                if take_sub > 1e-4:
                    if step_start_idx is None:
                        step_start_idx = d_idx
                    sub_used[wc_id][d_idx] += take_sub
                    sub_week_left[(wc_id, wm)] -= take_sub
                    rem -= take_sub
                    step_sub += take_sub
                    used_subcontract = True
                    step_end_idx = d_idx
                if rem > 1e-6:
                    d_idx += 1
                continue

            # Regular hours available to THIS single job today (capped by par_share of day's total regular cap!)
            job_reg_ceil = reg_cap[wc_id][d_idx] * par_share
            avail_reg = min(reg_left[wc_id][d_idx], job_reg_ceil)
            if avail_reg > 1e-4:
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
            elif reg_cap[wc_id][d_idx] > 0 and step_start_idx is None:
                waited_days += 1

            # Explicit Overtime Trigger check (Issue 8 fix!)
            if rem > 1e-6 and (cfg.overtime_cap_pct > 0 or force_ot):
                est_rem_cal_days = int(math.ceil((rem / avg_job_day + rem_downstream_days) * 7.0 / 5.0))
                proj_finish = cur_date + timedelta(days=est_rem_cal_days)
                if force_ot or ot_mode == "any_queue":
                    trigger_ot = True
                elif ot_mode == "priority_1_2":
                    trigger_ot = int(order_row.priority) <= 2
                else:  # "late_or_risk"
                    trigger_ot = proj_finish > (due_dt - timedelta(days=int(s.overtime_risk_buffer_days)))

                if trigger_ot:
                    ot_day_src = ot_cap_forced[wc_id][d_idx] if force_ot else ot_cap_global[wc_id][d_idx]
                    job_ot_ceil = ot_day_src * par_share
                    ot_rem_today = max(0.0, ot_day_src - ot_used[wc_id][d_idx])
                    avail_ot = min(ot_rem_today, job_ot_ceil, ot_week_left[(wc_id, wm)])
                    if avail_ot > 1e-4:
                        if step_start_idx is None:
                            step_start_idx = d_idx
                        take_ot = min(rem, avail_ot)
                        ot_used[wc_id][d_idx] += take_ot
                        ot_week_left[(wc_id, wm)] -= take_ot
                        s_take = min(setup_rem, take_ot)
                        setup_used[wc_id][d_idx] += s_take
                        setup_rem -= s_take
                        rem -= take_ot
                        step_ot += take_ot
                        step_end_idx = d_idx

            # Workbench: overtime the supervisor authorised on this work centre today (outside the OT policy)
            if rem > 1e-6 and extra_left.get((wc_id, d_idx), 0.0) > 1e-4:
                take_ot = min(rem, extra_left[(wc_id, d_idx)])
                if step_start_idx is None:
                    step_start_idx = d_idx
                extra_left[(wc_id, d_idx)] -= take_ot
                ot_used[wc_id][d_idx] += take_ot
                s_take = min(setup_rem, take_ot)
                setup_used[wc_id][d_idx] += s_take
                setup_rem -= s_take
                rem -= take_ot
                step_ot += take_ot
                step_end_idx = d_idx

            # Realistic Subcontract Overflow (Issue 7 fix: weekly vendor limit + turnaround lead time!)
            if (
                rem > 1e-6
                and cfg.subcontract_overflow
                and bool(wc_row["subcontract_capable"])
                and sub_week_left[(wc_id, wm)] > 1e-4
            ):
                est_rem_cal_days = int(math.ceil((rem / avg_job_day + rem_downstream_days) * 7.0 / 5.0))
                if (cur_date + timedelta(days=est_rem_cal_days)) > due_dt:
                    take_sub = min(rem, sub_week_left[(wc_id, wm)])
                    if take_sub > 1e-4:
                        if step_start_idx is None:
                            step_start_idx = d_idx
                        sub_used[wc_id][d_idx] += take_sub
                        sub_week_left[(wc_id, wm)] -= take_sub
                        rem -= take_sub
                        step_sub += take_sub
                        used_subcontract = True
                        step_end_idx = d_idx

            if rem > 1e-6:
                d_idx += 1

        # Issue 1 fix: NEVER dump leftover hours onto the last day!
        unscheduled = round(max(0.0, rem), 3)
        beyond = unscheduled > 1e-4

        s_dt = cal_days[step_start_idx] if step_start_idx is not None else None
        f_dt = cal_days[step_end_idx] if (step_end_idx is not None and not beyond) else None
        last_active_dt = cal_days[step_end_idx] if step_end_idx is not None else None

        if step_end_idx is not None and camp_key:
            last_campaign_on_wc_week[(wc_id, _monday(cal_days[step_end_idx]))] = camp_key

        lag_days = int(stp.transfer_batch_days)
        if used_subcontract:
            lag_days = max(lag_days, int(wc_row["subcontract_lead_days"]))
        next_avail_dt = (f_dt + timedelta(days=lag_days)) if f_dt is not None else None

        rec = dict(
            order_id=order_row.order_id,
            customer=order_row.customer,
            product_family=order_row.product_family,
            work_item=work_item,
            is_sub_assembly=is_sub_assy,
            colour_group=order_row.colour_group,
            priority=int(order_row.priority),
            seq=int(stp.seq),
            wc_id=wc_id,
            work_center=str(wc_row["name"]),
            operation=f"[{work_item}] {stp.operation}" if is_sub_assy else str(stp.operation),
            max_parallel=eff_par,
            start_date=pd.Timestamp(s_dt) if s_dt is not None else pd.NaT,
            finish_date=pd.Timestamp(last_active_dt + timedelta(days=1)) if last_active_dt is not None else pd.NaT,
            completed_date=pd.Timestamp(f_dt) if f_dt is not None else pd.NaT,
            queue_wait_days=waited_days,
            setup_hours=round(eff_setup, 2),
            run_hours=round(run_hrs, 2),
            total_hours=round(req_hrs, 2),
            scheduled_hours=round(req_hrs - unscheduled, 2),
            unscheduled_hours=round(unscheduled, 2),
            overtime_hours=round(step_ot, 2),
            subcontract_hours=round(step_sub, 2),
            campaign_saved=same_campaign,
            beyond_horizon=beyond,
            pinned=is_pinned or ((order_row.order_id, wc_id) in ovr_wc_date),
            frozen=is_frozen and (s_dt is not None and s_dt <= frozen_cutoff),
            frozen_published_start=pd.NaT,
            frozen_moved=False,
            frozen_move_reason="",
        )
        load_counter[0] += 1
        rec["load_seq"] = load_counter[0]     # order in which this run booked capacity (replayed by the frozen zone)
        return s_dt, next_avail_dt, rec

    # Pre-book frozen operations FIRST on their published WC & start date so newly added rush orders
    # cannot steal their reserved capacity or shift their start dates.
    prebooked_ops: dict[tuple[str, str, int], tuple[date | None, date | None, dict]] = {}
    if frozen_ops_ordered:
        active_by_id = {it["row"].order_id: it for it in active_list}
        sub_wo_lookup = {(sw.order_id, sw.sub_item_id): sw for sws in sub_wos_by_ord.values() for sw in sws}
        rt_lookup = {(str(r.product_family), int(r.seq)): r for r in data.routings.itertuples()}
        for f_ord_id, f_work_item, f_seq, f_start_dt in frozen_ops_ordered:
            pkey = (f_ord_id, f_work_item, f_seq)
            if pkey in prebooked_ops or f_ord_id not in active_by_id:
                continue
            f_item = active_by_id[f_ord_id]
            fo = f_item["row"]
            is_sub = f_work_item != fo.product_family
            if is_sub:
                sw = sub_wo_lookup.get((f_ord_id, f_work_item))
                if sw is None or not sw.has_routing or fo.status == "In progress":
                    continue
                qty_step = float(sw.net_qty)
                wip_pct = 0.0
            else:
                if f_seq < int(fo.from_seq):
                    continue
                qty_step = float(fo.qty)
                wip_pct = float(fo.current_op_pct_complete) if (fo.status == "In progress" and f_seq == int(fo.from_seq)) else 0.0
            stp = rt_lookup.get((f_work_item, f_seq))
            if stp is None:
                continue
            s_dt, nxt_dt, rec = _schedule_single_step(
                fo, f_work_item, is_sub, stp, qty_step, f_start_dt, f_item["due_dt"],
                0.0, f_item["force_ot"], wip_pct, f_item["is_pinned"], True,
            )
            rec["frozen"] = True
            rec["frozen_published_start"] = pd.Timestamp(f_start_dt)
            if s_dt is None or s_dt != f_start_dt:
                rec["frozen_moved"] = True
                rec["frozen_move_reason"] = f"no capacity on {rec['wc_id']}"
            prebooked_ops[pkey] = (s_dt, nxt_dt, rec)

    # Schedule each order: first its routed Make sub-assemblies, then its parent assembly steps!
    for item in active_list:
        o = item["row"]
        due_dt: date = item["due_dt"]
        ord_start_dt: date | None = None
        ord_finish_dt: date | None = None
        ord_beyond = False
        tot_hrs = 0.0
        tot_setup = 0.0
        tot_ot = 0.0
        tot_sub = 0.0
        tot_unsch = 0.0
        wait_by_wc: dict[str, int] = {}

        # 1) Schedule child Make sub-assembly work orders (if order is not already In progress past them)
        sub_ready_for_seq: dict[int, date] = {}
        if o.status != "In progress":
            for sw in sub_wos_by_ord.get(o.order_id, []):
                sw_mat_dt = pd.Timestamp(sw.material_ready_date).date()
                sw_cur_dt = max(item["earliest"], sw_mat_dt)
                if not sw.has_routing:
                    # Unrouted Make item: fixed lead_time_days offset
                    fin_fixed = sw_cur_dt + timedelta(days=int(sw.fixed_lt_days))
                    sub_ready_for_seq[int(sw.consume_at_seq)] = max(
                        sub_ready_for_seq.get(int(sw.consume_at_seq), s.as_of_date), fin_fixed
                    )
                    continue

                sw_steps = _steps(sw.sub_item_id)
                for s_i, stp in enumerate(sw_steps):
                    pkey = (o.order_id, sw.sub_item_id, int(stp.seq))
                    if pkey in prebooked_ops:
                        s_dt, nxt_dt, rec = prebooked_ops[pkey]
                    else:
                        rem_ds = sum(
                            _est_step_days(r.wc_id, float(sw.net_qty), float(r.setup_hours), float(r.run_hours_per_unit), int(r.max_parallel))
                            for r in sw_steps[s_i + 1 :]
                        ) + 2.0
                        s_dt, nxt_dt, rec = _schedule_single_step(
                            o, sw.sub_item_id, True, stp, float(sw.net_qty), sw_cur_dt, due_dt,
                            rem_ds, item["force_ot"], 0.0, item["is_pinned"], item["is_frozen"],
                        )
                    op_rows.append(rec)
                    tot_hrs += rec["total_hours"]
                    tot_setup += rec["setup_hours"]
                    tot_ot += rec["overtime_hours"]
                    tot_sub += rec["subcontract_hours"]
                    tot_unsch += rec["unscheduled_hours"]
                    wait_by_wc[rec["wc_id"]] = wait_by_wc.get(rec["wc_id"], 0) + rec["queue_wait_days"]
                    if s_dt is not None and (ord_start_dt is None or s_dt < ord_start_dt):
                        ord_start_dt = s_dt
                    if rec["beyond_horizon"] or nxt_dt is None:
                        ord_beyond = True
                        break
                    sw_cur_dt = nxt_dt

                if not ord_beyond and sw_steps:
                    last_f = pd.Timestamp(rec["completed_date"]).date()
                    handoff_dt = max(sw_cur_dt, last_f + timedelta(days=1))
                    sub_ready_for_seq[int(sw.consume_at_seq)] = max(
                        sub_ready_for_seq.get(int(sw.consume_at_seq), s.as_of_date), handoff_dt
                    )

        # 2) Schedule top-level parent routing steps
        top_steps = _steps(o.product_family, int(o.from_seq))
        cur_dt = item["earliest"]
        for t_i, stp in enumerate(top_steps):
            if ord_beyond:
                # Downstream steps cannot be scheduled because upstream overflowed horizon
                rem_f = (1.0 - float(o.current_op_pct_complete) / 100.0) if int(stp.seq) == int(o.from_seq) else 1.0
                s_h = 0.0 if (int(stp.seq) == int(o.from_seq) and float(o.current_op_pct_complete) > 0) else float(stp.setup_hours)
                u_h = round(s_h + float(stp.run_hours_per_unit) * float(o.qty) * rem_f, 2)
                tot_hrs += u_h
                tot_unsch += u_h
                op_rows.append(
                    dict(
                        order_id=o.order_id,
                        customer=o.customer,
                        product_family=o.product_family,
                        work_item=o.product_family,
                        is_sub_assembly=False,
                        colour_group=o.colour_group,
                        priority=int(o.priority),
                        seq=int(stp.seq),
                        wc_id=str(stp.wc_id),
                        work_center=str(wc_rows[str(stp.wc_id)]["name"]),
                        operation=str(stp.operation),
                        max_parallel=int(stp.max_parallel),
                        start_date=pd.NaT,
                        finish_date=pd.NaT,
                        completed_date=pd.NaT,
                        queue_wait_days=0,
                        setup_hours=round(s_h, 2),
                        run_hours=round(u_h - s_h, 2),
                        total_hours=u_h,
                        scheduled_hours=0.0,
                        unscheduled_hours=u_h,
                        overtime_hours=0.0,
                        subcontract_hours=0.0,
                        campaign_saved=False,
                        beyond_horizon=True,
                        pinned=item["is_pinned"],
                        frozen=False,
                        frozen_published_start=pd.NaT,
                        frozen_moved=False,
                        frozen_move_reason="",
                    )
                )
                continue

            # Respect both sub-assembly completion AND direct Buy component arrival for <= this seq
            for seq_k, s_rdy in sub_ready_for_seq.items():
                if seq_k <= int(stp.seq) and s_rdy > cur_dt:
                    cur_dt = s_rdy
            if o.status != "In progress":
                for (g_ord, g_seq), g_dt in mrp.step_material_gates.items():
                    if g_ord == o.order_id and g_seq <= int(stp.seq) and g_dt > cur_dt:
                        cur_dt = g_dt

            pkey = (o.order_id, o.product_family, int(stp.seq))
            if pkey in prebooked_ops:
                s_dt, nxt_dt, rec = prebooked_ops[pkey]
            else:
                wip_pct = float(o.current_op_pct_complete) if (o.status == "In progress" and int(stp.seq) == int(o.from_seq)) else 0.0
                rem_ds = sum(
                    _est_step_days(r.wc_id, float(o.qty), float(r.setup_hours), float(r.run_hours_per_unit), int(r.max_parallel))
                    for r in top_steps[t_i + 1 :]
                )
                s_dt, nxt_dt, rec = _schedule_single_step(
                    o, o.product_family, False, stp, float(o.qty), cur_dt, due_dt,
                    rem_ds, item["force_ot"], wip_pct, item["is_pinned"], item["is_frozen"],
                )
            op_rows.append(rec)
            tot_hrs += rec["total_hours"]
            tot_setup += rec["setup_hours"]
            tot_ot += rec["overtime_hours"]
            tot_sub += rec["subcontract_hours"]
            tot_unsch += rec["unscheduled_hours"]
            wait_by_wc[rec["wc_id"]] = wait_by_wc.get(rec["wc_id"], 0) + rec["queue_wait_days"]
            if s_dt is not None and (ord_start_dt is None or s_dt < ord_start_dt):
                ord_start_dt = s_dt
            if rec["beyond_horizon"] or nxt_dt is None:
                ord_beyond = True
            else:
                ord_finish_dt = pd.Timestamp(rec["completed_date"]).date()
                cur_dt = nxt_dt

        bneck_wc = max(wait_by_wc.items(), key=lambda kv: kv[1])[0] if wait_by_wc and max(wait_by_wc.values()) > 0 else ""
        bneck_lbl = f"{bneck_wc} ({wc_idx.loc[bneck_wc, 'name']})" if bneck_wc else "None"

        if ord_beyond or ord_finish_dt is None:
            sch_st = "Beyond horizon"
            fin_ts = pd.NaT
            # Lower-bound lateness beyond horizon for financial risk accounting (never displayed as a fake finish date!)
            min_overflow_days = max(1, (cal_days[-1] - due_dt).days + max(1, int(math.ceil(tot_unsch / 8.0))))
            var_days = min_overflow_days
            slack_cal = -min_overflow_days
            pen_exp = min_overflow_days * float(o.penalty_per_day)
        else:
            fin_ts = pd.Timestamp(ord_finish_dt)
            var_days = (ord_finish_dt - due_dt).days
            slack_cal = (due_dt - ord_finish_dt).days
            sch_st = "Late" if var_days > 0 else ("At risk (<=2d buffer)" if slack_cal <= 2 else "On time")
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
                scheduled_start=pd.Timestamp(ord_start_dt) if ord_start_dt is not None else pd.NaT,
                scheduled_finish=fin_ts,
                due_date=pd.Timestamp(due_dt),
                variance_days=int(var_days),
                slack_days=int(slack_cal),
                total_hours=round(tot_hrs, 1),
                setup_hours=round(tot_setup, 1),
                overtime_hours=round(tot_ot, 1),
                subcontract_hours=round(tot_sub, 1),
                unscheduled_hours=round(tot_unsch, 1),
                schedule_status=sch_st,
                bottleneck_wc=bneck_lbl,
                gating_factor=item["gating_fac"],
                sell_price=float(o.sell_price),
                penalty_per_day=float(o.penalty_per_day),
                penalty_exposure=round(pen_exp, 2),
                levelled_days=int(item["levelled_days"]),
                pinned=bool(item["is_pinned"]),
                frozen=bool(item["is_frozen"]),
            )
        )

    all_orders_df = pd.DataFrame(ord_out + completed_rows)
    if not all_orders_df.empty:
        all_orders_df = data.orders[["order_id"]].merge(all_orders_df, on="order_id", how="left")

    # Daily & Weekly Work Centre Load Tables (honest cash cost for subcontracting!)
    daily_rows: list[dict] = []
    weekly_rows: list[dict] = []
    ot_cost_total = 0.0
    sub_cost_total = 0.0

    for wc in data.work_centers.itertuples():
        wid = wc.wc_id
        for i, wd in enumerate(cal_days):
            rc = float(reg_cap[wid][i])
            ru = float(reg_used[wid][i])
            ou = float(ot_used[wid][i])
            su = float(sub_used[wid][i])
            stu = float(setup_used[wid][i])
            oc = float(ot_cap_global[wid][i])
            inhouse_load = ru + ou
            eff_c = rc + oc
            util = (inhouse_load / eff_c * 100.0) if eff_c > 0 else (100.0 if inhouse_load > 0 else 0.0)
            daily_rows.append(
                dict(
                    date=pd.Timestamp(wd),
                    week_start=pd.Timestamp(_monday(wd)),
                    wc_id=wid,
                    work_center=wc.name,
                    regular_capacity=round(rc, 2),
                    overtime_capacity=round(oc, 2),
                    regular_used=round(ru, 2),
                    setup_hours=round(stu, 2),
                    overtime_hours=round(ou, 2),
                    subcontract_hours=round(su, 2),
                    total_demand_hours=round(inhouse_load + su, 2),
                    utilization_pct=round(util, 1),
                )
            )

        d_df_wc = [r for r in daily_rows if r["wc_id"] == wid]
        by_wk: dict[pd.Timestamp, list[dict]] = {}
        for r in d_df_wc:
            by_wk.setdefault(r["week_start"], []).append(r)

        for wm_ts, grp_r in by_wk.items():
            w_rc = sum(x["regular_capacity"] for x in grp_r)
            w_oc = sum(x["overtime_capacity"] for x in grp_r)
            w_ru = sum(x["regular_used"] for x in grp_r)
            w_ou = sum(x["overtime_hours"] for x in grp_r)
            w_su = sum(x["subcontract_hours"] for x in grp_r)
            w_st = sum(x["setup_hours"] for x in grp_r)
            w_dem = w_ru + w_ou + w_su
            inhouse_util = ((w_ru + w_ou) / w_rc * 100.0) if w_rc > 0 else 0.0
            eff_cap = w_rc + w_oc
            eff_util = ((w_ru + w_ou) / eff_cap * 100.0) if eff_cap > 0 else 0.0
            ot_cost = w_ou * float(wc.ot_hourly_rate)
            # Issue 7 fix: Straight-time shop payroll is fixed in the short term; external vendor invoice is full cash cost
            sub_cost = w_su * float(wc.subcontract_rate_hr)
            ot_cost_total += ot_cost
            sub_cost_total += sub_cost
            weekly_rows.append(
                dict(
                    week_start=wm_ts,
                    week_label=wm_ts.strftime("%d %b"),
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
                    overloaded=eff_util > float(s.max_util_pct),
                    ot_cost=round(ot_cost, 2),
                    subcontract_premium=round(sub_cost, 2),
                )
            )

    wk_df = pd.DataFrame(weekly_rows)
    act_df = all_orders_df[all_orders_df["status"] != COMPLETED_STATUS] if not all_orders_df.empty else pd.DataFrame()
    n_act = len(act_df)
    n_beyond = int((act_df["schedule_status"] == "Beyond horizon").sum()) if n_act else 0
    n_late = int(act_df["schedule_status"].isin(["Late", "Beyond horizon"]).sum()) if n_act else 0
    n_ontime = n_act - n_late
    otd_pct = (n_ontime / n_act * 100.0) if n_act else 100.0
    late_days_sum = int(act_df.loc[act_df["variance_days"] > 0, "variance_days"].sum()) if n_act else 0
    late_rev = float(act_df.loc[act_df["schedule_status"].isin(["Late", "Beyond horizon"]), "sell_price"].sum()) if n_act else 0.0
    pen_sum = float(act_df["penalty_exposure"].sum()) if n_act else 0.0
    unsch_sum = float(act_df["unscheduled_hours"].sum()) if n_act else 0.0

    first4 = wk_df[wk_df["week_start"] < pd.Timestamp(_monday(s.as_of_date) + timedelta(weeks=4))] if not wk_df.empty else wk_df
    peak_util = float(first4["utilization_vs_eff_pct"].max()) if not first4.empty else 0.0
    peak_row = first4.sort_values("utilization_vs_eff_pct", ascending=False).iloc[0] if not first4.empty else None
    overload_cells = int((wk_df["utilization_vs_eff_pct"] > float(s.max_util_pct)).sum()) if not wk_df.empty else 0

    kpis = dict(
        active_orders=n_act,
        orders_on_time=n_ontime,
        orders_late=n_late,
        orders_beyond_horizon=n_beyond,
        otd_pct=round(otd_pct, 1),
        total_late_days=late_days_sum,
        revenue_at_risk=round(late_rev, 2),
        penalty_exposure=round(pen_sum, 2),
        unscheduled_hours=round(unsch_sum, 1),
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
