# Changelog

## [Unreleased] - Second sample company: Cedarline Box Co. (corrugated sheet plant)

### Added
- Sidebar switch between two sample companies; the new one is a fictional corrugated sheet plant (7 work centres,
  300 SKUs, 40 customers, about 1,700 order lines, job log, downtime, quality, crews). See `docs/sheet-plant-sample.md`.
- Changeover matrix (`shopfloor.changeover`): setup minutes = the sum of the elements that change between jobs.
- **Changeovers** tab (`shopfloor.sequencing`, `app/changeover_tab.py`): sequencing levers per machine-week (colour
  campaign, size wheel, flute and wall blocks, shared dies, combined, combined within each due day) simulated with the
  matrix, with a due-date guard and trade-off view; moving jobs to an alternate machine vs paying for overtime.
- Planning workbench change *Move an operation to another work centre* (checks print stations and blank size).
- Plant KPIs panel in Shop floor (SQDCC) (`shopfloor.plant_kpis`): OTIF, lead time, setup per machine, uptime, waste,
  labour productivity, overtime, weekly trends, downtime by week and cause.
- Workforce & ERP: setup-qualified operators per shift and machine, with gaps flagged.
- Tables `sku_specs`, `changeover_matrix`, `job_log`; columns `order_lines.shipped_qty`, `work_centers.max_colours`,
  `work_centers.max_blank_in`.

### Changed
- Scheduler: routing steps, MRP rows and work-centre rows are looked up once per run instead of per order (same
  results; a 230-order plan runs in about 2 s instead of 44 s).
- Exports (Excel, PDFs, workbook) are built when their download button is clicked.
- The Gantt shows the first 60 orders by start (with a slider) when the plan has more.

## [Unreleased] - Order Promise

### Added (step B)
- *Confirmations*: orders that need a confirmation or a revised one (after a re-promise); a one-page PDF
  (`shopfloor.reports.confirmation`) and a plain-text email draft with requested and promised date per line and split
  shipments line by line; mark as sent moves the lines to Confirmed; promise history per order.
- *Re-promise* in the Order book: at-risk lines to their planned ship date with a reason code, logged in `promise_log`.
- *Close-out*: shipped lines with their work order's actuals checked against the order (qty ±2%), the routing (hours
  ±10%) and the BOM (material ±5%), plus lines open more than 7 days after shipping; close with a note.
- *Delivery KPIs*: on-time delivery to promise and to request, production lead time (by family), promise accuracy,
  order entry accuracy, quoted lead time; weekly trend and a Pareto of late lines by cause.
- Planning workbench: *Work centre down (breakdown)* change (capacity calendar rows for a date range).
- Table `wo_actuals`; `order_events.errors`.

### Added (step A)

### Added
- **Order promise** tab (`shopfloor.order_promise`, `app/order_promise_tab.py`), see `docs/order-promise.md`:
  - *Order intake*: orders waiting at intake with their errors and warnings; fix an order in place (item and customer
    dropdowns) and validate it; enter a new order; upload orders from a CSV or Excel file (one row per line).
  - *Promise desk*: ATP from projected stock, then CTP against finite capacity and material, then levers when CTP
    misses the requested date (split shipment, overtime, pull ahead by customer class), each with its cost, the
    orders that slip and any confirmed promise it breaks; a Gantt preview of the trial work order. Accept books the
    promise; lines that need capacity are proposed as a Planning workbench draft and join the plan on approval.
  - *Order book*: open lines with status, booking state, scheduled finish, planned ship date and an at-risk flag with
    its cause; filters, CSV download, order history, reset.
- Tables `customers`, `sales_orders`, `order_lines`, `promise_log`, `order_events`; item columns `product_family`,
  `make_to`, `pack_size`, `obsolete`; settings `order_release_buffer_days`, `default_pack_ship_days`.

### Fixed
- Planning workbench: frozen operations a draft would move are matched on the work item as well, so sub-assembly and
  top-level operations that share a sequence number no longer show as moved when nothing moved.

## [0.4.0] - 2026-11-29

### Added
- **Planning workbench** tab (`shopfloor.workbench`, `app/workbench_tab.py`):
  - *Status of the plan in force*: on track / at risk / late, frozen jobs moved, stability vs the published plan,
    decisions in force; late and at-risk orders worst first; work centres over the load limit in the next 2 weeks.
  - *Urgent order check*: for a new order of an existing product family, three options (fit in free capacity,
    top priority, requested date at least cost with overtime and subcontracting), who slips and by how much, the
    extra spend and penalty change, and a date to quote. Any option can go into the draft.
  - *Draft and compare*: changes per order or work centre (run first, pin, hold until a date, allow overtime,
    authorise overtime hours on a work centre for chosen days, subcontract one operation); live comparison with the
    plan in force (OTD, late orders, penalty, extra spend, net effect), orders that move with a Gantt, frozen jobs a
    draft would move; keep up to several options to compare side by side.
  - *Propose and approve*: drafts are saved, proposed (by name) and approved or rejected by someone else, with a
    note. Approval publishes a plan version and keeps the decisions in force for every later run until removed.
- Scheduler: `hold_until`, `extra_ot` (authorised overtime per work centre and day) and `force_subcontract`.
- Each operation records `load_seq`, the order it booked capacity in.

### Fixed
- The frozen zone re-books frozen operations in the published plan's booking order, so re-running a published plan
  no longer moves a frozen job on a fully booked day.

## [0.3.0] - 2026-11-26

### Added
- **Hand-off with FlowLine Materials Planner (`shopfloor.exchange`)**: optional input table `material_status`
  (FlowLine's `material_status.csv`, keyed on `project_id` = `order_id`). For every order it lists, FlowLine's
  material-ready date becomes the release gate on every operation (and on its sub-assembly work orders), replacing
  this app's own MRP gates and shortages for that order; other orders keep the internal MRP. The expedite trade-off
  scenario uses the same gates.
- `production_schedule.csv` export (Data & exports, and `shopfloor run`): scheduled start and finish per open order
  for FlowLine. Orders whose material arrives after the horizon are sent as *After horizon* with no dates.
- Alerts for a stale FlowLine file (older than 7 days) and FlowLine job numbers that are not orders here.
- `scripts/roundtrip_flowline.py`: end-to-end check FlowLine → ShopFloor Planner → FlowLine.

- **Fix data** tab: correct the loaded tables in the app (edit cells, add or delete rows, dropdowns for item,
  work centre, family, supplier and order columns), see each table's errors and warnings beside it, apply and the plan
  re-runs; undo per table or all; download the corrected workbook. Fixes last for the session.

### Changed
- Shared look with FlowLine (`app/ui_common.py`): same colours, header with a suite line, metric cards, chart
  style; sentence-case tab, section and button names; the due date on the order Gantt is a vertical line.

## [0.2.0] - 2026-11-26

### Added & Upgraded (APS Production-Readiness Release)
- **Honest Beyond-Horizon Overflow (`scheduler.py`)**: Unschedulable hours beyond the planning horizon are never dumped onto the last horizon day; overflowing jobs receive `schedule_status = "Beyond horizon"`, `scheduled_finish = NaT`, exact `unscheduled_hours`, and a Critical Horizon Overflow alert.
- **Single-Job Parallel Machine Cap (`max_parallel`)**: Added `max_parallel` per routing operation (also bounded by `wc.machines` and `ceil(order_qty)`), preventing a `qty = 1` job from pooling multiple machines simultaneously.
- **Routed Sub-Assembly Capacity Loading (`SUB-*`)**: Multi-level `Make` sub-assemblies (`SUB-CAB-ALU`, `SUB-STL-BASE`, `SUB-LED-TRAY`, `SUB-FACE-PC`, `SUB-CHAN-CAN`, `SUB-TOT-CHASS`, `SUB-WAY-BLADE`) generate netted sub-assembly work orders and finite-load onto shop work centres ahead of parent integration steps (`consume_at_seq`). Unrouted `Make` items fall back to explicit fixed offsets with a validation warning.
- **100% Data-Driven Plant Parameters**: Moved all campaign setup rules (`campaign_mode`, `campaign_setup_factor`), subcontract constraints (`subcontract_lead_days`, `subcontract_max_hrs_week`), levelling rules (`levelling_*`), rebalancing assist factor, overtime trigger policy (`late_or_risk | priority_1_2 | any_queue`), and `frozen_days` into `work_centers` and `settings`.
- **Per-Day Factory Calendar**: Supports `days_per_week` (`1..7`) per work centre, exact-date statutory holidays (`0%`), PM half-days, and Saturday `Overtime_Shift` windows.
- **Accurate WIP & Completed Actuals**: Added `current_op_pct_complete` (`0..99%`) to deduct completed run hours (and zero setup) on active steps, and `actual_finish_date` for `Completed` orders.
- **Realistic Subcontracting & Explicit Overtime Trigger**: Subcontracting obeys weekly vendor hour caps (`subcontract_max_hrs_week`), adds vendor turnaround `subcontract_lead_days`, and books full cash vendor rate (`subcontract_rate_hr`). Overtime only triggers on orders projected to breach `due_date - overtime_risk_buffer_days` by default (`late_or_risk`).
- **SQLite Persistence, Published Plan Versions & Frozen Zone (`db.py`)**: Persists `actions`, `countermeasures`, and `overrides` across browser refreshes/users in `data/shopfloor_state.db`; supports publishing numbered plan versions (`v1`, `v2`...), locking the `frozen_days` horizon, manual job/WC pinning (`overrides`), and computing **Schedule Stability %** & **Start-Date Nervousness**.
- **Printable Shift Dispatch List (`dispatch.py` & `dispatch_list_pdf`)**: Generates per-work-centre, per-shift (`Day` / `Afternoon` / `Night`) ordered run lists in UI, CSV, and printable landscape PDF sheets.
- **Strict Validation, ERP Drop-Folder CLI & Auth Gate**: DFS circular BOM loop detection (`find_bom_cycles`), negative/zero quantity & duplicate seq checks, `shopfloor import-drop data/erp_drop` CLI command, and optional `SHOPFLOOR_APP_PASSWORD` sign-in protection.
- **Deterministic APS Unit Tests (`test_deterministic_aps.py`)**: Hand-checked synthetic cases for exact finish dates, parallel machine caps, 6x horizon overflow stress test, sub-assembly capacity & stock netting, WIP percentages, holiday/Saturday calendars, subcontract caps/lead times, BOM cycles, and SQLite versioning.

## [0.1.0] - 2026-11-26

### Added
- Initial release with multi-level BOM/MRP, finite scheduler, interactive load levelling, 7-option trade-off matrix, SQDCC board, Excel/PDF exports, and sample dataset.
