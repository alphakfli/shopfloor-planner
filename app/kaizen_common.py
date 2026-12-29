"""Helpers shared by the Improve pages: table with readable headers, saving a company's tables, sending a standard for approval."""

from __future__ import annotations

import inspect

import pandas as pd
import streamlit as st

from shopfloor import standard_work as sw

W = {"width": "stretch"} if "width" in inspect.signature(st.button).parameters else {"use_container_width": True}
WD = {"width": "stretch"} if "width" in inspect.signature(st.dataframe).parameters else {"use_container_width": True}
WP = {"width": "stretch"} if "width" in inspect.signature(st.plotly_chart).parameters else {"use_container_width": True}

HEADERS = {
    "element_id": "Element", "description": "Description", "type": "Type", "value_add": "Value", "smed": "SMED",
    "cycles_valid": "Valid cycles", "cycles_abnormal": "Left out", "observed_sec": "Observed (s)", "rating_pct": "Rating %",
    "normal_sec": "Normal (s)", "allowance_pct": "Allowance %", "standard_sec": "Standard (s)", "cv_pct": "CV %",
    "cycles_needed": "Cycles needed", "cycles_more": "More to time", "enough_cycles": "Enough cycles", "cycle_no": "Cycle", "seconds": "Seconds",
    "abnormal_reason": "Reason", "step": "Routing step", "status": "Status", "version": "Version", "routing_sec": "Routing (s)",
    "crew": "Crew", "study_id": "Study", "effective_date": "Effective", "approved_by": "Approved by", "operation": "Operation",
    "station": "Station", "overridden": "Moved by hand", "elements": "Elements", "over_takt": "Over takt",
    "bottleneck": "Bottleneck", "idle_sec": "Idle (s)", "hours_paid": "Hours paid", "hours_on_standard": "Hours on standard",
    "earned_hours": "Earned hours", "efficiency_pct": "Efficiency %", "utilization_pct": "Utilization %", "wc_id": "Work centre",
    "shift": "Shift", "operator_id": "Operator", "name": "Name", "skill_level": "Skill", "trained": "Independent",
    "week": "Week", "hours_in_force": "Hours (plan in force)", "hours_with_new_standard": "Hours (new standard)",
    "hours_freed": "Hours freed", "predecessors": "After", "since": "Since", "standard_id": "Standard",
    "estimate_sec": "Estimate (s)", "diff_sec": "Difference (s)", "diff_pct": "Difference %", "people": "People",
    "work_sec": "Work (s)", "cycle_sec": "Station cycle (s)", "source": "Source", "recorded_at": "Recorded (UTC)",
}


def table(df: pd.DataFrame, **kw) -> None:
    if df is None or df.empty:
        st.caption("Nothing to show.")
        return
    num = df.select_dtypes("float").columns
    d = df.round(dict.fromkeys(num, 2)).rename(columns=HEADERS)   # full precision is kept in the data; screens round
    for c in d.columns:
        if pd.api.types.is_datetime64_any_dtype(d[c]):
            d[c] = d[c].dt.strftime("%Y-%m-%d").fillna("")
    st.dataframe(d, hide_index=True, **WD, **kw)


def save(store, dkey: str, **tables) -> None:
    for name, df in tables.items():
        store.save_table(dkey, name, df)


def fmt_sec(s: float) -> str:
    return f"{s / 60:.1f} min" if s >= 120 else f"{s:.2f} s"


def send_for_approval(d, sid: str, who: str, store, dkey: str, **extra_tables) -> int:
    """Propose a study's standard: a workbench draft someone else approves. The plan does not change until then."""
    row, act = sw.standard_action(d, sid)
    what = sw.step_label(row["product_family"], row["seq"], row["wc_id"], row["kind"])
    did = store.save_draft(dkey, f"Standard {row['standard_id']}: {what}", [act])
    store.propose_draft(did, who.strip())
    row.update(status="Proposed", proposed_by=who.strip(), draft_id=did)
    ts = d.time_studies.copy()
    ts.loc[(ts["study_id"] == sid) & (ts["status"] == "Open"), "status"] = "Submitted"
    save(store, dkey, standards=sw.add_standard(d.standards, row), time_studies=ts, **extra_tables)
    return did
