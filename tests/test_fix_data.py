"""The Fix data panel's helpers: corrected tables are normalised, blank rows dropped, and the data re-validated."""

from __future__ import annotations

import copy
from datetime import date
from pathlib import Path

import pandas as pd

from shopfloor.engine import run
from shopfloor.io import apply_fixes, fixable_tables, load_path, table_frame
from shopfloor.models import validate_dataset

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "csv"


def test_fixing_an_order_clears_the_error_and_the_plan_runs():
    ds, _ = load_path(SAMPLE)
    bad = copy.deepcopy(ds)
    bad.orders.loc[bad.orders["order_id"] == "CO-2412", "item_id"] = "FG-TYPO"
    errs = [i for i in validate_dataset(bad) if i.severity == "error"]
    assert any("CO-2412" in i.message for i in errs)

    edited = table_frame(bad, "orders")
    edited.loc[edited["order_id"] == "CO-2412", "item_id"] = ds.orders.set_index("order_id").loc["CO-2412", "item_id"]
    fixed, issues = apply_fixes(bad, {"orders": edited})
    assert not [i for i in issues if i.severity == "error"]
    assert run(fixed).summary()["active_orders"] == run(ds).summary()["active_orders"]


def test_blank_rows_added_in_the_editor_are_dropped():
    ds, _ = load_path(SAMPLE)
    edited = pd.concat([table_frame(ds, "work_centers"), pd.DataFrame([{"wc_id": None}])], ignore_index=True)
    fixed, issues = apply_fixes(ds, {"work_centers": edited})
    assert len(fixed.work_centers) == len(ds.work_centers)
    assert not [i for i in issues if i.severity == "error"]


def test_settings_can_be_corrected():
    ds, _ = load_path(SAMPLE)
    s = table_frame(ds, "settings")
    s.loc[s["setting"] == "as_of_date", "value"] = "2026-11-30"
    fixed, _ = apply_fixes(ds, {"settings": s})
    assert fixed.settings.as_of_date == date(2026, 11, 30)


def test_panel_lists_input_tables_but_not_the_app_edited_ones():
    names = fixable_tables()
    assert names[0] == "settings" and "orders" in names and "routings" in names
    assert not {"actions", "countermeasures", "overrides"} & set(names)
