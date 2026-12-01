"""Kaizen & Standard Work: studies to standards, standards into the plan, line balance and labour performance.

How it hangs together (agreed design, see docs/kaizen-standard-work.md):

* a **routing step** is ``product_family`` + ``seq`` (routings are per family). A setup standard may leave the family
  blank: it then covers every routing step on its work centre (``seq`` = 0);
* a time study gives a draft standard; **submitting** it creates a Planning workbench draft with a ``standard`` action,
  proposed by one person and approved by another. Once approved the action is a decision in force, so the routing's
  run hours (run standards) or setup hours (setup standards) change in every schedule run and the freed capacity shows
  against the plan in force. ``sync_standards`` then marks the standard Approved and the one it replaces Superseded;
* a routing step with no approved standard is **provisional**: the routing's own hours are used until a study is done;
* a line is one routing step with a crew; its stations are operator positions. An approved rebalance that changes the
  number of stations becomes a ``crew`` action (crew size on the routing step, shown on the dispatch list);
* labour performance comes from ``labour_log``: earned hours = good units x standard labour hours per unit (the routing's
  labour hours, with the standards in force), efficiency = earned / hours on standard, utilization = hours on standard /
  hours paid.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pandas as pd

from shopfloor.line_balance import assign_stations, balance_metrics, station_loads, takt_seconds
from shopfloor.models import Dataset, normalize
from shopfloor.time_study import abnormal_cycles, study_summary
from shopfloor.workbench import Action, apply_actions

LIVE = ("Approved",)
OPEN = ("Draft", "Proposed")


def step_label(product_family: str, seq: int, wc_id: str, kind: str = "run") -> str:
    if kind == "setup" and not product_family:
        return f"{wc_id} setup (all steps)"
    what = "setup" if kind == "setup" else f"op {int(seq)}"
    return f"{product_family} {what} ({wc_id})"


def _step_rows(data: Dataset, product_family: str, seq: int, wc_id: str) -> pd.DataFrame:
    rt = data.routings
    if not product_family:
        return rt[rt["wc_id"] == wc_id]
    return rt[(rt["product_family"] == product_family) & (rt["seq"] == int(seq))]


def crew_of(data: Dataset, product_family: str, seq: int, wc_id: str) -> int:
    rows = _step_rows(data, product_family, seq, wc_id)
    if len(rows) and int(rows["crew_size"].iloc[0]) > 0:
        return int(rows["crew_size"].iloc[0])
    wc = data.work_centers[data.work_centers["wc_id"] == wc_id]
    return int(wc["min_operators_shift"].iloc[0]) if len(wc) else 1


def routing_seconds(data: Dataset, product_family: str, seq: int, wc_id: str, kind: str) -> float:
    """The routing's own time for a step: run seconds per unit, or setup seconds (mean over the work centre's steps)."""
    rows = _step_rows(data, product_family, seq, wc_id)
    if rows.empty:
        return 0.0
    col = "setup_hours" if kind == "setup" else "run_hours_per_unit"
    return float(rows[col].mean()) * 3600.0


def _key(df: pd.DataFrame, product_family: str, seq: int, wc_id: str, kind: str) -> pd.Series:
    return ((df["product_family"] == product_family) & (df["seq"] == int(seq)) & (df["wc_id"] == wc_id)
            & (df["kind"] == kind))


def live_standard(data: Dataset, product_family: str, seq: int, wc_id: str, kind: str) -> pd.Series | None:
    """The approved standard in force for a step (highest version), or None."""
    st = data.standards
    m = _key(st, product_family, seq, wc_id, kind) & st["status"].isin(LIVE)
    if not m.any():
        return None
    return st[m].sort_values("version").iloc[-1]


def standards_register(data: Dataset) -> pd.DataFrame:
    """One row per routing step (and per work-centre setup standard): the standard in force, or Provisional."""
    rows = []
    for r in data.routings.drop_duplicates(["product_family", "seq"]).itertuples():
        if " @ " in str(r.product_family):
            continue   # workbench clone for an alternate machine
        live = live_standard(data, r.product_family, r.seq, r.wc_id, "run")
        rt_sec = float(r.run_hours_per_unit) * 3600.0
        rows.append(dict(
            step=step_label(r.product_family, r.seq, r.wc_id), product_family=r.product_family, seq=int(r.seq),
            wc_id=r.wc_id, kind="run", operation=r.operation,
            status="Approved" if live is not None else "Provisional",
            version=int(live["version"]) if live is not None else 0,
            standard_sec=round(float(live["standard_time_sec"]), 2) if live is not None else round(rt_sec, 2),
            routing_sec=round(rt_sec, 2), crew=crew_of(data, r.product_family, r.seq, r.wc_id),
            study_id=str(live["study_id"]) if live is not None else "",
            effective_date=live["effective_date"] if live is not None else pd.NaT,
            approved_by=str(live["approved_by"]) if live is not None else ""))
    st = data.standards
    for (fam, seq, wc), _g in st[(st["kind"] == "setup")].groupby(["product_family", "seq", "wc_id"]):
        live = live_standard(data, fam, seq, wc, "setup")
        rows.append(dict(
            step=step_label(fam, seq, wc, "setup"), product_family=fam, seq=int(seq), wc_id=wc, kind="setup",
            operation="Setup / changeover", status="Approved" if live is not None else "Provisional",
            version=int(live["version"]) if live is not None else 0,
            standard_sec=round(float(live["standard_time_sec"]), 2) if live is not None else round(routing_seconds(data, fam, seq, wc, "setup"), 2),
            routing_sec=round(routing_seconds(data, fam, seq, wc, "setup"), 2), crew=crew_of(data, fam, seq, wc),
            study_id=str(live["study_id"]) if live is not None else "",
            effective_date=live["effective_date"] if live is not None else pd.NaT,
            approved_by=str(live["approved_by"]) if live is not None else ""))
    return pd.DataFrame(rows)


# ---- time studies
def study_row(data: Dataset, study_id: str) -> pd.Series:
    return data.time_studies.set_index("study_id").loc[study_id]


def study_result(data: Dataset, study_id: str) -> dict:
    """Element table, abnormal cycles, the step's standard per cycle and per unit, and warnings."""
    s = study_row(data, study_id)
    obs = data.observations[data.observations["study_id"] == study_id]
    el = data.work_elements.set_index("element_id")
    summ = study_summary(obs, allowance_pct=float(s["allowance_pct"]),
                         ratings={e: float(s["rating_pct"]) for e in obs["element_id"].unique()})
    if len(summ):
        summ.insert(1, "description", summ["element_id"].map(el["description"]).fillna(""))
        summ.insert(2, "type", summ["element_id"].map(el["type"]).fillna(""))
        summ.insert(3, "value_add", summ["element_id"].map(el["value_add"]).fillna(""))
        if s["kind"] == "setup":
            summ.insert(4, "smed", summ["element_id"].map(el["smed"]).fillna(""))
    units = max(float(s["units_observed"]), 1e-9)
    per_cycle = float(summ["standard_sec"].sum()) if len(summ) else 0.0
    normal_cycle = float(summ["normal_sec"].sum()) if len(summ) else 0.0
    warnings = [f"{r.element_id}: {r.cycles_valid} valid cycles, {max(10, r.cycles_needed)} needed for +/-5% at 95%."
                for r in summ.itertuples() if not r.enough_cycles]
    return dict(study=s, elements=summ, abnormal=abnormal_cycles(obs), standard_cycle_sec=round(per_cycle, 2),
                normal_cycle_sec=round(normal_cycle, 2), standard_sec=round(per_cycle / units, 4),
                normal_sec=round(normal_cycle / units, 4), warnings=warnings)


def compare_with_current(data: Dataset, study_id: str) -> dict:
    s = study_row(data, study_id)
    res = study_result(data, study_id)
    live = live_standard(data, s["product_family"], s["seq"], s["wc_id"], s["kind"])
    cur = float(live["standard_time_sec"]) if live is not None else routing_seconds(data, s["product_family"], s["seq"], s["wc_id"], s["kind"])
    new = res["standard_sec"]
    return dict(current_sec=round(cur, 4), current_source="approved standard" if live is not None else "routing (provisional)",
                new_sec=new, change_pct=round((new - cur) / cur * 100.0, 1) if cur else 0.0)


def _next_id(df: pd.DataFrame, col: str, prefix: str) -> str:
    ids = df[col].astype(str)
    nums = pd.to_numeric(ids[ids.str.startswith(f"{prefix}-")].str.extract(r"(\d+)$")[0], errors="coerce").dropna()
    return f"{prefix}-{int(nums.max()) + 1 if len(nums) else 1:02d}"


def standard_action(data: Dataset, study_id: str, crew: int | None = None) -> tuple[dict, dict]:
    """The draft standard a study gives, and the workbench action that puts it into the routing.

    Run standard: run hours per unit = standard / 3600 and labour hours = run hours x crew.
    Setup standard: the step's (or work centre's) setup hours and changeover matrix scale by new / current standard.
    """
    s = study_row(data, study_id)
    res = study_result(data, study_id)
    fam, seq, wc, kind = str(s["product_family"]), int(s["seq"]), str(s["wc_id"]), str(s["kind"])
    crew = int(crew or crew_of(data, fam, seq, wc))
    st = data.standards
    m = _key(st, fam, seq, wc, kind)
    sid = _next_id(st, "standard_id", "STD")
    row = dict(standard_id=sid, product_family=fam, seq=seq, wc_id=wc, kind=kind, study_id=study_id,
               version=int(st.loc[m, "version"].max()) + 1 if m.any() else 1, normal_time_sec=res["normal_sec"],
               allowance_pct=float(s["allowance_pct"]), standard_time_sec=res["standard_sec"], crew_size=crew, status="Draft",
               effective_date=None, note=str(s["notes"]))
    params = dict(standard_id=sid, product_family=fam, seq=seq, wc_id=wc, standard_kind=kind)
    if kind == "setup":
        cmp_ = compare_with_current(data, study_id)
        params["setup_factor"] = round(res["standard_sec"] / cmp_["current_sec"], 6) if cmp_["current_sec"] else 1.0
    else:
        run_sec, labour_sec = res["standard_sec"], res["standard_sec"] * crew
        line = line_for_step(data, fam, seq)
        if line:   # a balanced line runs at its bottleneck station's pace with one person per station
            info = line_setup(data, line)
            ev = evaluate_line(info["elements"], info["available_min"], info["demand"])
            units = max(float(s["units_observed"]), 1e-9)
            crew = int(ev["metrics"]["stations"])
            run_sec = ev["metrics"]["bottleneck_sec"] / units
            labour_sec = run_sec * crew
            row.update(crew_size=crew, note=(row["note"] + "; " if row["note"] else "") + f"line {line}: run at the bottleneck station")
        params.update(run_hours_per_unit=round(run_sec / 3600.0, 9), labour_hours_per_unit=round(labour_sec / 3600.0, 9),
                      crew_size=crew)
    return row, dict(kind="standard", params=params)


def add_standard(standards: pd.DataFrame, row: dict) -> pd.DataFrame:
    new = normalize("standards", pd.DataFrame([row]))
    return new if standards.empty else normalize("standards", pd.concat([standards, new], ignore_index=True))


def sync_standards(standards: pd.DataFrame, studies: pd.DataFrame, drafts: dict[int, tuple[str, str, object]],
                   today: date) -> tuple[pd.DataFrame, pd.DataFrame, bool]:
    """Follow the workbench decisions: ``drafts`` maps draft_id -> (status, decided_by, decided_at).

    A Proposed standard whose draft was approved becomes Approved (the one it replaces Superseded); a rejected one
    becomes Rejected. The study follows.
    """
    st, ts, changed = standards.copy(), studies.copy(), False
    for i in st.index[st["status"].isin(OPEN) & (st["draft_id"] > 0)]:
        info = drafts.get(int(st.at[i, "draft_id"]))
        if not info or info[0] not in ("Approved", "Rejected"):
            continue
        status, who = info[0], info[1]
        if status == "Approved":
            same = _key(st, st.at[i, "product_family"], st.at[i, "seq"], st.at[i, "wc_id"], st.at[i, "kind"])
            st.loc[same & st["status"].isin(LIVE), "status"] = "Superseded"
            st.at[i, "status"], st.at[i, "approved_by"] = "Approved", who
            st.at[i, "effective_date"] = pd.Timestamp(today)
        else:
            st.at[i, "status"] = "Rejected"
        ts.loc[ts["study_id"] == st.at[i, "study_id"], "status"] = status
        changed = True
    return st, ts, changed


# ---- applying actions (called from workbench.apply_actions)
def apply_standard(rts: pd.DataFrame, matrix: pd.DataFrame, p: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    rts, matrix = rts.copy(), matrix.copy()
    fam, wc = str(p.get("product_family", "")), str(p.get("wc_id", ""))
    m = (rts["wc_id"] == wc) if not fam else ((rts["product_family"] == fam) & (rts["seq"] == int(p.get("seq", 0))))
    clones = rts["product_family"].str.startswith(f"{fam} @ ") & (rts["seq"] == int(p.get("seq", 0))) if fam else m
    m = m | clones
    if p.get("standard_kind") == "setup":
        f = float(p.get("setup_factor", 1.0))
        rts.loc[m, "setup_hours"] = (rts.loc[m, "setup_hours"] * f).round(4)
        if len(matrix):
            mm = matrix["wc_id"] == wc
            matrix.loc[mm, "minutes"] = (matrix.loc[mm, "minutes"] * f).round(2)
    else:
        rts.loc[m, "run_hours_per_unit"] = float(p["run_hours_per_unit"])
        rts.loc[m, "labour_hours_per_unit"] = float(p["labour_hours_per_unit"])
        if int(p.get("crew_size", 0)) > 0:
            rts.loc[m, "crew_size"] = int(p["crew_size"])
    return rts, matrix


def apply_crew(rts: pd.DataFrame, wcs: pd.DataFrame, p: dict) -> pd.DataFrame:
    rts = rts.copy()
    m = (rts["product_family"] == p["product_family"]) & (rts["seq"] == int(p["seq"]))
    for i in rts.index[m]:
        old = int(rts.at[i, "crew_size"]) or int(wcs.loc[wcs["wc_id"] == rts.at[i, "wc_id"], "min_operators_shift"].iloc[0])
        new = int(p["crew_size"])
        rts.at[i, "labour_hours_per_unit"] = float(rts.at[i, "labour_hours_per_unit"]) * new / max(old, 1)
        rts.at[i, "crew_size"] = new
    return rts


# ---- line balance
def lines(data: Dataset) -> pd.DataFrame:
    lb = data.line_balance
    if lb.empty:
        return pd.DataFrame(columns=["line_id", "product_family", "seq", "wc_id"])
    return lb.drop_duplicates("line_id")[["line_id", "product_family", "seq", "wc_id"]].reset_index(drop=True)


def line_for_step(data: Dataset, product_family: str, seq: int) -> str:
    lb = data.line_balance
    m = (lb["product_family"] == product_family) & (lb["seq"] == int(seq))
    return str(lb.loc[m, "line_id"].iloc[0]) if m.any() else ""


def line_setup(data: Dataset, line_id: str) -> dict:
    """The line's current balance (latest version): elements with seconds and stations, available time and demand."""
    lb = data.line_balance[data.line_balance["line_id"] == line_id]
    cur = lb[lb["version"] == lb["version"].max()]
    fam, seq, wc = str(cur["product_family"].iloc[0]), int(cur["seq"].iloc[0]), str(cur["wc_id"].iloc[0])
    el = data.work_elements[(data.work_elements["product_family"] == fam) & (data.work_elements["seq"] == seq)
                            & (data.work_elements["kind"] == "run")].sort_values("element_no")
    secs = element_seconds(data, fam, seq, wc)
    out = el[["element_id", "description", "type", "value_add", "predecessors"]].copy()
    out["seconds"] = out["element_id"].map(secs).fillna(0.0)
    out["station"] = out["element_id"].map(dict(zip(cur["element_id"], cur["station"], strict=False))).fillna(1).astype(int)
    return dict(product_family=fam, seq=seq, wc_id=wc, elements=out.reset_index(drop=True),
                available_min=float(cur["available_min_shift"].iloc[0]), demand=float(cur["demand_per_shift"].iloc[0]),
                version=int(cur["version"].iloc[0]), stations=int(cur["station"].max()))


def element_seconds(data: Dataset, product_family: str, seq: int, wc_id: str) -> dict[str, float]:
    """Standard seconds per element from the step's latest approved study (else its latest study)."""
    ts = data.time_studies
    m = (ts["product_family"] == product_family) & (ts["seq"] == int(seq)) & (ts["wc_id"] == wc_id) & (ts["kind"] == "run")
    if not m.any():
        return {}
    cand = ts[m].sort_values("date")
    appr = cand[cand["status"] == "Approved"]
    sid = str((appr if len(appr) else cand).iloc[-1]["study_id"])
    res = study_result(data, sid)
    return dict(zip(res["elements"]["element_id"], res["elements"]["standard_sec"], strict=False))


def evaluate_line(elements: pd.DataFrame, available_min: float, demand: float, use: str = "current",
                  overrides: dict[str, int] | None = None) -> dict:
    """``use`` = current (the saved stations, with ``overrides`` on top) or auto (largest-candidate balance)."""
    takt = takt_seconds(available_min, demand)
    if use == "auto":
        base = assign_stations(elements, takt)
    else:
        base = elements.copy()
    el, st = station_loads(base, takt, overrides)
    if use == "current":   # stations changed against the saved balance count as overrides
        saved = dict(zip(elements["element_id"], elements["station"], strict=False))
        el["overridden"] = el["element_id"].map(saved) != el["station"]
        st = el.groupby("station", as_index=False).agg(seconds=("seconds", "sum"), elements=("element_id", "count"),
                                                       overrides=("overridden", "sum"))
        st["over_takt"] = st["seconds"] > takt + 1e-9
        st["bottleneck"] = st["seconds"] == st["seconds"].max()
        st["idle_sec"] = (takt - st["seconds"]).clip(lower=0.0)
    return dict(takt_sec=takt, elements=el, stations=st, metrics=balance_metrics(st, takt))


def save_balance(line_balance: pd.DataFrame, line_id: str, info: dict, elements: pd.DataFrame, demand: float,
                 approved_by: str) -> pd.DataFrame:
    rows = [dict(line_id=line_id, product_family=info["product_family"], seq=info["seq"], wc_id=info["wc_id"],
                 available_min_shift=info["available_min"], demand_per_shift=demand, element_id=r.element_id,
                 station=int(r.station), overridden=bool(getattr(r, "overridden", False)), version=info["version"] + 1,
                 approved_by=approved_by) for r in elements.itertuples()]
    return normalize("line_balance", pd.concat([line_balance, pd.DataFrame(rows)], ignore_index=True))


# ---- labour standards and productivity
def labour_performance(data: Dataset) -> pd.DataFrame:
    """labour_log with earned hours (good units x standard labour hours per unit, standards in force) and the week."""
    ll = data.labour_log.copy()
    if ll.empty:
        return ll.assign(earned_hours=pd.Series(dtype=float), week=pd.Series(dtype="datetime64[ns]"))
    lh = data.routings.drop_duplicates(["product_family", "seq"]).set_index(["product_family", "seq"])["labour_hours_per_unit"]
    keys = list(zip(ll["product_family"], ll["seq"], strict=False))
    ll["std_labour_h_per_unit"] = [float(lh.get(k, 0.0)) for k in keys]
    ll["earned_hours"] = (ll["good_units"] * ll["std_labour_h_per_unit"]).round(3)
    ll["week"] = ll["date"].dt.to_period("W-SUN").dt.start_time
    return ll


def labour_summary(perf: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    if perf.empty:
        return pd.DataFrame(columns=[*by, "hours_paid", "hours_on_standard", "earned_hours", "efficiency_pct", "utilization_pct"])
    g = perf.groupby(by, as_index=False).agg(hours_paid=("hours_paid", "sum"), hours_on_standard=("hours_on_standard", "sum"),
                                             earned_hours=("earned_hours", "sum"))
    g["efficiency_pct"] = (g["earned_hours"] / g["hours_on_standard"].where(g["hours_on_standard"] > 0) * 100).round(1).fillna(0.0)
    g["utilization_pct"] = (g["hours_on_standard"] / g["hours_paid"].where(g["hours_paid"] > 0) * 100).round(1).fillna(0.0)
    return g.round({"hours_paid": 1, "hours_on_standard": 1, "earned_hours": 1})


def operator_drilldown(data: Dataset, perf: pd.DataFrame, wc_id: str, shift: str) -> pd.DataFrame:
    """Operators on a work centre and shift: efficiency with their skill level there (3+ = independent)."""
    sel = perf[(perf["wc_id"] == wc_id) & (perf["shift"] == shift)]
    out = labour_summary(sel, ["operator_id"])
    if out.empty:
        return out
    sk = data.skills[data.skills["wc_id"] == wc_id].set_index("operator_id")["skill_level"]
    names = data.operators.set_index("operator_id")["name"]
    out.insert(1, "name", out["operator_id"].map(names).fillna(""))
    out["skill_level"] = out["operator_id"].map(sk).fillna(0).astype(int)
    out["trained"] = out["skill_level"] >= 3
    return out.sort_values("efficiency_pct").reset_index(drop=True)


def training_actions(data: Dataset, drill: pd.DataFrame, wc_id: str, shift: str, owner: str = "Shift supervisor",
                     reason: str = "below standard") -> pd.DataFrame:
    """Training rows for the actions list, one per untrained operator in a drill-down (none already open)."""
    acts = data.actions
    open_ = set(acts.loc[(acts["area"] == "Training") & (acts["status"] != "Done"), "action"])
    rows, n = [], len(acts)
    as_of = data.settings.as_of_date
    for r in drill[~drill["trained"]].itertuples():
        text = f"Train {r.name or r.operator_id} ({r.operator_id}) to independent on {wc_id}"
        if text in open_:
            continue
        n += 1
        rows.append(dict(action_id=f"TRN-{n:02d}", area="Training", order_id=wc_id, action=text, owner=owner,
                         due_date=pd.Timestamp(as_of) + pd.Timedelta(days=14), status="Open",
                         impact_note=f"{shift} shift on {wc_id} {reason} ({r.efficiency_pct:.0f}% efficiency, skill {r.skill_level})"))
    return normalize("actions", pd.DataFrame(rows)) if rows else normalize("actions", None)


def retraining_needed(data: Dataset, days: int = 30) -> pd.DataFrame:
    """Operators qualified on a work centre whose standard changed in the last ``days`` days: retrain on the new method."""
    st = data.standards
    as_of = pd.Timestamp(data.settings.as_of_date)
    recent = st[(st["status"] == "Approved") & st["study_id"].ne("") & (st["effective_date"] >= as_of - pd.Timedelta(days=days))]
    if recent.empty:
        return pd.DataFrame(columns=["operator_id", "name", "wc_id", "skill_level", "standard_id", "since"])
    sk = data.skills[data.skills["skill_level"] >= 1].merge(data.operators[["operator_id", "name", "active"]], on="operator_id")
    sk = sk[sk["active"]]
    rows = []
    for r in recent.itertuples():
        for o in sk[sk["wc_id"] == r.wc_id].itertuples():
            rows.append(dict(operator_id=o.operator_id, name=o.name, wc_id=r.wc_id, skill_level=int(o.skill_level),
                             standard_id=r.standard_id, since=r.effective_date))
    return pd.DataFrame(rows)


def with_actions(data: Dataset, plan_actions: list) -> Dataset:
    """The data with approved workbench decisions applied (routings carry the standards in force)."""
    if not plan_actions:
        return data
    out, _, _ = apply_actions(data, [a if isinstance(a, Action) else Action.from_dict(a) for a in plan_actions])
    return replace(data, routings=out.routings, changeover_matrix=out.changeover_matrix)


def freed_capacity(base_load: pd.DataFrame, new_load: pd.DataFrame, wc_id: str, as_of: date, weeks: int = 3) -> pd.DataFrame:
    """Hours used per week on a work centre in the plan in force and with the new standard (daily_wc_load frames)."""
    def wk(df: pd.DataFrame) -> pd.Series:
        d = df[df["wc_id"] == wc_id].copy()
        d["date"] = pd.to_datetime(d["date"])
        d = d[d["date"] >= pd.Timestamp(as_of)]
        d["week"] = d["date"].dt.to_period("W-SUN").dt.start_time
        return d.groupby("week")[["regular_used", "setup_hours"]].sum().sum(axis=1)
    a, b = wk(base_load), wk(new_load)
    out = pd.DataFrame({"hours_in_force": a, "hours_with_new_standard": b}).fillna(0.0).head(weeks)
    out["hours_freed"] = out["hours_in_force"] - out["hours_with_new_standard"]
    return out.round(1).reset_index().rename(columns={"index": "week"})


def new_study_tables(data: Dataset, header: dict, cycles: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str]:
    """Add a study entered in the app.

    ``header``: product_family, seq, wc_id, kind, operator_id, observer, date, method, units_observed, rating_pct,
    allowance_pct, notes. ``cycles``: element_id (blank = new element), description, type, value_add, cycles (text of
    seconds; continuous readings when method is continuous), abnormal (text "cycle: reason; cycle: reason").
    Returns (time_studies, observations, work_elements, study_id).
    """
    from shopfloor.time_study import parse_cycles, snapback_from_continuous
    sid = _next_id(data.time_studies, "study_id", "TS")
    while sid in set(data.time_studies["study_id"]):
        sid = sid + "x"
    el, obs = data.work_elements.copy(), []
    fam, seq, wc, kind = header["product_family"], int(header["seq"]), header["wc_id"], header["kind"]
    have = el[(el["product_family"] == fam) & (el["seq"] == seq) & (el["wc_id"] == wc) & (el["kind"] == kind)]
    n_el = int(have["element_no"].max()) if len(have) else 0
    new_el = []
    for r in cycles.itertuples():
        secs = parse_cycles(str(r.cycles or ""))
        if header.get("method") == "continuous":
            secs = snapback_from_continuous(secs)
        if not secs:
            continue
        eid = str(r.element_id or "").strip()
        if not eid or eid not in set(el["element_id"]):
            n_el += 1
            eid = eid or f"EL-{wc}-{fam[:3].upper() or 'SU'}{seq}-{n_el:02d}"
            new_el.append(dict(element_id=eid, product_family=fam, seq=seq, wc_id=wc, kind=kind, element_no=n_el,
                               description=str(r.description or ""), type=str(r.type or "manual"),
                               value_add=str(r.value_add or "VA")))
        bad = {}
        for part in str(getattr(r, "abnormal", "") or "").split(";"):
            if ":" in part:
                k, why = part.split(":", 1)
                try:
                    bad[int(k.strip())] = why.strip()
                except ValueError:
                    pass
        for i, sec in enumerate(secs):
            obs.append(dict(study_id=sid, element_id=eid, cycle_no=i + 1, seconds=float(sec), abnormal=(i + 1) in bad,
                            abnormal_reason=bad.get(i + 1, "")))
    if not obs:
        raise ValueError("Enter the cycles of at least one element.")
    ts = normalize("time_studies", pd.concat([data.time_studies, pd.DataFrame([dict(header, study_id=sid, status="Open")])],
                                             ignore_index=True))
    ob = normalize("observations", pd.concat([data.observations, pd.DataFrame(obs)], ignore_index=True))
    if new_el:
        el = normalize("work_elements", pd.concat([el, pd.DataFrame(new_el)], ignore_index=True))
    return ts, ob, el, sid
