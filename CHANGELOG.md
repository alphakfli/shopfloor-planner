# Changelog

## [0.1.0] - 2026-11-26

### Added
- **Multi-level BOM & MRP Clear-to-Release engine** (`shopfloor.bom_mrp`): 3-level BOM explosion, Make sub-assembly stock netting, pegged customer PO priority, past-due PO arrival offset, long-lead parts radar, PO exception messages, and rush PO expediting.
- **Finite-capacity production scheduler** (`shopfloor.scheduler`): working-day finite loading across multi-step routings, 4 dispatch rules (`Priority then Due Date`, `EDD`, `Critical Ratio`, `Setup / Colour Campaign`), staffing capacity scaling, targeted overtime, and overflow subcontracting.
- **Interactive Levelling, Line Balancing & Trade-Off Advisor** (`shopfloor.levelling`): Heijunka slack-order levelling, colour/substrate campaign setup reduction, cross-trained operator shift rebalancing, 7-strategy trade-off matrix & cost-vs-OTD frontier, and per-order recovery prescriptions.
- **Daily SQDCC Shop-Floor Operations** (`shopfloor.shopfloor_ops`): Tier 1/2 SQDCC board, intra-shift attainment & productivity, cumulative hourly output, 10-day trend, downtime Pareto, FPY & CAPAs, `28 × 8` competency matrix, ranked cross-training plan, and ERP transaction hygiene.
- **Interactive Streamlit dashboard** (`app/streamlit_app.py`) with `app/requirements.txt` for Streamlit Community Cloud.
- **Excel & PDF reporting** (`shopfloor.reports`): formatted multi-sheet Excel report, Power Query named-table workbook, landscape Schedule & Trade-Off Review Pack PDF, and 1-page Tier 2 SQDCC Huddle Board PDF.
- **Windows automation, CI & privacy guardrails**: `install_windows.bat`, `run_planner.bat`, `push_to_github.bat`, `scripts/check_sensitive.py`, GitHub Actions CI, and `pytest` + `ruff` suites.
