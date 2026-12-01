"""Printable Work-Centre & Shift Dispatch List generator ("what to run next, in order")."""

from __future__ import annotations

from datetime import timedelta

import pandas as pd

from shopfloor.bom_mrp import MRPResult
from shopfloor.models import Dataset, Settings
from shopfloor.scheduler import ScheduleResult


def build_dispatch_list(
    data: Dataset,
    mrp: MRPResult,
    sched: ScheduleResult,
    s: Settings,
    horizon_days: int = 10,
) -> pd.DataFrame:
    """Break scheduled operations into ordered per-work-centre, per-shift run instructions."""
    cols = [
        "wc_id", "work_center", "date", "shift", "run_seq", "order_id", "work_item",
        "customer", "operation", "colour_group", "setup_hours", "run_hours",
        "shift_allocated_hrs", "crew", "lock_state", "gate_status", "due_date",
    ]
    if sched.operations.empty or data.work_centers.empty:
        return pd.DataFrame(columns=cols)

    wc_idx = data.work_centers.set_index("wc_id")
    ord_idx = sched.orders.set_index("order_id") if not sched.orders.empty else pd.DataFrame()
    rd_idx = mrp.order_readiness.set_index("order_id") if not mrp.order_readiness.empty else pd.DataFrame()
    daily_cap_lookup = {
        (r.wc_id, pd.Timestamp(r.date).date()): float(r.regular_capacity + r.overtime_capacity)
        for r in sched.daily_wc_load.itertuples()
    }

    crew_of = {(r.product_family, int(r.seq)): int(r.crew_size) for r in data.routings.itertuples() if int(r.crew_size) > 0}

    end_cutoff = s.as_of_date + timedelta(days=max(1, int(horizon_days)))
    ops = sched.operations[sched.operations["start_date"].notna()].copy()
    if ops.empty:
        return pd.DataFrame(columns=cols)

    rows: list[dict] = []
    for wc_id in data.work_centers["wc_id"]:
        wc_row = wc_idx.loc[wc_id]
        n_shifts = max(1, int(wc_row["shifts_per_day"]))
        shift_names = ["Day"] if n_shifts == 1 else (["Day", "Afternoon"] if n_shifts == 2 else ["Day", "Afternoon", "Night"])
        wc_ops = ops[ops["wc_id"] == wc_id].copy()
        if wc_ops.empty:
            continue

        # Preserve exact scheduled execution order on this work centre
        wc_ops = wc_ops.sort_values(["start_date", "pinned", "frozen", "priority", "seq"], ascending=[True, False, False, True, True])

        # Track remaining hours in each (date, shift) bucket on this WC
        bucket_left: dict[tuple, float] = {}
        seq_counter: dict[tuple, int] = {}

        for op in wc_ops.itertuples():
            s_dt = pd.Timestamp(op.start_date).date()
            if s_dt > end_cutoff:
                continue
            rem_h = float(op.scheduled_hours)
            if rem_h <= 1e-4:
                continue
            machines = max(1, int(wc_row["machines"]))
            par_share = min(1.0, float(op.max_parallel) / float(machines))
            cur_dt = s_dt
            first_slice = True
            guard = 0
            rkey = op.work_item if bool(getattr(op, "is_sub_assembly", False)) else op.product_family
            crew = crew_of.get((rkey, int(op.seq)), int(wc_row["min_operators_shift"]))

            while rem_h > 1e-3 and cur_dt <= end_cutoff and guard < 60:
                guard += 1
                for sh_name in shift_names:
                    if rem_h <= 1e-3:
                        break
                    b_key = (cur_dt, sh_name)
                    if b_key not in bucket_left:
                        tot_day = daily_cap_lookup.get((wc_id, cur_dt), 0.0)
                        bucket_left[b_key] = round(tot_day / n_shifts, 3)
                        seq_counter[b_key] = 0
                    b_left = bucket_left[b_key]
                    tot_sh_cap = daily_cap_lookup.get((wc_id, cur_dt), 0.0) / n_shifts
                    job_sh_ceil = tot_sh_cap * par_share
                    avail = min(b_left, job_sh_ceil)
                    if avail <= 0.05:
                        continue
                    take = min(rem_h, avail)
                    bucket_left[b_key] -= take
                    rem_h -= take
                    seq_counter[b_key] += 1

                    lock_st = "Pinned" if bool(op.pinned) else ("Frozen" if bool(op.frozen) else "Standard")
                    gate_st = str(rd_idx.loc[op.order_id, "ctb_status"]) if (not rd_idx.empty and op.order_id in rd_idx.index) else "Ready"
                    due_ts = ord_idx.loc[op.order_id, "due_date"] if (not ord_idx.empty and op.order_id in ord_idx.index) else pd.NaT

                    rows.append(
                        dict(
                            wc_id=wc_id,
                            work_center=str(wc_row["name"]),
                            date=pd.Timestamp(cur_dt),
                            shift=sh_name,
                            run_seq=seq_counter[b_key],
                            order_id=op.order_id,
                            work_item=op.work_item,
                            customer=op.customer,
                            operation=op.operation,
                            colour_group=op.colour_group,
                            setup_hours=round(float(op.setup_hours) if first_slice else 0.0, 2),
                            run_hours=round(max(0.0, take - (float(op.setup_hours) if first_slice else 0.0)), 2),
                            shift_allocated_hrs=round(take, 2),
                            crew=crew,
                            lock_state=lock_st,
                            gate_status=gate_st,
                            due_date=due_ts,
                        )
                    )
                    first_slice = False
                cur_dt = cur_dt + timedelta(days=1)

    out = pd.DataFrame(rows, columns=cols)
    if not out.empty:
        shift_ord = {"Day": 0, "Afternoon": 1, "Night": 2}
        wc_ord = {w: i for i, w in enumerate(data.work_centers["wc_id"])}
        out = (
            out.assign(_w=out["wc_id"].map(wc_ord).fillna(99), _s=out["shift"].map(shift_ord).fillna(9))
            .sort_values(["_w", "date", "_s", "run_seq"])
            .drop(columns=["_w", "_s"])
            .reset_index(drop=True)
        )
    return out
