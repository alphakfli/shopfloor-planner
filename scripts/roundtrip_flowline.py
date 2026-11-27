"""End-to-end check of the FlowLine <-> ShopFloor Planner hand-off with real files.

Run from this project with FlowLine next to it (../flowline-materials-planner), or pass its path:

    python scripts/roundtrip_flowline.py [path/to/flowline-materials-planner]

The two sample companies use different job numbers, so FlowLine's open projects are mapped onto ShopFloor Planner's
open sample orders for the check. With real data, both apps share one job number and no mapping is needed.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

SF = Path(__file__).resolve().parents[1]
FL = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else SF.parent / "flowline-materials-planner"
sys.path[:0] = [str(FL / "src"), str(SF / "src")]

import pandas as pd  # noqa: E402
from flowline.engine import run as fl_run  # noqa: E402
from flowline.exchange import material_status_csv  # noqa: E402
from flowline.io.importer import load_files as fl_load  # noqa: E402
from flowline.io.importer import workbook_bytes  # noqa: E402
from flowline.sample import build_sample  # noqa: E402

from shopfloor.engine import run as sf_run  # noqa: E402
from shopfloor.exchange import production_schedule_csv  # noqa: E402
from shopfloor.io.importer import load_files as sf_load  # noqa: E402


def main() -> int:
    ok = True
    fl_data = build_sample()
    fl = fl_run(fl_data)
    ms = pd.read_csv(io.BytesIO(material_status_csv(fl)))
    sf_files = {f.name: f.read_bytes() for f in sorted((SF / "samples" / "csv").glob("*.csv"))}
    sf_orders = pd.read_csv(io.BytesIO(sf_files["orders.csv"]))
    open_sf = sf_orders[~sf_orders["status"].isin(["Completed", "In progress"])]["order_id"].tolist()
    m = dict(zip(ms[ms["ctb_status"] != "In build"]["project_id"], open_sf, strict=False))
    ms = ms[ms["project_id"].isin(m)].assign(project_id=lambda d: d["project_id"].map(m))
    sf_files["material_status.csv"] = ms.to_csv(index=False).encode()
    print(f"1. FlowLine material_status.csv: {len(ms)} projects")

    ds, issues = sf_load(sf_files)
    if [i for i in issues if i.severity == "error"]:
        print("   ShopFloor Planner data errors:", issues)
        return 1
    sf = sf_run(ds)
    rd = sf.mrp.order_readiness.set_index("order_id")
    ops = sf.schedule.operations
    gated = all(rd.loc[r.project_id, "material_source"] == "FlowLine" for r in ms.itertuples())
    early = [r.project_id for r in ms.itertuples()
             if (ops.loc[ops["order_id"] == r.project_id, "start_date"].dropna() < pd.Timestamp(r.material_ready_date)).any()]
    print(f"2. ShopFloor Planner: all gated on FlowLine dates: {gated}; operations before material: {early or 'none'}")
    ok &= gated and not early

    ps = pd.read_csv(io.BytesIO(production_schedule_csv(sf, "v1")))
    inv = {v: k for k, v in m.items()}
    ps = ps[ps["project_id"].isin(inv)].assign(project_id=lambda d: d["project_id"].map(inv))
    print(f"   production_schedule.csv: {ps['schedule_status'].value_counts().to_dict()}")

    fl2_data, iss2 = fl_load({"flowline.xlsx": workbook_bytes(fl_data), "production_schedule.csv": ps.to_csv(index=False).encode()})
    fl2 = fl_run(fl2_data)
    p = fl2.ctb.projects.set_index("project_id")
    moved = [r for r in ps.itertuples() if pd.notna(r.scheduled_start)]
    same = all(pd.Timestamp(p.loc[r.project_id, "planned_build_start"]) == pd.Timestamp(r.scheduled_start) for r in moved)
    print(f"3. FlowLine: schedule {fl2.schedule['plan_version']} applied to {fl2.schedule['applied']} projects; "
          f"build starts = ShopFloor Planner starts: {same}")
    ok &= same
    print("Round trip OK" if ok else "Round trip FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
