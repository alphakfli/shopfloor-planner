"""Sequence-dependent setups for a packaging plant: setup minutes = the sum of the elements that change between jobs.

The changeover matrix (table ``changeover_matrix``) gives minutes per element and work centre; an element a work
centre does not have (no print station, no die) is simply absent. Elements:

* ``same_sku``           the same SKU again (repeat run): only this
* ``size``               box size changes (feed, slotter, folder settings)
* ``flute``              flute changes within the same wall (B, C, E)
* ``wall``               single wall to double wall or back (counted instead of ``flute``)
* ``plate_per_station``  print plates change, per colour station the next job prints with
* ``ink_light_to_dark``  ink wash-up per new ink that replaces a lighter one (or goes onto a clean station)
* ``ink_dark_to_light``  ink wash-up per new ink that replaces a darker one (inks both jobs use stay on their station)
* ``die``                die change
* ``new_tooling``        first run of a new die or plate set (approval of the first good piece)

The scheduler plans capacity with each routing's average setup; this module counts the setups of an actual run order,
so the order of jobs on a machine can be compared (and improved by the sequencing levers).
"""

from __future__ import annotations

import pandas as pd

# minutes per element (illustrative, from the sheet plant spec); absent = not applicable on that work centre
DEFAULT_MATRIX = {
    "FFG-1": dict(same_sku=5, size=15, flute=10, wall=20, plate_per_station=10, ink_light_to_dark=8, ink_dark_to_light=20, new_tooling=30),
    "FFG-2": dict(same_sku=5, size=15, flute=10, wall=20, plate_per_station=10, ink_light_to_dark=8, ink_dark_to_light=20, new_tooling=30),
    "RDC-1": dict(same_sku=5, size=15, flute=10, wall=20, plate_per_station=12, ink_light_to_dark=8, ink_dark_to_light=20, die=25,
                  new_tooling=30),
    "FDC-1": dict(same_sku=5, size=10, flute=5, wall=10, die=30, new_tooling=30),
    "SFG-1": dict(same_sku=5, size=20, flute=10, wall=15),
}
# lightness order of the inks, light to dark (for wash-up direction)
INK_ORDER = ["White", "Yellow", "Sky blue", "Orange", "Green", "PMS custom", "Warm red", "Process blue", "Rubine red", "Brown",
             "Reflex blue", "Black"]


def matrix_frame(matrix: dict | None = None) -> pd.DataFrame:
    m = matrix or DEFAULT_MATRIX
    return pd.DataFrame([dict(wc_id=w, element=e, minutes=float(v)) for w, els in m.items() for e, v in els.items()])


def matrix_dict(df: pd.DataFrame) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for r in df.itertuples():
        out.setdefault(r.wc_id, {})[r.element] = float(r.minutes)
    return out


def _inks(spec: dict) -> list[str]:
    return [x.strip() for x in str(spec.get("inks", "") or "").split(",") if x.strip()]


def _dark(ink: str) -> int:
    return INK_ORDER.index(ink) if ink in INK_ORDER else len(INK_ORDER) // 2


def setup_breakdown(prev: dict | None, nxt: dict, wc_id: str, matrix: dict[str, dict[str, float]],
                    new_tooling: bool = False) -> dict[str, float]:
    """Minutes per element for changing from job ``prev`` to job ``nxt`` on ``wc_id`` (``prev`` None = a cold start)."""
    m = matrix.get(wc_id, {})
    out: dict[str, float] = {}

    def add(el: str, n: float = 1.0):
        if el in m and n > 0:
            out[el] = out.get(el, 0.0) + m[el] * n

    if prev is not None and prev.get("item_id") == nxt.get("item_id"):
        add("same_sku")
        return out
    size = lambda sp: (float(sp.get("length_in", 0)), float(sp.get("width_in", 0)), float(sp.get("depth_in", 0)))  # noqa: E731
    if prev is None or size(prev) != size(nxt):
        add("size")
    if prev is None or prev.get("wall") != nxt.get("wall"):
        add("wall")
    elif prev.get("flute") != nxt.get("flute"):
        add("flute")
    ni = _inks(nxt)
    if ni and (prev is None or prev.get("plate_id") != nxt.get("plate_id")):
        add("plate_per_station", len(ni))
    pi = _inks(prev) if prev is not None else []
    # stations that keep their ink need no wash-up; each new ink replaces a freed ink (lightest first) or a clean station
    freed = sorted([x for x in pi if x not in ni], key=_dark)
    for ink in sorted([x for x in ni if x not in pi], key=_dark):
        before = freed.pop(0) if freed else None
        if before is None or _dark(ink) >= _dark(before):
            add("ink_light_to_dark")
        else:
            add("ink_dark_to_light")
    if nxt.get("die_id") and (prev is None or prev.get("die_id") != nxt.get("die_id")):
        add("die")
    if new_tooling:
        add("new_tooling")
    return out


def setup_minutes(prev: dict | None, nxt: dict, wc_id: str, matrix: dict[str, dict[str, float]], new_tooling: bool = False) -> float:
    return round(sum(setup_breakdown(prev, nxt, wc_id, matrix, new_tooling).values()), 1)


def sequence_setups(item_ids: list[str], specs: pd.DataFrame, wc_id: str, matrix: dict[str, dict[str, float]],
                    start_after: str | None = None, new_tooling: set[str] | None = None) -> list[float]:
    """Setup minutes of each job when ``item_ids`` run in this order on ``wc_id`` (``start_after`` = the job before)."""
    sp = specs.set_index("item_id").to_dict("index")
    new_tooling = new_tooling or set()
    prev = dict(sp[start_after], item_id=start_after) if start_after in sp else None
    out = []
    for iid in item_ids:
        nxt = dict(sp.get(iid, {}), item_id=iid)
        out.append(setup_minutes(prev, nxt, wc_id, matrix, iid in new_tooling))
        prev = nxt
    return out
