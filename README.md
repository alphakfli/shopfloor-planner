# ShopFloor Planner (v0.2.0 — Light-Weight Make-to-Order APS)

Open-source **finite-capacity production scheduler (APS) and daily shop-floor control tower** for **10–30+ order make-to-order (MTO)** manufacturing plants — built for **Production Managers**, **Production Supervisors**, and **Senior Production Schedulers**.

---

## Core APS & Shop-Floor Capabilities

| Area | What you get |
| --- | --- |
| **Multi-Level MRP & Routed Sub-Assemblies** | 3-level BOM explosion (`FG-*` → `SUB-*` → `BUY-*`); Make sub-assembly stock netted first; remaining `SUB-*` work orders finite-loaded onto real shop work centres ahead of parent integration (`consume_at_seq`); pegged PO priority; artwork/design sign-off gate |
| **Honest Finite-Capacity Engine** | Per-day factory calendar (`days_per_week`, exact statutory holidays, PM half-days, Saturday `Overtime_Shift` windows); per-operation **`max_parallel` machine cap** (prevents `qty=1` jobs from pooling twin bays); WIP `current_op_pct_complete`; explicit `Beyond horizon` flagging (never dumps unscheduled overflow onto the last day) |
| **Frozen Zone, Pinning & SQLite Versioning** | Built-in SQLite store (`data/shopfloor_state.db`) persists Action Logs, Countermeasures, and **Manual Supervisor Overrides / Job Pins**; **Publish Plan Version (`v1`, `v2`...)** locks the `frozen_days` horizon and measures **Schedule Stability %** & **Start-Date Nervousness** against prior plans |
| **Printable Shift Dispatch Sheets** | Dedicated **Dispatch lists** page + printable landscape PDF (`shopfloor_dispatch_sheets.pdf`, one page per work centre) listing exact `Date × Shift × Seq #` run order |
| **Data-Driven Levelling & Trade-Off Frontier** | Zero hard-coded plant constants — campaign modes/factors, levelling thresholds, overtime trigger (`late_or_risk`), and capped subcontract lead-times/limits live in tables; simulates **7 strategies** comparing `$0` Lean levers vs paid OT, subcontracting, and PO expediting against late penalties |
| **Daily SQDCC, Skills Matrix & ERP Hygiene** | Tier 1/2 SQDCC board, intra-shift attainment by hour, downtime Pareto, FPY & CAPAs, operator competency heatmap (`0–4`) with training ROI ranking, and overdue ERP variance tracking |
| **Order Promise** | Order intake with validation and in-app fixes, a Promise desk that tries stock first (ATP), then capacity and material (CTP) with split shipment, overtime and pull-ahead levers and their cost, booking through the Planning workbench's propose / approve, an Order book with at-risk lines and re-promise, customer confirmations (PDF and email draft), work-order close-out with variance checks, and delivery KPIs ([details](docs/order-promise.md)) |
| **Kaizen & standard work** | Time studies (a stopwatch that runs in the browser, abnormal cycles left out, rating, allowances, sample-size check, crew comparison, line trials for new products) give standard times that reach the routing and the schedule through the Planning workbench's propose / approve; line balancing to takt with an operator loading chart; labour efficiency and utilization by work centre, shift and operator with training follow-up; kaizen events on an A3 (current state from shop-floor data, 5 Whys, fishbone, countermeasures in the countermeasure log, before and after, 30/60/90-day sustain checks, portfolio savings); standard work sheets, work instructions and combination sheets as versioned PDFs ([details](docs/kaizen-standard-work.md)) |
| **Plant P&L & Budget** | Monthly plant P&L against a budget flexed to actual volume; variances (volume, price, mix, material price and usage, labour rate and efficiency, overtime, overhead spending) that add up to the margin gap, with drill-down to the page that explains each; cost per unit; budget versions and volume what-if; improvement savings; one-page PDF and Excel export. All figures fictional ([details](docs/plant-pnl.md)) |
| **Three sample companies** | Northstar Custom Signs & Graphics (make-to-order sign shop) and Cedarline Box Co. (corrugated sheet plant, high-mix short runs): changeover matrix with setup minutes per run order, sequencing levers with a due-date guard, alternate-machine moves, plant KPIs (OTIF, lead time, setup, uptime, waste, productivity, overtime) ([details](docs/sheet-plant-sample.md)); and a small simulated filling and packing line for the stopwatch, crew comparison and line trial |
| **Strict Validation & Automated ERP Drop** | DFS circular BOM loop detection, domain/seq checks, and scheduled ERP folder ingestion (`data/erp_drop/` + `shopfloor import-drop`) |

---

## How the app is organized

The sidebar follows a plant leader's week, one colour per group. Each group answers one question. Home opens with the plan
at a glance (six headline numbers coloured green, amber or red), then one card per group with its KPI, a small trend
chart and its open alerts, and a list of the top alert of each group.

| Group | Question it answers | Pages |
| --- | --- | --- |
| **1 Orders & Promise** | Can we commit to this order, and are we keeping our promises? | Enter orders · Promise an order · Order book · Send confirmations · Delivery KPIs |
| **2 Plan & Schedule** | Is the plan feasible against capacity and materials? | Change the plan (workbench) · Check capacity load · View the schedule · Levers & scenarios · Sequence changeovers · Publish plan versions |
| **3 Release & Execute** | What runs today, and is it ready? | Release jobs · Dispatch lists · Close out work orders |
| **4 Daily Performance** | How did yesterday go, and what are we doing about it? | SQDCC board · Downtime & scrap · Countermeasure log · Review alerts |
| **5 Improve** | What are we making better, and by how much? | Run Kaizen · Time study · Balance the line · Standard work · Labour standards |
| **6 People** | Do we have the right skills on each shift? | Skills matrix · Training plan · Shift coverage |
| **7 P&L** | Are we making the plan financially, and why not? | Plant P&L · Variance analysis · Cost per unit · Budget setup · Improvement savings |
| **Settings & Data** | | Fix data · Import & export · ERP items to clear |

Data source, plant, shift and date range sit in one slim bar at the top of every page, next to the scenario. The levers live on **Levers & scenarios**
and re-plan every page.

## Two apps, one plan

ShopFloor Planner plans **capacity and the floor**. Material is planned in the companion app **FlowLine Materials
Planner**. They exchange one CSV each way, keyed by the same job number (`order_id` here = `project_id` in FlowLine):

1. FlowLine exports `material_status.csv`. Load it here with the shop data (upload it, put it in the CSV folder, or
   drop it in `data/erp_drop`). Every order it lists is gated on FlowLine's material-ready date.
2. **Settings & Data › Import & export → production_schedule.csv** (also written by `shopfloor run`) goes back to FlowLine, so its need
   dates, PO messages and inventory landing follow this finite-capacity schedule. Publish a plan version first so
   the file carries it.

Without FlowLine's file this app uses its own MRP, as before. `python scripts/roundtrip_flowline.py` checks the
whole loop when both projects sit side by side.

## Quick Start

### Windows (One-Click Batch Files)

In `D:\Project\ShopFloorPlanner`:

1. Double-click **`install_windows.bat`** once — sets up `.venv`, installs dependencies, and runs the 22-test suite.
2. Double-click **`run_planner.bat`** to open the planner at `http://localhost:8501`.
3. Double-click **`push_to_github.bat`** to run `scripts/check_sensitive.py`, commit, and push to `https://github.com/alphakfli/shopfloor-planner`.

### Command-Line Interface & Scheduled ERP Feed

```bash
shopfloor sample samples/                                        # Generate sample .xlsx and 19 CSVs
shopfloor template my_template.xlsx                              # Blank self-documented .xlsx template
shopfloor run samples/sample_shopfloor_data.xlsx --out output/   # Export Excel, Power Query, Schedule/SQDCC/Dispatch PDFs
shopfloor import-drop data/erp_drop --out output/ --lean         # Scheduled daily ERP CSV/XLSX drop ingestion
```

---

## Hosting & Security Guidance

> **Important for Real Plant Data:** Public Streamlit Community Cloud apps are visible to anyone with the URL unless private/authenticated. Use Streamlit Community Cloud **only** with the fictional sample dataset (`Northstar Custom Signs & Graphics`) for portfolio demos.

For real customer names, contract pricing, and penalty terms:

1. **Run on an internal plant server / LAN VM**:
   ```bash
   set SHOPFLOOR_APP_PASSWORD=your-strong-plant-password
   streamlit run app/streamlit_app.py --server.address 0.0.0.0 --server.port 8501
   ```
2. **Enable Built-In Password Gate**: Setting the `SHOPFLOOR_APP_PASSWORD` environment variable (or `app_password` in `.streamlit/secrets.toml`, which is git-ignored) activates a constant-time HMAC password login screen before any data loads.

---

## Documentation

- [APS Scheduling, Levelling & Trade-Off Logic](docs/logic.md)
- [Input Data Format Reference (33 Tables)](docs/data-format.md)
- [Order Promise: design decisions and logic](docs/order-promise.md)
- [Kaizen & standard work: design decisions and logic](docs/kaizen-standard-work.md)
- [Second sample company: corrugated sheet plant](docs/sheet-plant-sample.md)
- [Plant P&L & Budget: design decisions and calculations](docs/plant-pnl.md)
- [ERP Mapping Guide (SAP PP & Epicor Kinetic)](docs/erp-mapping.md)

## License

Released under the [MIT License](LICENSE).
