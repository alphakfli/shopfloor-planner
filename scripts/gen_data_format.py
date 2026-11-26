"""Generate docs/data-format.md directly from shopfloor.models.SCHEMA."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from shopfloor.models import SCHEMA, Settings, settings_to_df  # noqa: E402


def main() -> int:
    lines = [
        "# Data Format Reference",
        "",
        "ShopFloor Planner reads either **one multi-sheet `.xlsx` workbook** (one sheet per table below) or **a set of `.csv` files** named `orders.csv`, `items.csv`, `bom.csv`, etc.",
        "",
        "Download a ready-to-fill blank workbook from the sidebar (**Download blank .xlsx template**) or generate one via `shopfloor template shopfloor_template.xlsx`.",
        "",
        "## `settings`",
        "",
        "| Setting | Default | Description |",
        "| --- | --- | --- |",
    ]
    for r in settings_to_df(Settings()).itertuples(index=False):
        lines.append(f"| `{r.setting}` | `{r.value}` | {r.description} |")

    for tname, cols in SCHEMA.items():
        lines.extend(["", f"## `{tname}`", "", "| Column | Type | Default | Description |", "| --- | --- | --- | --- |"])
        for col, kind, default, desc in cols:
            d_str = "*(blank)*" if default in (None, "") else f"`{default}`"
            lines.append(f"| `{col}` | `{kind}` | {d_str} | {desc} |")

    target = ROOT / "docs" / "data-format.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
