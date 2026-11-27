"""Exchange with FlowLine Materials Planner.

FlowLine owns material. Its ``material_status.csv`` (one row per project) gives the date every part is available, the
clear-to-build status, the gating part and the kit lines short. When that table is loaded, ShopFloor Planner uses it as
the release gate for those orders instead of its own MRP, so both apps give the same answer. Orders FlowLine does not
list keep ShopFloor Planner's own MRP.

ShopFloor Planner owns capacity. ``production_schedule.csv`` (one row per order) sends back the scheduled start and
finish, so FlowLine's need dates and PO messages follow the finite-capacity plan.

The key in both files is ``order_id`` here = ``project_id`` in FlowLine: use one job number in both apps.
"""

from __future__ import annotations

from dataclasses import replace

import pandas as pd

from shopfloor.bom_mrp import MRPResult
from shopfloor.models import COMPLETED_STATUS, Dataset, Settings

CTB_MAP = {  # FlowLine clear-to-build status -> ShopFloor Planner release status
    "clear to build": "Ready now",
    "clear by start": "Ready by release",
    "at risk": "Material delay",
    "late": "Material delay",
    "in build": "In progress",
}

PRODUCTION_SCHEDULE_COLUMNS = ["project_id", "scheduled_start", "scheduled_finish", "schedule_status", "bottleneck",
                               "plan_version", "as_of_date"]


def apply_material_status(mrp: MRPResult, data: Dataset, s: Settings) -> tuple[MRPResult, dict]:
    """Replace the release gate of every order FlowLine lists with FlowLine's material-ready date."""
    ms = data.material_status
    info: dict = dict(matched=0, unknown=[], flowline_as_of=None)
    if ms is None or ms.empty or mrp.order_readiness.empty:
        rd = mrp.order_readiness.copy()
        if not rd.empty:
            rd["material_source"] = "ShopFloor MRP"
        return replace(mrp, order_readiness=rd), info
    asof = ms["as_of_date"].dropna()
    info["flowline_as_of"] = asof.max().date() if len(asof) else None
    fl = ms.drop_duplicates("order_id", keep="last").set_index("order_id")
    orders = data.orders.set_index("order_id")
    rd = mrp.order_readiness.copy()
    rd["material_source"] = "ShopFloor MRP"
    covered: set[str] = set()
    for i, row in rd.iterrows():
        oid = row["order_id"]
        if oid not in fl.index or row.get("status") == COMPLETED_STATUS:
            continue
        f = fl.loc[oid]
        mat = pd.Timestamp(f["material_ready_date"]).date() if pd.notna(f["material_ready_date"]) else s.as_of_date
        gate = max(s.as_of_date, mat)
        o = orders.loc[oid] if oid in orders.index else None
        design_hold = o is not None and not bool(o["design_approved"])
        if design_hold and pd.notna(o["design_ready_date"]):
            gate = max(gate, pd.Timestamp(o["design_ready_date"]).date())
        st = CTB_MAP.get(str(f["ctb_status"]).strip().lower(), "Material delay" if mat > s.as_of_date else "Ready now")
        if design_hold:
            st = "Design hold"
        if row.get("status") == "In progress":
            st = "In progress"
        part = str(f["gating_part"]).strip()
        rd.at[i, "material_ready_date"] = pd.Timestamp(mat)
        rd.at[i, "release_gate_date"] = pd.Timestamp(gate)
        rd.at[i, "ctb_status"] = st
        rd.at[i, "gating_factor"] = (f"FlowLine: {part} ({mat.isoformat()})" if part and mat > s.as_of_date
                                     else "FlowLine: material ready")
        rd.at[i, "shortage_lines"] = int(f["kit_lines_short"])
        rd.at[i, "material_source"] = "FlowLine"
        covered.add(oid)
    info["matched"] = len(covered)
    info["unknown"] = sorted(set(fl.index) - set(data.orders["order_id"]))
    # FlowLine's date covers every part of the job: replace ShopFloor's own per-step gates for those orders with one gate
    # on every step (seq 0 = from the first operation), and drop this app's own shortages for them
    gates = {k: v for k, v in mrp.step_material_gates.items() if k[0] not in covered}
    for oid in covered:
        gates[(oid, 0)] = pd.Timestamp(rd.loc[rd["order_id"] == oid, "release_gate_date"].iloc[0]).date()
    sub = mrp.sub_work_orders.copy()
    if not sub.empty:
        for i, w in sub.iterrows():
            if w["order_id"] in covered:
                sub.at[i, "material_ready_date"] = rd.loc[rd["order_id"] == w["order_id"], "release_gate_date"].iloc[0]
    short = mrp.shortages
    if not short.empty and "order_id" in short.columns:
        short = short[~short["order_id"].isin(covered)]
    return replace(mrp, order_readiness=rd, step_material_gates=gates, sub_work_orders=sub, shortages=short), info


def production_schedule(plan, plan_version: str = "") -> pd.DataFrame:
    """One row per open order with its scheduled start and finish, for FlowLine (keyed by project_id)."""
    o = plan.schedule.orders
    if o is None or o.empty:
        return pd.DataFrame(columns=PRODUCTION_SCHEDULE_COLUMNS)
    o = o[o["status"] != COMPLETED_STATUS].copy()
    # material that arrives after this app's horizon is not a capacity problem: send no dates, status "After horizon"
    h_end = pd.Timestamp(plan.settings.as_of_date) + pd.Timedelta(weeks=max(1, int(plan.settings.horizon_weeks)))
    after = pd.to_datetime(o["release_gate_date"]) >= h_end
    o.loc[after, ["scheduled_start", "scheduled_finish"]] = pd.NaT
    o.loc[after, "schedule_status"] = "After horizon"
    bn = o["bottleneck_wc"].astype(str).replace({"None": "", "nan": ""}) if "bottleneck_wc" in o.columns else ""
    out = pd.DataFrame({
        "project_id": o["order_id"],
        "scheduled_start": pd.to_datetime(o["scheduled_start"]),
        "scheduled_finish": pd.to_datetime(o["scheduled_finish"]),
        "schedule_status": o["schedule_status"].astype(str).str.replace(r"\s*\(.*\)$", "", regex=True),
        "bottleneck": bn,
        "plan_version": plan_version,
        "as_of_date": pd.Timestamp(plan.settings.as_of_date),
    })
    return out[PRODUCTION_SCHEDULE_COLUMNS].reset_index(drop=True)


def production_schedule_csv(plan, plan_version: str = "") -> bytes:
    df = production_schedule(plan, plan_version)
    for c in ("scheduled_start", "scheduled_finish", "as_of_date"):
        df[c] = pd.to_datetime(df[c]).dt.strftime("%Y-%m-%d")
    return df.to_csv(index=False).encode("utf-8")
