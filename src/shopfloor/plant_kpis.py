"""Plant KPIs for a converting plant (packaging): OTIF, lead time, setup time, uptime, waste, labour productivity, overtime.

They read the job log (setup and run minutes, good and waste pieces per run), the shift log (scheduled hours,
downtime, overtime) and the shipped order lines. A dataset without a job log (the sign shop) has none of them.

* OTIF                orders shipped on time (every line on or before its promise date) and in full (every line's shipped
                      quantity at least its ordered quantity) ÷ orders shipped
* Average lead time   ship date − order date, working days, per order (last line shipped)
* Average setup time  setup minutes ÷ setups, per work centre
* Uptime              (scheduled minutes − downtime minutes) ÷ scheduled minutes
* Waste %             waste pieces ÷ (good + waste pieces)
* Labour productivity good pieces ÷ direct labour hours (run and setup hours × the work centre's crew)
* Overtime %          overtime hours ÷ regular hours
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from shopfloor.models import Dataset

PLANT_TARGETS = {"otif": 95.0, "lead_time": 7.0, "uptime": 88.0, "waste": 4.0, "overtime": 5.0}
SETUP_TARGETS = {"FFG-1": 25.0, "FFG-2": 25.0, "RDC-1": 35.0}


@dataclass
class PlantKPIs:
    otif: float | None
    on_time: float | None
    in_full: float | None
    orders_shipped: int
    lead_time_days: float | None
    setup_by_wc: pd.DataFrame
    uptime: float | None
    uptime_by_wc: pd.DataFrame
    waste_pct: float | None
    productivity: float | None
    overtime_pct: float | None
    weekly: pd.DataFrame
    downtime_weekly: pd.DataFrame


def has_plant_data(data: Dataset) -> bool:
    return not data.job_log.empty


def _week(s: pd.Series) -> pd.Series:
    s = pd.to_datetime(s)
    return (s - pd.to_timedelta(s.dt.day_of_week, unit="D")).dt.normalize()


def order_otif(sales_orders: pd.DataFrame, order_lines: pd.DataFrame) -> pd.DataFrame:
    """One row per shipped order: ship date (last line), on time, in full, lead time in working days."""
    ln = order_lines[order_lines["line_status"].isin(["Shipped", "Closed"]) & order_lines["shipped_date"].notna()].copy()
    if ln.empty:
        return pd.DataFrame(columns=["order_id", "ship_date", "on_time", "in_full", "otif", "lead_days"])
    ln["on_time"] = ln["shipped_date"] <= ln["promise_date"]
    ln["in_full"] = (ln["shipped_qty"] <= 0) | (ln["shipped_qty"] >= ln["qty"])
    g = ln.groupby("order_id").agg(ship_date=("shipped_date", "max"), on_time=("on_time", "all"), in_full=("in_full", "all")).reset_index()
    g = g.merge(sales_orders[["order_id", "order_date"]], on="order_id", how="left")
    g["otif"] = g["on_time"] & g["in_full"]
    ok = g["order_date"].notna() & g["ship_date"].notna()
    g["lead_days"] = np.nan
    g.loc[ok, "lead_days"] = np.busday_count(g.loc[ok, "order_date"].values.astype("datetime64[D]"),
                                             g.loc[ok, "ship_date"].values.astype("datetime64[D]"))
    return g


def plant_kpis(data: Dataset, sales_orders: pd.DataFrame | None = None, order_lines: pd.DataFrame | None = None,
               start: date | None = None, end: date | None = None) -> PlantKPIs:
    so = data.sales_orders if sales_orders is None else sales_orders
    ol = data.order_lines if order_lines is None else order_lines
    lo = pd.Timestamp(start) if start else pd.Timestamp.min
    hi = pd.Timestamp(end) if end else pd.Timestamp.max
    crew = dict(zip(data.work_centers["wc_id"], data.work_centers["min_operators_shift"], strict=False))

    o = order_otif(so, ol)
    o = o[(o["ship_date"] >= lo) & (o["ship_date"] <= hi)]
    jl = data.job_log.copy()
    jl["day"] = pd.to_datetime(jl["start"].str.slice(0, 10), errors="coerce")
    jl = jl[(jl["day"] >= lo) & (jl["day"] <= hi)]
    jl["labour_h"] = (jl["setup_min"] + jl["run_min"]) / 60.0 * jl["wc_id"].map(crew).fillna(1)
    sl = data.shift_log.copy()
    sl = sl[(sl["date"] >= lo) & (sl["date"] <= hi)]

    setup = (jl.groupby("wc_id", as_index=False).agg(setups=("setup_min", "size"), avg_setup_min=("setup_min", "mean"))
             if len(jl) else pd.DataFrame(columns=["wc_id", "setups", "avg_setup_min"]))
    setup["avg_setup_min"] = setup["avg_setup_min"].round(1)
    setup["target_min"] = setup["wc_id"].map(SETUP_TARGETS)
    sched = sl.assign(sched_min=sl["planned_hours"] * 60.0)
    up = (sched.groupby("wc_id", as_index=False).agg(scheduled_min=("sched_min", "sum"), downtime_min=("downtime_min", "sum"))
          if len(sched) else pd.DataFrame(columns=["wc_id", "scheduled_min", "downtime_min"]))
    up["uptime_pct"] = ((up["scheduled_min"] - up["downtime_min"]) / up["scheduled_min"].replace(0, np.nan) * 100).round(1)
    reg = float((sl["actual_hours"] - sl["overtime_hours"]).sum())

    def pct(a: float, b: float) -> float | None:
        return None if not b else round(a / b * 100.0, 1)

    # weekly trend
    w = pd.DataFrame()
    if len(o) or len(jl):
        ow = o.assign(week=_week(o["ship_date"])).groupby("week").agg(otif=("otif", "mean"), lead_days=("lead_days", "mean"))
        jw = jl.assign(week=_week(jl["day"])).groupby("week").agg(setup_min=("setup_min", "mean"), good=("good_pcs", "sum"),
                                                                    waste=("waste_pcs", "sum"), labour_h=("labour_h", "sum"))
        swk = sl.assign(week=_week(sl["date"]), sched_min=sl["planned_hours"] * 60).groupby("week").agg(
            sched=("sched_min", "sum"), down=("downtime_min", "sum"), ot=("overtime_hours", "sum"), act=("actual_hours", "sum"))
        w = ow.join(jw, how="outer").join(swk, how="outer").reset_index()
        w["otif"] = (w["otif"] * 100).round(1)
        w["lead_days"] = w["lead_days"].round(1)
        w["setup_min"] = w["setup_min"].round(1)
        w["waste_pct"] = (w["waste"] / (w["good"] + w["waste"]) * 100).round(2)
        w["productivity"] = (w["good"] / w["labour_h"]).round(0)
        w["uptime_pct"] = ((w["sched"] - w["down"]) / w["sched"].replace(0, np.nan) * 100).round(1)
        w["overtime_pct"] = (w["ot"] / (w["act"] - w["ot"]).replace(0, np.nan) * 100).round(1)
        w = w[["week", "otif", "lead_days", "setup_min", "uptime_pct", "waste_pct", "productivity", "overtime_pct"]]
    dt = sl[sl["downtime_min"] > 0]
    dtw = (dt.assign(week=_week(dt["date"])).groupby(["week", "wc_id", "downtime_reason"], as_index=False)["downtime_min"].sum()
           if len(dt) else pd.DataFrame(columns=["week", "wc_id", "downtime_reason", "downtime_min"]))

    good, waste = float(jl["good_pcs"].sum()), float(jl["waste_pcs"].sum())
    return PlantKPIs(
        otif=pct(float(o["otif"].sum()), len(o)), on_time=pct(float(o["on_time"].sum()), len(o)),
        in_full=pct(float(o["in_full"].sum()), len(o)), orders_shipped=len(o),
        lead_time_days=round(float(o["lead_days"].mean()), 1) if len(o) else None, setup_by_wc=setup,
        uptime=pct(float(up["scheduled_min"].sum() - up["downtime_min"].sum()), float(up["scheduled_min"].sum())),
        uptime_by_wc=up, waste_pct=None if good + waste == 0 else round(waste / (good + waste) * 100.0, 2),
        productivity=None if jl["labour_h"].sum() == 0 else round(good / float(jl["labour_h"].sum()), 0),
        overtime_pct=pct(float(sl["overtime_hours"].sum()), reg), weekly=w, downtime_weekly=dtw)


def crew_coverage(data: Dataset) -> pd.DataFrame:
    """Per shift and work centre: setup-qualified operators (skill 3 or 4) on that shift vs machines that run on it."""
    ops = data.operators[data.operators["active"]]
    sk = data.skills[data.skills["skill_level"] >= 3].merge(ops[["operator_id", "shift"]], on="operator_id")
    shifts = ["Day", "Afternoon", "Night"]
    rows = []
    for wc in data.work_centers.itertuples():
        for sh in shifts[: int(wc.shifts_per_day)]:
            q = sk[(sk["wc_id"] == wc.wc_id) & (sk["shift"] == sh)]["operator_id"].nunique()
            rows.append(dict(shift=sh, wc_id=wc.wc_id, work_center=wc.name, machines=int(wc.machines), setup_qualified=int(q),
                             gap=max(0, int(wc.machines) - int(q))))
    return pd.DataFrame(rows, columns=["shift", "wc_id", "work_center", "machines", "setup_qualified", "gap"])
