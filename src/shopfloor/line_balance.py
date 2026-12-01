"""Takt time and line balancing.

* takt time (s)        = available working seconds per shift / customer demand per shift;
* theoretical minimum  = ceil(total work content / takt);
* assignment           = open a station, then repeatedly add the largest element whose predecessors are all placed and
                         that still fits under takt (largest candidate rule); open the next station when none fits;
* balance efficiency   = total work content / (stations x takt); balance delay = 1 - efficiency.

A planner may move an element to another station by hand; a station loaded beyond takt is then flagged, and so is every
override. An element longer than takt on its own cannot be balanced and gets a station of its own, flagged.
"""

from __future__ import annotations

import math

import pandas as pd


def takt_seconds(available_min_per_shift: float, demand_per_shift: float) -> float:
    if demand_per_shift <= 0:
        return 0.0
    return float(available_min_per_shift) * 60.0 / float(demand_per_shift)


def theoretical_min_stations(work_content_sec: float, takt_sec: float) -> int:
    if takt_sec <= 0:
        return 0
    return max(1, math.ceil(round(work_content_sec / takt_sec, 9)))


def _preds(v) -> list[str]:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return []
    return [p.strip() for p in str(v).replace(";", ",").split(",") if p.strip()]


def assign_stations(elements: pd.DataFrame, takt_sec: float) -> pd.DataFrame:
    """Largest-candidate assignment in precedence order.

    ``elements``: element_id, seconds, predecessors (comma separated element ids; blank = none). Returns the elements
    with a ``station`` number (1, 2, ...).
    """
    el = elements.copy()
    secs = dict(zip(el["element_id"].astype(str), el["seconds"].astype(float), strict=False))
    preds = {str(r.element_id): [p for p in _preds(getattr(r, "predecessors", "")) if p in secs] for r in el.itertuples()}
    order = {e: i for i, e in enumerate(secs)}
    placed: dict[str, int] = {}
    station, load = 1, 0.0
    while len(placed) < len(secs):
        ready = [e for e in secs if e not in placed and all(p in placed for p in preds[e])]
        if not ready:   # a precedence loop: place the rest in listed order
            ready = [e for e in secs if e not in placed]
        fits = [e for e in ready if load + secs[e] <= takt_sec + 1e-9]
        if fits:
            pick = max(fits, key=lambda e: (secs[e], -order[e]))
            placed[pick] = station
            load += secs[pick]
            continue
        if load == 0.0:   # longer than takt on its own: a station of its own
            pick = max(ready, key=lambda e: (secs[e], -order[e]))
            placed[pick] = station
            station, load = station + 1, 0.0
            continue
        station, load = station + 1, 0.0
    el["station"] = el["element_id"].astype(str).map(placed).astype(int)
    return el


def station_loads(assigned: pd.DataFrame, takt_sec: float, overrides: dict[str, int] | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Apply manual overrides (element_id -> station) and summarise each station.

    Returns (elements with ``station`` and ``overridden``, stations with seconds, over_takt flag and bottleneck flag).
    """
    el = assigned.copy()
    el["overridden"] = False
    for eid, stn in (overrides or {}).items():
        m = el["element_id"].astype(str) == str(eid)
        if m.any() and int(el.loc[m, "station"].iloc[0]) != int(stn):
            el.loc[m, "station"] = int(stn)
            el.loc[m, "overridden"] = True
    st = el.groupby("station", as_index=False).agg(seconds=("seconds", "sum"), elements=("element_id", "count"),
                                                   overrides=("overridden", "sum"))
    st["over_takt"] = st["seconds"] > takt_sec + 1e-9
    st["bottleneck"] = st["seconds"] == st["seconds"].max()
    st["idle_sec"] = (takt_sec - st["seconds"]).clip(lower=0.0)
    return el, st


def balance_metrics(stations: pd.DataFrame, takt_sec: float) -> dict:
    n = int(len(stations))
    content = float(stations["seconds"].sum())
    eff = content / (n * takt_sec) if n and takt_sec > 0 else 0.0
    return dict(stations=n, work_content_sec=round(content, 2), takt_sec=round(takt_sec, 2),
                theoretical_min=theoretical_min_stations(content, takt_sec),
                efficiency_pct=round(eff * 100.0, 1), balance_delay_pct=round((1.0 - eff) * 100.0, 1),
                bottleneck_sec=round(float(stations["seconds"].max()) if n else 0.0, 2),
                over_takt=int(stations["over_takt"].sum()) if n else 0)


def precedence_violations(elements: pd.DataFrame) -> list[str]:
    """Elements placed on an earlier station than one of their predecessors (possible after manual overrides)."""
    stn = dict(zip(elements["element_id"].astype(str), elements["station"].astype(int), strict=False))
    out = []
    for r in elements.itertuples():
        for p in _preds(getattr(r, "predecessors", "")):
            if p in stn and stn[p] > stn[str(r.element_id)]:
                out.append(f"{r.element_id} is before its predecessor {p}")
    return out
