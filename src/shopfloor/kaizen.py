"""Kaizen events on an A3: KPI from shop-floor data, root cause, countermeasures, results, sustain and the portfolio.

* **Current state** is pulled from the data, not typed: the last 8 weeks of the linked KPI (as many weeks as the data
  holds), the downtime or defect Pareto of the work centre, the operator loading chart when the event has a line, and
  FlowLine's material status for the open orders that run on the work centre (the apps exchange material files only,
  so there is no value stream data).
* **KPIs** (``kaizen_events.kpi``): ``setup_min`` (mean setup minutes per run, job log), ``downtime_min`` (downtime
  minutes, shift log; ``kpi_filter`` = a reason), ``defects`` (quality events; ``kpi_filter`` = a defect type),
  ``waste_pct`` (waste pieces / pieces, job log) and ``labour_eff`` (labour efficiency %, labour log). Lower is better
  except for ``labour_eff``.
* **Countermeasures** are rows of the existing countermeasure log with ``event_id`` set, so the SQDCC board tracks them.
* **Sustain**: checks at 30, 60 and 90 days after the event. A check that slips back more than half of the improvement
  (from target towards baseline) reopens the event (status Running).
* **Savings** = KPI improvement x ``annual_volume`` x ``savings_rate`` (hours saved x labour rate, or waste reduced x
  material cost).
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from shopfloor.models import Dataset, normalize

KPI_LABELS = {
    "setup_min": "Setup minutes per run",
    "downtime_min": "Downtime minutes per week",
    "defects": "Defects per week",
    "waste_pct": "Waste % of pieces",
    "labour_eff": "Labour efficiency %",
}
HIGHER_IS_BETTER = {"labour_eff"}
EVENT_TYPES = ["Setup reduction (SMED)", "5S", "Waste walk", "Line rebalance", "Quality problem solving"]
STATUSES = ["Planned", "Running", "Sustain", "Closed"]
FISHBONE = ["man", "machine", "method", "material", "measurement", "environment"]
SUSTAIN_DAYS = (30, 60, 90)


def _week(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s).dt.to_period("W-SUN").dt.start_time


def kpi_weekly(data: Dataset, kpi: str, wc_id: str, kpi_filter: str = "") -> pd.DataFrame:
    """The KPI per week on a work centre: columns week, value."""
    if kpi == "setup_min" or kpi == "waste_pct":
        j = data.job_log[data.job_log["wc_id"] == wc_id].copy()
        if j.empty:
            return pd.DataFrame(columns=["week", "value"])
        j["week"] = _week(j["start"].str.slice(0, 10))
        if kpi == "setup_min":
            g = j.groupby("week")["setup_min"].mean()
        else:
            s = j.groupby("week")[["good_pcs", "waste_pcs"]].sum()
            g = s["waste_pcs"] / (s["good_pcs"] + s["waste_pcs"]).where(lambda x: x > 0) * 100
    elif kpi == "downtime_min":
        sl = data.shift_log[(data.shift_log["wc_id"] == wc_id) & (data.shift_log["downtime_min"] > 0)].copy()
        if kpi_filter:
            sl = sl[sl["downtime_reason"] == kpi_filter]
        if sl.empty:
            return pd.DataFrame(columns=["week", "value"])
        sl["week"] = _week(sl["date"])
        g = sl.groupby("week")["downtime_min"].sum()
        g = g.reindex(_weeks_of(data.shift_log[data.shift_log["wc_id"] == wc_id]["date"]), fill_value=0.0)
    elif kpi == "defects":
        q = data.quality_events[data.quality_events["wc_id"] == wc_id].copy()
        if kpi_filter:
            q = q[q["defect_type"] == kpi_filter]
        if q.empty:
            return pd.DataFrame(columns=["week", "value"])
        q["week"] = _week(q["date"])
        g = q.groupby("week").size().astype(float)
        g = g.reindex(_weeks_of(data.shift_log["date"]), fill_value=0.0)
    elif kpi == "labour_eff":
        from shopfloor.standard_work import labour_performance, labour_summary
        perf = labour_performance(data)
        perf = perf[perf["wc_id"] == wc_id]
        if perf.empty:
            return pd.DataFrame(columns=["week", "value"])
        g = labour_summary(perf, ["week"]).set_index("week")["efficiency_pct"]
    else:
        return pd.DataFrame(columns=["week", "value"])
    out = g.rename("value").reset_index()
    out.columns = ["week", "value"]
    return out.dropna().sort_values("week").reset_index(drop=True)


def _weeks_of(dates: pd.Series) -> pd.DatetimeIndex:
    w = _week(dates.dropna())
    if w.empty:
        return pd.DatetimeIndex([])
    return pd.date_range(w.min(), w.max(), freq="7D")


def current_state_kpi(data: Dataset, ev: pd.Series, weeks: int = 8) -> pd.DataFrame:
    """The last ``weeks`` weeks of the KPI before the event started (fewer if the data holds fewer)."""
    k = kpi_weekly(data, ev["kpi"], ev["area"], ev["kpi_filter"])
    start = pd.Timestamp(ev["start_date"]) if pd.notna(ev["start_date"]) else pd.Timestamp(data.settings.as_of_date)
    return k[k["week"] < start].tail(weeks).reset_index(drop=True)


def before_after(data: Dataset, ev: pd.Series) -> dict:
    """KPI average in the weeks before the event and after it ended (from the data), plus the A3's own figures."""
    k = kpi_weekly(data, ev["kpi"], ev["area"], ev["kpi_filter"])
    start, end = pd.Timestamp(ev["start_date"]), pd.Timestamp(ev["end_date"])
    before = k[k["week"] < start].tail(8)
    after = k[k["week"] > end]
    return dict(series=k, before_avg=round(float(before["value"].mean()), 2) if len(before) else None,
                after_avg=round(float(after["value"].mean()), 2) if len(after) else None,
                weeks_after=int(len(after)))


def pareto(data: Dataset, wc_id: str, kind: str = "downtime", weeks: int = 8) -> pd.DataFrame:
    """Downtime minutes by reason (shift log) or defect events by type (quality events), largest first, cumulative %."""
    since = pd.Timestamp(data.settings.as_of_date) - pd.Timedelta(weeks=weeks)
    if kind == "downtime":
        sl = data.shift_log[(data.shift_log["wc_id"] == wc_id) & (data.shift_log["downtime_min"] > 0)]
        sl = sl[pd.to_datetime(sl["date"]) >= since]
        g = sl.groupby("downtime_reason")["downtime_min"].sum()
    else:
        q = data.quality_events[(data.quality_events["wc_id"] == wc_id) & (data.quality_events["defect_type"] != "")]
        q = q[pd.to_datetime(q["date"]) >= since]
        g = q.groupby("defect_type").size().astype(float)
    g = g[g.index != ""].sort_values(ascending=False)
    out = g.rename("value").reset_index()
    out.columns = ["cause", "value"]
    out["cum_pct"] = (out["value"].cumsum() / out["value"].sum() * 100).round(1) if len(out) else []
    return out


def material_state(data: Dataset, wc_id: str) -> pd.DataFrame:
    """FlowLine material status of the open orders whose routing runs on the work centre."""
    fams = set(data.routings.loc[data.routings["wc_id"] == wc_id, "product_family"])
    o = data.orders[data.orders["product_family"].isin(fams) & (data.orders["status"] != "Completed")]
    ms = data.material_status
    if ms.empty or o.empty:
        return pd.DataFrame(columns=["ctb_status", "orders"])
    m = ms[ms["order_id"].isin(o["order_id"])]
    return m.groupby("ctb_status").size().rename("orders").reset_index()


def smed_split(data: Dataset, study_before: str, study_after: str) -> pd.DataFrame:
    """Setup elements of the old and new method with internal / external minutes (standard times)."""
    from shopfloor.standard_work import study_result
    rows = []
    el = data.work_elements.set_index("element_id")
    for label, sid in (("Before", study_before), ("After", study_after)):
        if not sid or sid not in set(data.time_studies["study_id"]):
            continue
        res = study_result(data, sid)
        for r in res["elements"].itertuples():
            rows.append(dict(method=label, element_id=r.element_id, description=r.description,
                             smed=el["smed"].get(r.element_id, "internal") or "internal", minutes=round(r.standard_sec / 60, 1)))
        s = data.time_studies.set_index("study_id").loc[sid]
        timed = set(res["elements"]["element_id"])
        ext = data.work_elements[(data.work_elements["wc_id"] == s["wc_id"]) & (data.work_elements["kind"] == "setup")
                                 & (data.work_elements["smed"] == "external") & ~data.work_elements["element_id"].isin(timed)]
        if label == "After":
            for r in ext.itertuples():
                rows.append(dict(method=label, element_id=r.element_id, description=r.description, smed="external", minutes=0.0))
    return pd.DataFrame(rows, columns=["method", "element_id", "description", "smed", "minutes"])


def _better(kpi: str, a: float, b: float) -> float:
    """Improvement from a to b (positive = better)."""
    return (b - a) if kpi in HIGHER_IS_BETTER else (a - b)


def savings(ev: pd.Series) -> float:
    if not float(ev["achieved"]):
        return 0.0
    gain = _better(str(ev["kpi"]), float(ev["baseline"]), float(ev["achieved"]))
    return round(max(0.0, gain) * float(ev["annual_volume"]) * float(ev["savings_rate"]), 0)


def sustain_status(ev: pd.Series, as_of: date) -> dict:
    """Which 30/60/90-day checks are due or done, and whether one slipped back (the event then reopens)."""
    end = pd.Timestamp(ev["end_date"]) if pd.notna(ev["end_date"]) else None
    base, tgt, kpi = float(ev["baseline"]), float(ev["target"]), str(ev["kpi"])
    gap = abs(base - tgt)
    checks, slipped = [], False
    for d in SUSTAIN_DAYS:
        due = (end + pd.Timedelta(days=d)).date() if end is not None else None
        val = float(ev[f"sustain_{d}"])
        state = "Done" if val else ("Due" if due and due <= as_of else "Not yet")
        bad = bool(val) and _better(kpi, tgt, val) < -0.5 * gap
        slipped = slipped or bad
        checks.append(dict(check=f"{d} days", due=due, value=val or None, state=state, slipped=bad))
    return dict(checks=pd.DataFrame(checks), slipped=slipped)


def apply_sustain(events: pd.DataFrame, as_of: date) -> tuple[pd.DataFrame, list[str]]:
    """Reopen events whose sustain check slipped back; close events whose 90-day check held."""
    ev, notes = events.copy(), []
    for i in ev.index:
        if ev.at[i, "status"] not in ("Sustain", "Closed"):
            continue
        s = sustain_status(ev.loc[i], as_of)
        if s["slipped"]:
            ev.at[i, "status"] = "Running"
            notes.append(f"{ev.at[i, 'event_id']} reopened: the KPI slipped back at a sustain check.")
        elif float(ev.at[i, "sustain_90"]) and ev.at[i, "status"] == "Sustain":
            ev.at[i, "status"] = "Closed"
            notes.append(f"{ev.at[i, 'event_id']} closed: the 90-day check held.")
    return ev, notes


def portfolio(data: Dataset, events: pd.DataFrame | None = None) -> pd.DataFrame:
    ev = data.kaizen_events if events is None else events
    if ev.empty:
        return pd.DataFrame(columns=["event_id", "title", "event_type", "area", "status", "leader", "kpi", "baseline", "target",
                                     "achieved", "annual_savings", "countermeasures_open"])
    cm = data.countermeasures
    out = ev[["event_id", "title", "event_type", "area", "status", "leader", "kpi", "kpi_unit", "baseline", "target", "achieved",
              "target_date"]].copy()
    out["kpi"] = out["kpi"].map(KPI_LABELS).fillna(out["kpi"])
    out["achieved"] = out["achieved"].where(out["achieved"] != 0)
    out["annual_savings"] = [savings(r) for _, r in ev.iterrows()]
    out["countermeasures_open"] = out["event_id"].map(lambda e: int(((cm["event_id"] == e) & (cm["status"] != "Done")).sum()))
    return out


def event_countermeasures(data: Dataset, event_id: str) -> pd.DataFrame:
    return data.countermeasures[data.countermeasures["event_id"] == event_id]


def add_countermeasures(cm_log: pd.DataFrame, ev: pd.Series, rows: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Write an event's countermeasures into the countermeasure log: existing ``cm_id`` rows are updated, new ones added."""
    log = cm_log.copy()
    nums = pd.to_numeric(log["cm_id"].astype(str).str.extract(r"(\d+)$")[0], errors="coerce").dropna()
    n = int(nums.max()) if len(nums) else 0
    keep = []
    for r in rows.itertuples():
        if not str(getattr(r, "countermeasure", "") or "").strip():
            continue
        cid = str(getattr(r, "cm_id", "") or "").strip()
        rec = dict(date=pd.Timestamp(as_of), tier=_tier(ev), wc_id=ev["area"], issue=ev["title"],
                   root_cause=str(getattr(r, "root_cause", "") or ""), countermeasure=str(r.countermeasure),
                   owner=str(getattr(r, "owner", "") or ev["leader"]), due_date=getattr(r, "due_date", None),
                   status=str(getattr(r, "status", "") or "Open"), event_id=ev["event_id"],
                   expected_effect=str(getattr(r, "expected_effect", "") or ""))
        if cid and cid in set(log["cm_id"]):
            i = log.index[log["cm_id"] == cid][0]
            for k, v in rec.items():
                if k != "date":
                    log.at[i, k] = v
            keep.append(cid)
        else:
            n += 1
            cid = f"CM-{n:02d}"
            log = pd.concat([log, pd.DataFrame([dict(rec, cm_id=cid)])], ignore_index=True)
            keep.append(cid)
    return normalize("countermeasures", log)


def _tier(ev: pd.Series) -> str:
    t = str(ev["event_type"])
    if "Quality" in t or ev["kpi"] in ("defects", "waste_pct"):
        return "Quality"
    if "5S" in t:
        return "Safety"
    return "Cost" if ev["kpi"] in ("labour_eff", "setup_min") else "Delivery"


def new_event_id(events: pd.DataFrame) -> str:
    nums = pd.to_numeric(events["event_id"].astype(str).str.extract(r"(\d+)$")[0], errors="coerce").dropna()
    return f"KZ-{int(nums.max()) + 1 if len(nums) else 1:02d}"


def upsert(df: pd.DataFrame, table: str, key: str, row: dict) -> pd.DataFrame:
    out = df[df[key] != row[key]] if len(df) else df
    new = pd.DataFrame([row])
    return normalize(table, new if out.empty else pd.concat([out, new], ignore_index=True))


def sustain_due(events: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Sustain checks due by ``as_of`` and not yet recorded (for the Alerts & actions list)."""
    rows = []
    for _, ev in events[events["status"] == "Sustain"].iterrows():
        for c in sustain_status(ev, as_of)["checks"].itertuples():
            if c.state == "Due":
                rows.append(dict(event_id=ev["event_id"], title=ev["title"], check=c.check, due=c.due, leader=ev["leader"]))
    return pd.DataFrame(rows, columns=["event_id", "title", "check", "due", "leader"])

