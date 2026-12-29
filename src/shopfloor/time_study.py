"""Time study maths: from timed cycles to a standard time.

For each work element of a routing step:

* observed time  = mean of the valid cycles (cycles flagged abnormal are left out and listed with their reason);
* normal time    = observed time x rating / 100 (100% = normal pace, 110% = faster than normal);
* standard time  = normal time x (1 + allowance % / 100);
* sample size    = cycles needed for +/-5% accuracy at 95% confidence, n = (1.96 s / (0.05 x mean))^2, with s the
  sample standard deviation of the valid cycles. At least 10 cycles are timed per element (abnormal ones included).

Results carry full precision; screens and documents round them.

The standard time of a routing step is the sum of its elements' standard times. Functions here take plain numbers and
data frames, so they do not depend on how a routing step is keyed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

# default allowances, % of normal time (editable per work centre)
DEFAULT_ALLOWANCES = {"personal": 5.0, "fatigue": 4.0, "delay": 3.0}
MIN_CYCLES = 10
Z_95 = 1.96
ACCURACY = 0.05
SOURCES = ("stopwatch", "typed", "pasted")
ABNORMAL_REASONS = ("dropped part", "machine stop", "material shortage", "other")


def default_allowance_pct() -> float:
    return float(sum(DEFAULT_ALLOWANCES.values()))


def required_cycles(cycles: list[float] | pd.Series, z: float = Z_95, accuracy: float = ACCURACY) -> int:
    """Cycles needed for +/-accuracy at the given confidence, from the spread of the cycles timed so far."""
    s = pd.Series(cycles, dtype=float).dropna()
    if len(s) < 2 or s.mean() <= 0:
        return MIN_CYCLES
    n = (z * s.std(ddof=1) / (accuracy * s.mean())) ** 2
    return max(1, math.ceil(round(n, 9)))


def more_cycles(valid: int, timed: int, needed: int) -> int:
    """Cycles still to time: enough valid ones for the accuracy, and at least 10 timed in all."""
    return max(int(needed) - int(valid), MIN_CYCLES - int(timed), 0)


def parse_map(text: str) -> dict[str, float]:
    """Per-element numbers kept in one text field, such as "E2=95; E3=105"."""
    out: dict[str, float] = {}
    for part in str(text or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            try:
                out[k.strip()] = float(v)
            except ValueError:
                continue
    return out


def format_map(values: dict[str, float]) -> str:
    return "; ".join(f"{k}={float(v):.10g}" for k, v in values.items())


@dataclass
class ElementResult:
    element_id: str
    cycles_valid: int
    cycles_abnormal: int
    observed_sec: float
    rating_pct: float
    normal_sec: float
    allowance_pct: float
    standard_sec: float
    cv_pct: float
    cycles_needed: int
    abnormal: list[tuple[int, float, str]] = field(default_factory=list)   # (cycle_no, seconds, reason)

    @property
    def cycles_more(self) -> int:
        return more_cycles(self.cycles_valid, self.cycles_valid + self.cycles_abnormal, self.cycles_needed)

    @property
    def enough_cycles(self) -> bool:
        return self.cycles_more == 0


def element_standard(element_id: str, obs: pd.DataFrame, rating_pct: float = 100.0,
                     allowance_pct: float | None = None) -> ElementResult:
    """``obs`` holds one element's cycles: columns cycle_no, seconds, abnormal (bool), abnormal_reason."""
    allowance = default_allowance_pct() if allowance_pct is None else float(allowance_pct)
    o = obs.copy()
    if "abnormal" not in o.columns:
        o["abnormal"] = False
    if "abnormal_reason" not in o.columns:
        o["abnormal_reason"] = ""
    o["abnormal"] = o["abnormal"].fillna(False).astype(bool)
    valid = o.loc[~o["abnormal"], "seconds"].astype(float)
    bad = o[o["abnormal"]]
    observed = float(valid.mean()) if len(valid) else 0.0
    normal = observed * float(rating_pct) / 100.0
    standard = normal * (1.0 + allowance / 100.0)
    cv = float(valid.std(ddof=1) / valid.mean() * 100.0) if len(valid) >= 2 and observed > 0 else 0.0
    return ElementResult(
        element_id=element_id, cycles_valid=int(len(valid)), cycles_abnormal=int(len(bad)), observed_sec=observed,
        rating_pct=float(rating_pct), normal_sec=normal, allowance_pct=allowance, standard_sec=standard, cv_pct=cv,
        cycles_needed=required_cycles(valid),
        abnormal=[(int(r.cycle_no), float(r.seconds), str(r.abnormal_reason)) for r in bad.itertuples()],
    )


def study_summary(observations: pd.DataFrame, ratings: dict[str, float] | None = None,
                  allowance_pct: float | None = None) -> pd.DataFrame:
    """One row per element of a study: observed, normal and standard seconds, cycle counts and the sample-size check.

    ``observations``: element_id, cycle_no, seconds, abnormal, abnormal_reason. ``ratings``: element_id -> rating %
    (missing elements are rated 100%).
    """
    rows = []
    for eid, g in observations.groupby("element_id", sort=False):
        r = element_standard(str(eid), g, (ratings or {}).get(str(eid), 100.0), allowance_pct)
        rows.append(dict(element_id=r.element_id, cycles_valid=r.cycles_valid, cycles_abnormal=r.cycles_abnormal,
                         observed_sec=r.observed_sec, rating_pct=r.rating_pct, normal_sec=r.normal_sec,
                         allowance_pct=r.allowance_pct, standard_sec=r.standard_sec, cv_pct=r.cv_pct,
                         cycles_needed=r.cycles_needed, cycles_more=r.cycles_more, enough_cycles=r.enough_cycles))
    return pd.DataFrame(rows, columns=["element_id", "cycles_valid", "cycles_abnormal", "observed_sec", "rating_pct",
                                       "normal_sec", "allowance_pct", "standard_sec", "cv_pct", "cycles_needed",
                                       "cycles_more", "enough_cycles"])


def abnormal_cycles(observations: pd.DataFrame) -> pd.DataFrame:
    """The cycles left out of a study, with their reasons."""
    o = observations.copy()
    o["abnormal"] = o.get("abnormal", False)
    o["abnormal"] = o["abnormal"].fillna(False).astype(bool)
    cols = [c for c in ("element_id", "cycle_no", "seconds", "abnormal_reason") if c in o.columns]
    return o.loc[o["abnormal"], cols].reset_index(drop=True)


def parse_cycles(text: str) -> list[float]:
    """Cycles pasted from a stopwatch sheet: numbers separated by spaces, commas, tabs or new lines."""
    out = []
    for tok in text.replace(",", " ").replace(";", " ").split():
        try:
            out.append(float(tok))
        except ValueError:
            continue
    return out


def snapback_from_continuous(readings: list[float]) -> list[float]:
    """Continuous timing gives cumulative readings; the cycles are the differences between them."""
    prev, out = 0.0, []
    for r in readings:
        out.append(round(float(r) - prev, 3))
        prev = float(r)
    return out


# ---- labour standards
def std_labour_hours_per_unit(standard_sec: float, crew_size: float) -> float:
    return float(standard_sec) * float(crew_size) / 3600.0


def earned_hours(good_units: float, labour_hours_per_unit: float) -> float:
    return float(good_units) * float(labour_hours_per_unit)


def efficiency_pct(earned: float, actual: float) -> float:
    return float(earned) / float(actual) * 100.0 if actual else 0.0


def utilization_pct(hours_on_standard: float, hours_paid: float) -> float:
    return float(hours_on_standard) / float(hours_paid) * 100.0 if hours_paid else 0.0
