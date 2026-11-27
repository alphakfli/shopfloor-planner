"""Hand-off with FlowLine: FlowLine's material status gates release; the schedule goes back as production_schedule."""

from __future__ import annotations

import copy
import io
from pathlib import Path

import pandas as pd

from shopfloor.engine import run
from shopfloor.exchange import production_schedule, production_schedule_csv
from shopfloor.io.importer import load_files, load_path
from shopfloor.models import normalize

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "csv"


def _flowline_csv(rows, as_of="2026-11-23") -> bytes:
    """A material_status.csv as FlowLine writes it (keyed on project_id)."""
    df = pd.DataFrame(rows, columns=["project_id", "ctb_status", "material_ready_date", "gating_part", "kit_lines_short"])
    df["customer"] = "x"
    df["as_of_date"] = as_of
    return df.to_csv(index=False).encode()


def _load(extra: dict[str, bytes]):
    files = {f.name: f.read_bytes() for f in sorted(SAMPLE.glob("*.csv"))}
    files.update(extra)
    ds, issues = load_files(files)
    assert not [i for i in issues if i.severity == "error"]
    return ds


def test_flowline_date_becomes_the_release_gate():
    ds = _load({"material_status.csv": _flowline_csv([("CO-2409", "Late", "2026-12-14", "OLTC-75", 2)])})
    assert list(ds.material_status["order_id"]) == ["CO-2409"]          # project_id read as order_id
    res = run(ds)
    rd = res.mrp.order_readiness.set_index("order_id")
    assert rd.loc["CO-2409", "material_source"] == "FlowLine"
    assert pd.Timestamp(rd.loc["CO-2409", "release_gate_date"]) == pd.Timestamp("2026-12-14")
    assert rd.loc["CO-2409", "ctb_status"] == "Material delay"
    assert "OLTC-75" in rd.loc["CO-2409", "gating_factor"]
    ops = res.schedule.operations
    assert (ops.loc[ops["order_id"] == "CO-2409", "start_date"].dropna() >= pd.Timestamp("2026-12-14")).all()
    # orders FlowLine does not list keep this app's own MRP
    assert (rd.drop(index="CO-2409")["material_source"] == "ShopFloor MRP").all()
    assert res.material_link["matched"] == 1


def test_flowline_ready_now_can_pull_an_order_earlier():
    base = run(load_path(SAMPLE)[0]).mrp.order_readiness.set_index("order_id")
    late_internal = base[pd.to_datetime(base["release_gate_date"]) > pd.Timestamp("2026-11-23")].index
    assert len(late_internal)                      # the sample has orders this app's MRP gates later
    oid = late_internal[0]
    res = run(_load({"material_status.csv": _flowline_csv([(oid, "Clear to build", "2026-11-23", "", 0)])}))
    rd = res.mrp.order_readiness.set_index("order_id")
    design_hold = not bool(res.mrp.order_readiness.set_index("order_id").loc[oid, "design_approved"])
    if not design_hold:
        assert pd.Timestamp(rd.loc[oid, "release_gate_date"]) == pd.Timestamp("2026-11-23")
    assert rd.loc[oid, "material_source"] == "FlowLine"


def test_production_schedule_for_flowline():
    res = run(load_path(SAMPLE)[0])
    ps = production_schedule(res, "v4")
    open_ids = set(res.schedule.orders.loc[res.schedule.orders["status"] != "Completed", "order_id"])
    assert set(ps["project_id"]) == open_ids
    assert set(ps["schedule_status"]) <= {"On time", "At risk", "Late", "Beyond horizon", "After horizon"}
    assert (ps["plan_version"] == "v4").all()
    csv = pd.read_csv(io.BytesIO(production_schedule_csv(res, "v4")))
    assert list(csv.columns) == ["project_id", "scheduled_start", "scheduled_finish", "schedule_status", "bottleneck",
                                 "plan_version", "as_of_date"]


def test_beyond_horizon_goes_back_without_a_finish():
    ds, _ = load_path(SAMPLE)
    ds2 = copy.deepcopy(ds)
    ds2.orders["qty"] = ds2.orders["qty"] * 6
    ps = production_schedule(run(ds2))
    bh = ps[ps["schedule_status"] == "Beyond horizon"]
    assert len(bh) and bh["scheduled_finish"].isna().all()


def test_stale_or_unknown_flowline_file_warns():
    res = run(_load({"material_status.csv": _flowline_csv([("CO-2409", "Clear to build", "2026-11-23", "", 0),
                                                            ("P-9999", "Late", "2027-01-05", "X", 1)], as_of="2026-11-10")}))
    a = res.alerts[res.alerts["area"] == "FlowLine material"]
    assert a["message"].str.contains("13 days before").any()
    assert a["message"].str.contains("P-9999").any()


def test_no_flowline_file_changes_nothing():
    ds, _ = load_path(SAMPLE)
    a = run(ds).schedule.orders
    ds.material_status = normalize("material_status", None)
    b = run(ds).schedule.orders
    pd.testing.assert_frame_equal(a, b)
