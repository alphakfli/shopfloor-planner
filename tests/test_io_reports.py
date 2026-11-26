"""Tests for Excel/CSV import-export, blank template, CLI commands, and Excel/PDF reports."""

from __future__ import annotations

from pathlib import Path

from shopfloor.cli import main as cli_main
from shopfloor.engine import run
from shopfloor.io import load_files, load_path, template_bytes, workbook_bytes
from shopfloor.reports import (
    dispatch_list_pdf,
    excel_report,
    pdf_schedule_pack,
    powerquery_workbook,
    tier_board_pdf,
)
from shopfloor.sample import build_sample


def test_workbook_roundtrip_and_template():
    ds = build_sample()
    raw_xlsx = workbook_bytes(ds)
    assert len(raw_xlsx) > 10_000

    loaded, issues = load_files({"sample.xlsx": raw_xlsx})
    errs = [i for i in issues if i.severity == "error"]
    assert not errs
    assert len(loaded.orders) == len(ds.orders)
    assert len(loaded.bom) == len(ds.bom)

    tpl = template_bytes()
    assert len(tpl) > 8_000


def test_excel_and_pdf_exports():
    ds = build_sample()
    res = run(ds)

    xl = excel_report(res)
    pq = powerquery_workbook(res)
    p1 = pdf_schedule_pack(res)
    p2 = tier_board_pdf(res)
    p3 = dispatch_list_pdf(res)

    assert xl[:2] == b"PK"
    assert pq[:2] == b"PK"
    assert p1.startswith(b"%PDF")
    assert p2.startswith(b"%PDF")
    assert p3.startswith(b"%PDF")


def test_cli_end_to_end(tmp_path: Path):
    sample_dir = tmp_path / "samples"
    out_dir = tmp_path / "out"
    tpl_file = tmp_path / "template.xlsx"

    assert cli_main(["sample", str(sample_dir)]) == 0
    assert (sample_dir / "sample_shopfloor_data.xlsx").exists()
    assert (sample_dir / "csv" / "orders.csv").exists()

    ds_csv, issues = load_path(sample_dir / "csv")
    assert not [i for i in issues if i.severity == "error"]
    assert len(ds_csv.orders) == 18

    assert cli_main(["template", str(tpl_file)]) == 0
    assert tpl_file.exists()

    assert cli_main(["run", str(sample_dir / "sample_shopfloor_data.xlsx"), "--out", str(out_dir), "--lean"]) == 0
    assert (out_dir / "shopfloor_report.xlsx").exists()
    assert (out_dir / "shopfloor_schedule_pack.pdf").exists()
    assert (out_dir / "shopfloor_tier2_sqdcc.pdf").exists()
