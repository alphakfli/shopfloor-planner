# ShopFloor Planner

Open-source **production schedule planner and daily shop-floor control tower** for **make-to-order (MTO)** manufacturing — built for **Production Managers**, **Production Supervisors**, and **Senior Production Schedulers**.

In custom make-to-order plants (custom architectural signage, commercial print & finishing, sheet-metal fabrication, machine shops), every customer order carries its own due date, artwork/engineering approval gate, multi-level BOM, long-lead components, and multi-step shop routing. **ShopFloor Planner** brings those pieces onto one screen and answers the five questions the operations team faces every day:

1. **Which jobs are truly ready to release to the floor?** Multi-level BOM explosion, sub-assembly stock netting, pegged PO tracking, and artwork/design approval gates per order.
2. **Where will each customer order finish under finite capacity?** Multi-step routing schedule across machines and shift crews, with interactive Gantt charts by Customer Order or Work Centre.
3. **How can we level and balance the schedule before spending money?** Interactive **Heijunka load levelling** (deferring high-slack flexible orders), **colour/substrate campaign batching** (cutting setup/changeover losses), and **cross-trained crew rebalancing** (moving qualified Level 3+ operators to bottlenecks).
4. **When trade-offs are unavoidable, which lever gives the best ROI?** A live **7-option Trade-Off Frontier** comparing zero-cost Lean levers against targeted overtime, overflow subcontracting, and air-freight PO expediting against contract late-delivery penalties.
5. **How is the shop floor performing right now?** A **Tier 1 / Tier 2 SQDCC board** (Safety, Quality, Delivery, Cost, Cash), intra-shift attainment by hour, downtime Pareto, FPY & CAPAs, operator competency matrix, and ERP variance / unposted completion hygiene.

---

## Sample Company (100% Fictional)

The built-in dataset models **Northstar Custom Signs & Graphics**, an invented make-to-order plant producing illuminated pylon signs, halo-lit channel letters, outdoor interactive digital totems, retail print rollouts, and modular architectural wayfinding packages:

- **18 customer orders** (16 active + 2 completed) with due dates, liquidated-damage penalty rates, colour groups, and design sign-off gates.
- **3-level BOMs** (`FG-*` finished jobs → `SUB-*` welded cabinets, steel bases, LED trays, printed polycarbonate faces → `BUY-*` aluminum extrusions, acrylics, UV films, and long-lead 55-in outdoor LCDs / IP68 LED modules / dimmable drivers).
- **12 fictional suppliers** and **17 open PO lines** (including past-due, expeditable long-lead, and push-out candidates).
- **8 shop-floor work centres** (`WC-01` Pre-Press through `WC-08` Crating & Shipping) and **28 active operators** across Day and Afternoon shifts with a full `0–4` skills matrix.

All company, customer, supplier, and employee names are strictly invented.

---

## Key Capabilities

| Area | What you get |
| --- | --- |
| **Job Release Gate & Multi-Level MRP** | 3-level BOM explosion with scrap allowances; Make sub-assembly stock netted first; pegged customer POs respected ahead of free stock; Clear-to-Release status (`Ready now`, `Ready by release`, `Material delay`, `Design hold`); gating component & rolled material cost |
| **Long-Lead & PO Exceptions** | Long-lead parts radar with order-by dates; SAP MD06 / Epicor-style PO action messages (`Past due`, `Expedite`, `Push out`, `Excess`); supplier OTD & quality PPM scorecard |
| **Finite-Capacity Scheduling** | Daily working-day finite loading across 8 work centres & multi-step routings; 4 dispatch rules (`Priority then Due Date`, `EDD`, `Critical Ratio`, `Setup / Colour Campaign`); interactive Gantt by Customer Order (with due-date markers) or Work Centre |
| **Interactive Levelling & Line Balancing** | One-click **Level flexible slack jobs** (paces Priority 3+ high-slack jobs out of overloaded Weeks 1–2), **Colour / Setup Campaign Batching** (65% setup reduction on matching runs), and **Cross-Trained Crew Rebalancing** (transfers certified Level 3+ operators to short/overloaded cells) |
| **Multi-Option Trade-Off Advisor** | Simulates 7 strategies side-by-side (Baseline → Single Lean Levers → Combined `$0` Lean → Targeted Overtime → Full Recovery w/ PO Expedite & Subcontract), plotting Incremental Cost vs OTD % and Net Penalty Savings + per-order prescriptions |
| **Daily SQDCC Shop Floor** | Tier 1 / Tier 2 SQDCC status cards; today's shift plan vs earned vs actual hours by work centre; cumulative hourly output chart; 10-day attainment & productivity trend; downtime Pareto; FPY & open CAPAs; editable Tier 2 countermeasure log |
| **Workforce & ERP Hygiene** | Shift staffing vs minimum required; `28 × 8` operator competency heatmap (`0–4`); ranked cross-training recommendations (`Level 1–2 → Level 3`); overdue ERP variances & unposted job completions |
| **Schedule Alerts & Action Log** | Unified prioritized alerts (`Critical`, `Warning`, `Info`) with owner & exposure; one-click promotion into an editable weekly production meeting Action Log |
| **Excel, PDF & BI Exports** | Formatted multi-sheet Excel report (`.xlsx`), landscape Schedule & Trade-Off Review Pack (`.pdf`), 1-page Tier 2 SQDCC Huddle Board (`.pdf`), Power Query / Power BI named-table workbook (`.xlsx`), blank template, and CSV exports |

---

## Quick Start

### Windows (One-Click Batch Files)

Place the project in `D:\Project\ShopFloorPlanner`:

1. Double-click **`install_windows.bat`** once — creates `.venv`, installs dependencies, and runs the test suite.
2. Double-click **`run_planner.bat`** anytime to launch the Streamlit planner in your browser.
3. Double-click **`push_to_github.bat`** to run the sensitive-data check (`scripts/check_sensitive.py`), commit, and push to `https://github.com/alphakfli/shopfloor-planner`.

### Cross-Platform (macOS / Linux / Windows Terminal)

```bash
git clone https://github.com/alphakfli/shopfloor-planner.git
cd shopfloor-planner
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
streamlit run app/streamlit_app.py
```

---

## Deploy on Streamlit Community Cloud

1. Push the repository to GitHub (`alphakfli/shopfloor-planner`) using `push_to_github.bat` or `git push`.
2. Sign in at [share.streamlit.io](https://share.streamlit.io) with your GitHub account and click **Create app**.
3. Select repository `alphakfli/shopfloor-planner`, branch `main`, and main file path **`app/streamlit_app.py`**.
4. Streamlit Community Cloud automatically detects **`app/requirements.txt`** next to `streamlit_app.py` and deploys the app.

---

## Command-Line Interface

```bash
shopfloor sample samples/                                        # Generate sample .xlsx and CSVs
shopfloor template my_template.xlsx                              # Generate blank self-documented .xlsx template
shopfloor run samples/sample_shopfloor_data.xlsx --out output/   # Batch-generate Excel, Power Query, and PDF packs
shopfloor run samples/csv --out output/ --lean                   # Run from CSV folder with $0 Lean levelling enabled
```

---

## Documentation

- [User Guide & Daily Workflows](docs/user-guide.md)
- [Scheduling, Levelling & Trade-Off Logic](docs/logic.md)
- [Input Data Format Reference](docs/data-format.md)
- [ERP Mapping Guide (SAP PP & Epicor Kinetic)](docs/erp-mapping.md)

---

## Development & Quality Checks

```bash
python scripts/check_sensitive.py     # Scan code, docs, CSVs, and Excel XML for secrets or metadata
ruff check src app tests scripts      # Lint
pytest -q                             # Unit & integration tests
```

## License

Released under the [MIT License](LICENSE).
