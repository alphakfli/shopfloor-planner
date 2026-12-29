"""Crew comparison: the same work grouped into stations in different ways, with one or more people at each station.

For one option (elements per station, people per station) and the standard time of each element:

* station cycle          = sum of standard times at the station / people at the station;
* line cycle             = the longest station cycle;
* units per hour         = 3,600 / line cycle;
* units per shift        = available seconds / line cycle, rounded down;
* units per labour hour  = units per hour / total people;
* balance efficiency     = total standard time / (total people x line cycle);
* labour cost per unit   = hourly rate x total people / units per hour;
* minimum people         = total standard time / takt, rounded up.

Dividing by people assumes they do the same work in parallel, so the planner confirms there is space and tooling for it.
A unit is one cycle of the study. Nothing is rounded here; screens round.
"""

from __future__ import annotations

import math

import pandas as pd

from shopfloor.line_balance import precedence_violations, theoretical_min_stations
from shopfloor.models import normalize

MAX_OPTIONS = 4
LETTERS = "ABCD"


def format_stations(stations: list[tuple[list[str], int]]) -> dict:
    """The table fields of a list of (elements, people) stations."""
    return dict(stations=len(stations), elements=" | ".join(", ".join(e) for e, _ in stations),
                people=" | ".join(str(int(p)) for _, p in stations))


def parse_stations(elements: str, people: str) -> list[tuple[list[str], int]]:
    els = [[e.strip() for e in part.split(",") if e.strip()] for part in str(elements).split("|")]
    ppl = [p.strip() for p in str(people).split("|")]
    if len(els) != len(ppl):
        raise ValueError(f"{len(els)} stations but people for {len(ppl)}.")
    try:
        return [(e, int(float(p))) for e, p in zip(els, ppl, strict=True)]
    except ValueError as exc:
        raise ValueError(f"People per station must be whole numbers ({people}).") from exc


def stations_from_assignment(station_of: dict[str, int], people_at: dict[int, int]) -> list[tuple[list[str], int]]:
    """Stations in order from element -> station number and station number -> people. Empty stations are dropped."""
    return [([e for e, s in station_of.items() if s == n], int(people_at.get(n, 1))) for n in sorted(set(station_of.values()))]


def problems(stations: list[tuple[list[str], int]], elements: list[str]) -> list[str]:
    """Why an option cannot be evaluated (empty list = fine)."""
    placed = [e for els, _ in stations for e in els]
    out = []
    missing = [e for e in elements if e not in placed]
    if missing:
        out.append(f"not on any station: {', '.join(missing)}")
    twice = sorted({e for e in placed if placed.count(e) > 1})
    if twice:
        out.append(f"on more than one station: {', '.join(twice)}")
    unknown = [e for e in placed if e not in elements]
    if unknown:
        out.append(f"not in the study: {', '.join(unknown)}")
    if any(not els for els, _ in stations):
        out.append("a station has no elements")
    if any(p < 1 for _, p in stations):
        out.append("every station needs at least 1 person")
    return out


def evaluate_option(stations: list[tuple[list[str], int]], seconds: dict[str, float], available_sec: float, demand: float,
                    labour_rate: float) -> dict:
    """Metrics of one option (see the module docstring). ``seconds``: standard time per element."""
    bad = problems(stations, list(seconds))
    if bad:
        raise ValueError("; ".join(bad) + ".")
    content = float(sum(seconds.values()))
    if content <= 0 or available_sec <= 0:
        raise ValueError("The elements need standard times and the shift needs available time.")
    rows = [dict(station=i + 1, elements=", ".join(els), people=p, work_sec=sum(seconds[e] for e in els),
                 cycle_sec=sum(seconds[e] for e in els) / p) for i, (els, p) in enumerate(stations)]
    line_cycle = max(r["cycle_sec"] for r in rows)
    people = sum(p for _, p in stations)
    per_hour = 3600.0 / line_cycle
    per_shift = math.floor(available_sec / line_cycle + 1e-9)
    st = pd.DataFrame(rows)
    st["bottleneck"] = st["cycle_sec"] >= line_cycle - 1e-9
    return dict(stations=len(stations), people=people, line_cycle_sec=line_cycle, units_per_hour=per_hour,
                units_per_shift=per_shift, units_per_labour_hour=per_hour / people,
                balance_efficiency_pct=content / (people * line_cycle) * 100.0, labour_cost_per_unit=labour_rate * people / per_hour,
                meets_demand=per_shift >= demand, work_content_sec=content, station_table=st)


def minimum_people(work_content_sec: float, takt_sec: float) -> int:
    return theoretical_min_stations(work_content_sec, takt_sec)


def order_warnings(stations: list[tuple[list[str], int]], elements: pd.DataFrame) -> list[str]:
    """Elements placed before something they depend on (``elements``: element_id, predecessors)."""
    at = {e: i + 1 for i, (els, _) in enumerate(stations) for e in els}
    el = elements[elements["element_id"].isin(at)].copy()
    el["station"] = el["element_id"].map(at)
    return precedence_violations(el)


# ---- the crew_options table
def options_for(crew_options: pd.DataFrame, line_id: str) -> pd.DataFrame:
    return crew_options[crew_options["line_id"] == line_id].sort_values("option_id").reset_index(drop=True)


def chosen_option(crew_options: pd.DataFrame, line_id: str) -> pd.Series | None:
    o = options_for(crew_options, line_id)
    o = o[o["chosen"]]
    return None if o.empty else o.iloc[0]


def save_options(crew_options: pd.DataFrame, line_id: str, options: list[dict], chosen: str = "") -> pd.DataFrame:
    """Replace a line's options. ``options``: name, stations (list of (elements, people)), labour_rate; ids follow A-D."""
    if not 1 <= len(options) <= MAX_OPTIONS:
        raise ValueError(f"Compare 1 to {MAX_OPTIONS} options.")
    rows = []
    for k, o in enumerate(options):
        oid = f"{line_id}-{LETTERS[k]}"
        rows.append(dict(option_id=oid, line_id=line_id, name=str(o["name"]).strip() or f"Option {LETTERS[k]}",
                         labour_rate=float(o["labour_rate"]), chosen=oid == chosen, **format_stations(o["stations"])))
    keep = crew_options[crew_options["line_id"] != line_id]
    new = pd.DataFrame(rows)
    return normalize("crew_options", new if keep.empty else pd.concat([keep, new], ignore_index=True))


def clear_choice(crew_options: pd.DataFrame, line_id: str) -> pd.DataFrame:
    out = crew_options.copy()
    out.loc[out["line_id"] == line_id, "chosen"] = False
    return out
