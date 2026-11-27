"""Command-line interface: generate sample data, blank templates, batch reports, or ingest ERP drop folders."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from shopfloor.engine import Scenario, run
from shopfloor.exchange import production_schedule_csv
from shopfloor.io import load_path, template_bytes, workbook_bytes
from shopfloor.models import SCHEMA, settings_to_df
from shopfloor.reports import (
    dispatch_list_pdf,
    excel_report,
    pdf_schedule_pack,
    powerquery_workbook,
    tier_board_pdf,
)
from shopfloor.sample import build_sample


def cmd_sample(out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    ds = build_sample()
    xlsx_path = out_dir / "sample_shopfloor_data.xlsx"
    xlsx_path.write_bytes(workbook_bytes(ds))

    csv_dir = out_dir / "csv"
    csv_dir.mkdir(parents=True, exist_ok=True)
    settings_to_df(ds.settings).to_csv(csv_dir / "settings.csv", index=False)
    for tname in SCHEMA:
        df = getattr(ds, tname)
        out = df.copy()
        for col in out.columns:
            if str(out[col].dtype).startswith("datetime64"):
                out[col] = out[col].dt.strftime("%Y-%m-%d").fillna("")
        out.to_csv(csv_dir / f"{tname}.csv", index=False)
    print(f"Wrote {xlsx_path} and {len(SCHEMA) + 1} CSV files in {csv_dir}")
    return 0


def cmd_template(out_file: Path) -> int:
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_bytes(template_bytes())
    print(f"Wrote blank template to {out_file}")
    return 0


def cmd_run(input_path: Path, out_dir: Path, lean: bool = False) -> int:
    ds, issues = load_path(input_path)
    errs = [i for i in issues if i.severity == "error"]
    if errs:
        for e in errs:
            print(f"ERROR [{e.table}]: {e.message}", file=sys.stderr)
        return 1
    scen = (
        Scenario(
            name="Lean Levelled",
            level_load=True,
            batch_setups=True,
            rebalance_operators=True,
        )
        if lean
        else Scenario()
    )
    res = run(ds, scen)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "shopfloor_report.xlsx").write_bytes(excel_report(res))
    (out_dir / "shopfloor_powerquery.xlsx").write_bytes(powerquery_workbook(res))
    (out_dir / "shopfloor_schedule_pack.pdf").write_bytes(pdf_schedule_pack(res))
    (out_dir / "shopfloor_tier2_sqdcc.pdf").write_bytes(tier_board_pdf(res))
    (out_dir / "shopfloor_dispatch_sheets.pdf").write_bytes(dispatch_list_pdf(res))
    res.dispatch_list.to_csv(out_dir / "shift_dispatch_list.csv", index=False)
    res.alerts.to_csv(out_dir / "alerts.csv", index=False)
    (out_dir / "production_schedule.csv").write_bytes(production_schedule_csv(res))   # for FlowLine
    if res.material_link.get("matched"):
        print(f"FlowLine material status applied to {res.material_link['matched']} orders.")
    S = res.summary()
    print(
        f"Completed run ({scen.name}): OTD {S['otd_pct']:.1f}% ({S['orders_on_time']}/{S['active_orders']}), "
        f"Beyond horizon {S['orders_beyond_horizon']}, Peak Util {S['peak_util_pct']:.0f}%, Alerts {S['alerts_total']}. "
        f"Outputs in {out_dir}"
    )
    return 0


def cmd_import_drop(drop_dir: Path, out_dir: Path, lean: bool = False) -> int:
    """Ingest scheduled morning ERP drop folder (.xlsx or .csv files) and publish reports."""
    if not drop_dir.is_dir():
        print(f"ERROR: ERP drop directory {drop_dir} does not exist.", file=sys.stderr)
        return 1
    xlsx_files = sorted(drop_dir.glob("*.xlsx"))
    csv_files = sorted(drop_dir.glob("*.csv"))
    if xlsx_files:
        return cmd_run(xlsx_files[0], out_dir, lean=lean)
    if csv_files:
        return cmd_run(drop_dir, out_dir, lean=lean)
    print(f"ERROR: No .xlsx or .csv ERP files found in {drop_dir}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="shopfloor", description="ShopFloor Planner APS CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_s = sub.add_parser("sample", help="Write sample .xlsx and CSV dataset")
    p_s.add_argument("out_dir", nargs="?", default="samples", help="Target directory (default: samples)")

    p_t = sub.add_parser("template", help="Write blank self-documented .xlsx template")
    p_t.add_argument("out_file", nargs="?", default="shopfloor_template.xlsx", help="Target .xlsx file")

    p_r = sub.add_parser("run", help="Run planner on an .xlsx file or CSV folder and export reports")
    p_r.add_argument("input_path", help="Input .xlsx workbook or folder of CSVs")
    p_r.add_argument("--out", default="output", help="Output folder (default: output)")
    p_r.add_argument("--lean", action="store_true", help="Enable load levelling, campaign batching, and crew rebalancing")

    p_d = sub.add_parser("import-drop", help="Ingest scheduled ERP drop folder (data/erp_drop) and generate daily packs")
    p_d.add_argument("drop_dir", nargs="?", default="data/erp_drop", help="ERP drop directory")
    p_d.add_argument("--out", default="output", help="Output folder")
    p_d.add_argument("--lean", action="store_true", help="Run with Lean levelling enabled")

    args = p.parse_args(argv)
    if args.cmd == "sample":
        return cmd_sample(Path(args.out_dir))
    if args.cmd == "template":
        return cmd_template(Path(args.out_file))
    if args.cmd == "run":
        return cmd_run(Path(args.input_path), Path(args.out), lean=args.lean)
    if args.cmd == "import-drop":
        return cmd_import_drop(Path(args.drop_dir), Path(args.out), lean=args.lean)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
