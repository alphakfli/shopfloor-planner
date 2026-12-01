"""Sequencing levers and alternate work centres for a converting plant.

Levers re-order one machine's jobs for one week to cut setup minutes, using the changeover matrix:

* ``colour``      colour campaign: light inks to dark, the same ink set together (one wash-up)
* ``size``        size wheel: small boxes to large
* ``flute_wall``  flute and wall blocks: single wall by flute, then double wall
* ``shared_die``  jobs that share a die back to back
* ``combined``    all of the above: wall and flute, then colour, then die, then size
* ``guarded``     the combined order inside each due day (never moves a job past a day it must leave the machine)

Each proposal is simulated on the machine-week: setup minutes from the matrix, run minutes from the routing, day by day
against the machine's capacity. The due-date guard compares the day each job leaves the machine with the latest day it
may leave (its work order due date minus one day per later operation). A lever that would make a job late shows the
trade-off (setup minutes saved against jobs made late) before anything is applied. Applying pins each job on that
machine to its simulated start day, as a Planning workbench draft; the scheduler keeps planning capacity with average
setups, so the minutes saved show here as capacity freed.

Alternate work centres: a job can move to another machine of the same department when that machine can run it
(``work_centers.max_colours`` print stations, ``max_blank_in`` blank length). ``move_wc`` is the workbench action.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from shopfloor.changeover import INK_ORDER, matrix_dict, setup_minutes
from shopfloor.models import Dataset
from shopfloor.order_promise import add_workdays

LEVERS = {
    "current": "Current plan order",
    "colour": "Colour campaign (light to dark)",
    "size": "Size wheel (small to large)",
    "flute_wall": "Flute and wall blocks",
    "shared_die": "Shared dies back to back",
    "combined": "Combined: wall, flute, colour, die, size",
    "guarded": "Combined, within each due day (due-date guard)",
}


def _darkest(inks: str) -> int:
    v = [INK_ORDER.index(i.strip()) for i in str(inks or "").split(",") if i.strip() in INK_ORDER]
    return max(v) if v else -1


def blank_length(spec: dict) -> float:
    """Blank length in inches: an RSC or HSC opens to 2 x (length + width) + 1.5 in glue flap; other styles their length."""
    if spec.get("style") in ("RSC", "HSC"):
        return 2.0 * (float(spec.get("length_in", 0)) + float(spec.get("width_in", 0))) + 1.5
    return float(spec.get("length_in", 0))


def can_run(data: Dataset, item_id: str, wc_id: str) -> tuple[bool, str]:
    """Whether ``wc_id`` can make ``item_id`` (print stations and blank length)."""
    wc = data.work_centers.set_index("wc_id")
    if wc_id not in wc.index:
        return False, f"{wc_id} is not a work centre."
    sp = data.sku_specs.set_index("item_id")
    if item_id not in sp.index:
        return True, ""
    s = sp.loc[item_id].to_dict()
    cols, mx_cols = int(s.get("colours", 0)), int(wc.loc[wc_id, "max_colours"])
    if mx_cols and cols > mx_cols:
        return False, f"{item_id} prints {cols} colours; {wc_id} has {mx_cols} stations."
    blen, mx_blank = blank_length(s), float(wc.loc[wc_id, "max_blank_in"])
    if mx_blank and blen > mx_blank:
        return False, f"{item_id} needs a {blen:g} in blank; {wc_id} takes {mx_blank:g} in."
    return True, ""


# --------------------------------------------------------------------------- machine-week jobs and simulation
def machine_week_jobs(data: Dataset, ev, wc_id: str, week_start: date) -> pd.DataFrame:
    """The jobs the plan runs on ``wc_id`` in the week starting ``week_start``, in plan order."""
    ops = ev.schedule.operations
    w0, w1 = pd.Timestamp(week_start), pd.Timestamp(week_start + timedelta(days=6))
    j = ops[(ops["wc_id"] == wc_id) & ops["start_date"].notna() & (ops["start_date"] >= w0) & (ops["start_date"] <= w1)].copy()
    if j.empty:
        return pd.DataFrame(columns=["order_id", "item_id", "qty", "due_date", "later_ops", "start_date"])
    o = ev.data.orders.set_index("order_id")
    j["item_id"] = j["order_id"].map(o["item_id"])
    j["qty"] = j["order_id"].map(o["qty"]).astype(float)
    j["due_date"] = j["order_id"].map(o["due_date"])
    fam = j["order_id"].map(o["product_family"])
    rt = ev.data.routings
    later = []
    for f, seq in zip(fam, j["seq"], strict=False):
        later.append(int(((rt["product_family"] == f) & (rt["seq"] > int(seq))).sum()))
    j["later_ops"] = later
    sort_cols = ["start_date", "load_seq"] if "load_seq" in j.columns else ["start_date"]
    return j.sort_values(sort_cols, kind="stable")[["order_id", "item_id", "qty", "due_date", "later_ops", "start_date"]].reset_index(drop=True)


def _day_capacity(data: Dataset, wc_id: str, day: date) -> float:
    """Regular minutes ``wc_id`` can run on ``day`` (calendar rules applied)."""
    wc = data.work_centers.set_index("wc_id").loc[wc_id]
    if day.weekday() >= int(wc["days_per_week"]):
        return 0.0
    mins = float(wc["machines"]) * float(wc["shifts_per_day"]) * float(wc["hours_per_shift"]) * 60.0 * float(wc["efficiency_pct"]) / 100.0
    cal = data.capacity_calendar
    if len(cal):
        hit = cal[(cal["date"] == pd.Timestamp(day)) & cal["wc_id"].isin([wc_id, "ALL", ""])]
        if len(hit):
            mins *= float(hit["available_pct"].min()) / 100.0
    return mins


def simulate(data: Dataset, wc_id: str, week_start: date, jobs: pd.DataFrame, order: list[int] | None = None,
             prev_item: str | None = None) -> pd.DataFrame:
    """Run ``jobs`` (rows of ``machine_week_jobs``) in ``order`` on the machine from Monday: setup, run, finish day."""
    mx = matrix_dict(data.changeover_matrix)
    sp = data.sku_specs.set_index("item_id").to_dict("index")
    rt = data.routings
    order = list(range(len(jobs))) if order is None else order
    wc = data.work_centers.set_index("wc_id").loc[wc_id]
    eff = float(wc["efficiency_pct"]) / 100.0
    day, left = week_start, _day_capacity(data, wc_id, week_start)
    prev = dict(sp[prev_item], item_id=prev_item) if prev_item in sp else None
    rows = []
    for k in order:
        j = jobs.iloc[k]
        nxt = dict(sp.get(j["item_id"], {}), item_id=j["item_id"])
        su = setup_minutes(prev, nxt, wc_id, mx) if wc_id in mx else 0.0
        rph = rt[(rt["wc_id"] == wc_id)]["run_hours_per_unit"]
        run = float(j["qty"]) * (float(rph.iloc[0]) if len(rph) else 0.0) * 60.0 / max(eff, 0.01)
        need = su + run
        start_day = day
        while need > 1e-9:
            if left <= 1e-9:
                day = day + timedelta(days=1)
                left = _day_capacity(data, wc_id, day)
                if need == su + run:
                    start_day = day
                continue
            take = min(left, need)
            left -= take
            need -= take
        due = pd.Timestamp(j["due_date"]).date() if pd.notna(j["due_date"]) else None
        latest = add_workdays(due, -int(j["later_ops"])) if due else None
        rows.append(dict(order_id=j["order_id"], item_id=j["item_id"], qty=float(j["qty"]), setup_min=round(su, 1),
                         run_min=round(run, 1), start_day=start_day, finish_day=day, latest_day=latest,
                         late=bool(latest is not None and day > latest)))
        prev = nxt
    return pd.DataFrame(rows)


def _order_for(lever: str, jobs: pd.DataFrame, sp: dict) -> list[int]:
    def spec(k: int) -> dict:
        return sp.get(jobs.iloc[k]["item_id"], {})

    idx = list(range(len(jobs)))
    size = lambda k: (float(spec(k).get("length_in", 0)), float(spec(k).get("width_in", 0)), float(spec(k).get("depth_in", 0)))  # noqa: E731
    colour = lambda k: (_darkest(spec(k).get("inks", "")), str(spec(k).get("inks", "")))  # noqa: E731
    wall = lambda k: (spec(k).get("wall", ""), spec(k).get("flute", ""))  # noqa: E731
    if lever == "colour":
        return sorted(idx, key=lambda k: (colour(k), k))
    if lever == "size":
        return sorted(idx, key=lambda k: (size(k), k))
    if lever == "flute_wall":
        return sorted(idx, key=lambda k: (wall(k), k))
    if lever == "shared_die":
        first: dict[str, int] = {}
        for k in idx:
            first.setdefault(str(spec(k).get("die_id", "")) or f"_{k}", k)
        return sorted(idx, key=lambda k: (first[str(spec(k).get("die_id", "")) or f"_{k}"], k))
    if lever in ("combined", "guarded"):
        key = lambda k: (wall(k), colour(k), str(spec(k).get("die_id", "")), size(k), k)  # noqa: E731
        if lever == "combined":
            return sorted(idx, key=key)
        latest = [add_workdays(pd.Timestamp(jobs.iloc[k]["due_date"]).date(), -int(jobs.iloc[k]["later_ops"]))
                  if pd.notna(jobs.iloc[k]["due_date"]) else date.max for k in idx]
        return sorted(idx, key=lambda k: (latest[k], key(k)))
    return idx


def lever_options(data: Dataset, ev, wc_id: str, week_start: date) -> dict:
    """Simulate every lever on one machine-week. Returns jobs, a summary row per lever and each lever's simulated run."""
    jobs = machine_week_jobs(data, ev, wc_id, week_start)
    if jobs.empty:
        return dict(jobs=jobs, summary=pd.DataFrame(), runs={})
    sp = data.sku_specs.set_index("item_id").to_dict("index")
    runs = {lv: simulate(data, wc_id, week_start, jobs, _order_for(lv, jobs, sp)) for lv in LEVERS}
    base = runs["current"]
    base_late = set(base.loc[base["late"], "order_id"])
    rows = []
    for lv, r in runs.items():
        newly = sorted(set(r.loc[r["late"], "order_id"]) - base_late)
        su = float(r["setup_min"].sum())
        rows.append(dict(lever=lv, name=LEVERS[lv], jobs=len(r), setup_min=round(su, 0),
                         saved_min=round(float(base["setup_min"].sum()) - su, 0),
                         saved_pct=round((float(base["setup_min"].sum()) - su) / max(float(base["setup_min"].sum()), 1) * 100, 1),
                         avg_setup=round(su / max(len(r), 1), 1), last_finish=r["finish_day"].max(),
                         newly_late=len(newly), newly_late_orders=", ".join(newly), safe=not newly))
    return dict(jobs=jobs, summary=pd.DataFrame(rows), runs=runs)


def lever_actions(run: pd.DataFrame, wc_id: str, lever: str) -> list[dict]:
    """Workbench actions that put a simulated sequence in the plan: pin each job on the machine to its start day."""
    out = []
    for r in run.itertuples():
        out.append(dict(kind="pin", params=dict(order_id=r.order_id, wc_id=wc_id, date=pd.Timestamp(r.start_day).date().isoformat(),
                                                note=f"Sequence: {LEVERS.get(lever, lever)}")))
    return out


def history_sequence_gap(data: Dataset, wc_id: str, lever: str = "combined") -> dict:
    """How much the job log's actual run order on ``wc_id`` loses against ``lever``, per day (setup minutes from the matrix)."""
    mx = matrix_dict(data.changeover_matrix)
    sp = data.sku_specs.set_index("item_id").to_dict("index")
    jl = data.job_log[data.job_log["wc_id"] == wc_id].copy()
    if jl.empty:
        return dict(actual=0.0, lever=0.0, gap_pct=0.0, days=0)
    jl["day"] = jl["start"].str.slice(0, 10)
    act = lev = 0.0
    for _, g in jl.sort_values("start").groupby("day"):
        items = g["item_id"].tolist()
        jobs = pd.DataFrame(dict(item_id=items, due_date=pd.NaT, later_ops=0))
        order = _order_for(lever, jobs, sp)
        prev = None
        for iid in items:
            nxt = dict(sp.get(iid, {}), item_id=iid)
            act += setup_minutes(prev, nxt, wc_id, mx)
            prev = nxt
        prev = None
        for k in order:
            nxt = dict(sp.get(items[k], {}), item_id=items[k])
            lev += setup_minutes(prev, nxt, wc_id, mx)
            prev = nxt
    return dict(actual=round(act, 0), lever=round(lev, 0), gap_pct=round((act - lev) / max(lev, 1) * 100, 1), days=int(jl["day"].nunique()))


# --------------------------------------------------------------------------- alternate work centres
def alternates(data: Dataset, wc_id: str) -> list[str]:
    wc = data.work_centers.set_index("wc_id")
    if wc_id not in wc.index:
        return []
    dep = wc.loc[wc_id, "department"]
    return [w for w in wc.index if w != wc_id and wc.loc[w, "department"] == dep]


def move_candidates(data: Dataset, ev, wc_id: str, week_start: date) -> pd.DataFrame:
    """Jobs on ``wc_id`` that week that another machine of the same department can run, late and at-risk first."""
    jobs = machine_week_jobs(data, ev, wc_id, week_start)
    so = ev.schedule.orders.set_index("order_id")
    rows = []
    for j in jobs.itertuples():
        for alt in alternates(data, wc_id):
            ok, why = can_run(data, j.item_id, alt)
            st = str(so.loc[j.order_id, "schedule_status"]) if j.order_id in so.index else ""
            rows.append(dict(order_id=j.order_id, item_id=j.item_id, qty=j.qty, due_date=j.due_date, status=st, to_wc=alt,
                             can_run=ok, reason=why))
    out = pd.DataFrame(rows, columns=["order_id", "item_id", "qty", "due_date", "status", "to_wc", "can_run", "reason"])
    rank = {"Late": 0, "At risk (<=2d buffer)": 1}
    return out.assign(_r=out["status"].map(rank).fillna(2)).sort_values(["_r", "due_date"]).drop(columns="_r").reset_index(drop=True)
