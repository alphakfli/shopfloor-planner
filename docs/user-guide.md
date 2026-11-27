# Step-by-Step Production Planning Guide: Concepts, Calculations & Scenarios

This guide walks through **ShopFloor Planner** as a complete, repeatable daily and weekly production planning cycle for a **make-to-order (MTO)** plant. Every step explains:

1. **Where to click in the app**
2. **The manufacturing & Lean concept**
3. **The exact mathematical formulas & calculations**
4. **Hands-on scenarios** using the built-in fictional company, **Northstar Custom Signs & Graphics** (snapshot: Monday, 23 Nov 2026, 12:00 PM).

---

## Step 0: Launch & Baseline Control Tower Triage

### Where in the App
- Double-click `run_planner.bat` (opens `http://localhost:8501`).
- Ensure **Sidebar → Data** is set to **Sample company**, and click **Base** under **Levelling & balancing** to view the unadjusted baseline.
- Inspect the **Top 6 KPI Strip** and the **Overview** tab.

### Operational Concept
Before changing sequences or authorizing overtime, a **Production Manager** or **Senior Scheduler** establishes a **frozen baseline snapshot**. In MTO manufacturing, every late order carries two distinct risks: **Revenue at Risk** (delayed invoicing/cash collection) and **Contractual Liquidated Damages (Penalties)** (crane re-booking fees, store-opening delay clauses, municipal transit fines). Separating *material-gated* delays from *capacity-queued* delays prevents the classic shop-floor mistake of paying welders weekend overtime for jobs whose LED drivers haven't arrived yet.

### Key Calculations
$$\text{On-Time Delivery (OTD \%)} = \frac{\text{Active Orders with } \text{Scheduled Finish} \le \text{Due Date}}{\text{Total Active Orders}} \times 100$$

$$\text{Order Lateness (days)} = \max(0,\ \text{Scheduled Finish} - \text{Due Date})$$

$$\text{Penalty Exposure (\$)} = \sum_{o \in \text{Active}} \max(0,\ \text{Scheduled Finish}_o - \text{Due Date}_o) \times \text{Penalty per Day}_o$$

### Scenario 0A — Baseline Health Check
- **Action**: Click **Base** in the sidebar and read the top KPI banner on **Overview**.
- **What you see**:
  - **OTD**: `50.0%` (`8` of `16` active orders on time; `8` orders late totaling `52` late order-days).
  - **Penalty exposure**: `\$31,650` across `\$277,400` of late order contract value.
  - **Peak bottleneck load**: `100%` on `WC-03 Metal Forming & Welding` (with overflow queueing into later weeks).
  - **Critical alerts**: `10` critical items out of `35` total alerts.
- **Takeaway**: Half the order book is late in the raw baseline, and the **Interactive Trade-Off Advisor** banner immediately tells you that `\$0` Lean levers can recover `\$18,450` of penalties before spending a dollar.

---

## Step 1: Daily Tier 1 / Tier 2 Shop-Floor Execution (SQDCC)

### Where in the App
- Open the **Shop floor (SQDCC)** tab.

### Operational Concept
Every morning shift starts with a **15-minute Tier 1 (cell-level) and Tier 2 (plant-level) stand-up** structured around **SQDCC** (**S**afety, **Q**uality, **D**elivery, **C**ost, **C**ash). A production schedule is only valid if yesterday's and this morning's planned hours are actually being earned on the floor. Tracking **Intra-Shift Schedule Attainment** (at 12:00 PM, 75% through the 06:00–14:00 day shift) lets the **Production Supervisor** intervene mid-shift rather than discovering a missed shipment tomorrow morning.

### Key Calculations
$$\text{Intra-Shift Attainment \%} = \frac{\text{Earned Standard Hours}}{\text{Planned Standard Hours to Current Hour}} \times 100$$

$$\text{Direct Labour Productivity \%} = \frac{\text{Earned Standard Hours}}{\text{Actual Clocked Hours (Regular + Overtime)}} \times 100$$

$$\text{First-Pass Yield (FPY \%)} = \frac{\text{Units Passing Inspection First Time}}{\text{Total Units Inspected}} \times 100$$

- **RAG Thresholds**: `Green` when $\text{Actual} \ge \text{Target}$; `Amber` within the warning band (4% for attainment/productivity, 2.5% for FPY); `Red` below the band or when overdue cash/safety blockers exist.

### Scenario 1A — Mid-Shift Welding Recovery & Safety Tag-Out
- **Action**: Open **Shop floor (SQDCC)**, read the 5 SQDCC cards, then inspect **Today's Shift Execution by Work Centre** and **Unplanned Downtime Pareto**.
- **What you see**:
  - **Safety (`Amber`)**: `142` days since last recordable injury, but **1 open hazard today** (`SF-04` at `WC-04` Powder Booth: worn overhead conveyor hook latch under heavy pylon load).
  - **Delivery (`Amber` — `94.8%` vs `95.0%` target)**: `WC-03 Metal Forming & Welding` is dragging the plant down at **`82.4%` attainment** (`7.5h` earned vs `9.1h` planned) and **`62.5%` labour productivity** (`7.5h` earned vs `12.0h` clocked) due to `35 min` of argon manifold downtime AND running with `2` welders instead of `3`.
  - **Quality (`Amber` — `96.2%` vs `97.0%` target)**: `4` open CAPAs, including Espresso vinyl colour drift (`QE-106` at `WC-05`) and gusset weld undercut (`QE-107` at `WC-03`).
- **Action Taken in App**: Scroll to **Editable Tier 2 Countermeasure Tracker**, update `CM-04` (replace 24 conveyor hooks with rated swivel shackles before Afternoon shift), and export **Tier 2 board (PDF)** from **Data & exports** for the shop-floor huddle board.

---

## Step 2: Job Release Gate & Multi-Level BOM / MRP Verification

### Where in the App
- Open **Material & sub-assemblies** and **Schedule** (`ctb_status` / `Gate` column).

### Operational Concept
In custom sign, print, and fabrication plants, **releasing an incomplete job to the floor creates WIP gridlock**—sheet metal gets cut and takes up floor racks, only to stall at Electrical Assembly waiting on custom LED drivers or an unapproved customer proof. **ShopFloor Planner** enforces a formal **Job Release Gate**: a job is only *Clear to Release* when **(1) Technical design / customer proof is signed off** AND **(2) Multi-level BOM components are covered by on-hand stock or POs arriving on time**, respecting **pegged customer POs** before shared stock.

### Key Calculations
1. **Sub-Assembly Netting & Scrap Inflation** (for parent quantity $Q_p$, component qty-per $q_c$, scrap $s_c\%$):
   $$\text{Net Make Qty} = \max(0,\ Q_p - \text{Sub-Assembly On-Hand Stock})$$
   $$\text{Child Gross Qty} = \text{Net Make Qty} \times q_c \times \left(1 + \frac{s_c}{100}\right)$$
2. **Child Need-Date Offset** (back-scheduling sub-assembly lead time $LT_{\text{sub}}$):
   $$\text{Need Date}_{\text{child}} = \text{Need Date}_{\text{parent}} - LT_{\text{sub}}$$
3. **Past-Due PO Effective Arrival**:
   $$\text{Effective PO Date} = \begin{cases} \text{As-Of Date} + \text{Past-Due Arrival Days} & \text{if Promised Date} < \text{As-Of Date} \\ \text{Promised Date} + \text{Supplier Delay} & \text{otherwise} \end{cases}$$
4. **Job Release Gate Date**:
   $$\text{Release Gate Date} = \max\big(\text{As-Of Date},\ \max_{i \in \text{BOM}}(\text{Component Ready Date}_i),\ \text{Design Ready Date (if unapproved)}\big)$$

### Scenario 2A — Holding an Unapproved Proof (`CO-2411`) vs. Long-Lead LCD Gate (`CO-2405`)
- **Action**: Open **Material & sub-assemblies**. In the top dropdown, select **`CO-2405 — Silverline Regional Rail`**, then **`CO-2411 — Redwood Financial Plaza`**, and check the **PO Exception Messages** sub-tab.
- **What you see**:
  - **`CO-2405` (`Material delay`)**: Needs `4` units of `FG-TOTEM-55` (rolled material cost `\$18,461`). Level 1 `SUB-TOT-CHASS` nets `1` enclosure from stock and explodes `3` more into Level 2 sheet metal and steel; however, Level 1 component `BUY-LCD-55HB` (55-in 3500-nit outdoor LCD, 35-day lead time) has `0` free stock and relies on pegged `PO-8804` arriving **2026-12-04**, pushing the job's release gate to Dec 4 against a Dec 9 due date!
  - **`CO-2411` (`Design hold`)**: `design_approved = False` (architectural proof sign-off expected **2026-11-28**) *plus* pegged LCD `PO-8805` arriving **2026-12-05**. Even if metal is in stock, the Release Gate blocks floor release so CNC doesn't cut unapproved totem skins.
  - **Past-Due & Push-Out POs**: In **PO Exception Messages**, `PO-8806` (`BUY-LED-MOD` from Beacon Optoelectronics) was promised Nov 20 (3 days ago) and is flagged **`Past due — expedite immediately`**, whereas `PO-8817` (`45` pcs of `BUY-EXT-200` worth `\$8,325`) isn't needed by any current order and is flagged **`Excess / push out or cancel`** to protect working capital.

---

## Step 3: Finite-Capacity Scheduling & Dispatch Sequencing

### Where in the App
- **Sidebar → Levelling & balancing → Dispatch sequence rule**
- **Schedule** tab (switch between **By Customer Order** and **By Work Centre (Campaign View)**).

### Operational Concept
Standard ERP infinite MRP assumes every routing step finishes in a fixed lead time regardless of how many jobs hit Welding (`WC-03`) or UV Print (`WC-05`) in the same week. **Finite-capacity scheduling** loads each operation hour-by-hour into actual daily machine and shift-crew buckets (`horizon_weeks × 5` working days). When a work centre's bucket fills up on Tuesday, remaining hours spill into Wednesday, revealing true queue delays and downstream ripple effects.

### Key Calculations
1. **Daily Regular Work-Centre Capacity (Standard Hours)**:
   $$C_{\text{reg}}(w, d) = \text{Machines}_w \times \text{Shifts}_w \times \text{Hours/Shift}_w \times \frac{\text{Efficiency}_w\%}{100} \times \text{Staff Factor}_w \times \text{Calendar}_w(d)$$
   where $\text{Staff Factor}_w = \min\left(1.0,\ \frac{\text{Assigned Operators}_w}{\text{Required Operators}_w}\right)$.
2. **Operation Required Hours**:
   $$H_{\text{req}} = H_{\text{setup}} \times m_{\text{campaign}} + \left(\text{Run Hours/Unit} \times \text{Order Qty}\right)$$
3. **Dispatch Priority Rules**:
   - **Priority then Due Date**: Runs `In progress` → floor-released jobs → Priority `1..4` → earliest `due_date`.
   - **Earliest Due Date (EDD)**: Minimizes maximum lateness across all jobs regardless of priority tier.
   - **Critical Ratio (CR)**: Prioritizes jobs with the tightest time buffer relative to remaining work:
     $$\text{CR} = \frac{(\text{Due Date} - \text{Earliest Start}) \times \frac{5}{7}}{\text{Estimated Total Routing Workdays}}$$
     ($\text{CR} < 1.0$ means the job already has less time left than work required).
   - **Setup / Colour Campaign**: Groups jobs within 9-day urgency windows by `colour_group` and `product_family`.

### Scenario 3A — Comparing Priority Dispatch vs. Setup Campaign Dispatch
- **Action**: Open **Schedule**, select **By Work Centre (Campaign View)**, and toggle **Dispatch sequence rule** in the sidebar from `Priority then Due Date` to `Setup / Colour Campaign`.
- **What you see**:
  - Under `Priority then Due Date`, `WC-04 Paint & Powder Coat Booth` alternates `Midnight Navy` → `Transit Slate` → `Forest Green` → `Standard White`, burning **`176.3h`** of total plant setups (`50.0% OTD`, `8` late orders).
  - Switching to `Setup / Colour Campaign` visually groups same-colour bars together on the Gantt chart, trimming setups to **`171.3h`**, lifting **OTD from `50.0%` to `62.5%`**, cutting late days from `52` down to `25`, and saving **`\$13,650`** in late penalties at **`\$0` extra cost**!

---

## Step 4: Heijunka Load Levelling & Colour Campaign Batching (`$0` Planning Levers)

### Where in the App
- **Sidebar → Levelling & balancing**: Check **Level flexible slack jobs ($0)** and **Batch colour / setup campaigns ($0)**.
- **Levelling & trade-offs** tab → Sub-tabs **1. Load Levelling Candidates** and **2. Colour / Setup Campaigns**.

### Operational Concept
Two Lean planning techniques eliminate artificial bottlenecks without adding a single hour of paid overtime:
1. **Heijunka (Load Levelling via Slack Pacing)**: Shops often release large, easy orders early "just to keep CNC busy." Those early Priority 3 jobs then occupy Welding and Coating queues right when urgent Priority 1–2 jobs clear their material gates. Holding back non-urgent orders that have generous **positive slack** flattens Week 1–2 peaks while keeping a safe buffer before their due dates.
2. **SMED / Campaign Batching**: Flushing a powder-coat cyclone booth (`WC-04`) or recalibrating UV flatbed media (`WC-05`) takes `2.4–3.2 hours` per changeover. Running consecutive jobs in the same colour/media family requires only a minor rack/file swap (`35%` of full setup, saving **65%**).

### Key Calculations
1. **Slack & Safe Levelling Deferral** (for `Priority >= 3` and $\text{Raw Slack} \ge 7$ workdays):
   $$\text{Deferral (workdays)} = \min\Big(8,\ \lfloor 0.60 \times (\text{Raw Slack}_{\text{workdays}} - 5) \rfloor\Big)$$
   *(Guarantees at least 5 full working days of safety buffer remain before due date.)*
2. **Campaign Setup Hours Saved** (across $N$ matching orders with unbatched setup $S_{\text{raw}}$):
   $$\text{Campaign Setup} = S_1 + 0.35 \sum_{k=2}^{N} S_k \quad \Longrightarrow \quad \text{Hours Saved} \approx S_{\text{raw}} \times \frac{N - 1}{N} \times 0.65$$

### Scenario 4A — Smoothing Weeks 1–2 by Deferring 4 High-Slack Rollout Jobs
- **Action**: Reset to **Base**, inspect **Levelling & trade-offs → 1. Load Levelling Candidates** and **2. Colour / Setup Campaigns**, then tick **Level flexible slack jobs ($0)**.
- **What you see**:
  - Four Priority 3 jobs were released early despite massive slack:
    - `CO-2408` (Bluewater Mall, `24d` slack) → defer `+10` calendar days (`89.6h` shifted out of Week 1–2).
    - `CO-2412` (Boreal Home Improvement, `20d` slack) → defer `+9` days (`108.5h` shifted).
    - `CO-2413` (Aurora Civic Centre, `19d` slack) → defer `+8` days (`110.2h` shifted).
    - `CO-2406` (Harbourfront Health, `17d` slack) → defer `+7` days (`138.4h` shifted).
  - Every deferred job (`CO-2406`, `CO-2408`, `CO-2412`, `CO-2413`) still finishes **100% On Time**, while `446.7` total routing hours move out of congested early slots, cutting total late order-days from `52` to `41` (`\$7,350` penalties avoided for `\$0`).
  - Five colour campaigns (`Transit Slate` saving `10.7h`, `Forest Green` saving `9.9h`, `Midnight Navy` saving `6.2h`, `Warm Espresso` saving `3.8h`, `Standard White` saving `3.7h`) identify `34.3h` of gross booth/press setup potential across open orders.

---

## Step 5: Workforce Line Balancing & Cross-Training Matrix (`$0` Floor Lever)

### Where in the App
- **Workforce & ERP** tab + **Levelling & trade-offs → 3. Cross-Trained Crew Moves**.
- **Sidebar → Levelling & balancing**: Check **Rebalance cross-trained crew ($0)** (or click the **`$0 Lean`** preset button).

### Operational Concept
Equipment capacity means nothing if an active shift lacks certified operators. **Line Balancing** measures how evenly workload is distributed across work centres relative to staffed capacity, and uses a **0–4 Competency Matrix** (`0 = Untrained`, `1 = Trainee`, `2 = Assisted`, `3 = Independent`, `4 = Lead/Trainer`) for two time horizons:
- **Immediate This-Week Action**: Temporarily reassign `Level 3+` cross-trained operators on the **same shift** from cells with surplus crew or lower backlog into cells suffering a shift shortfall or bottleneck queue.
- **30-Day Structural Action**: Target `Level 2 (Assisted)` operators on short shifts for `12 hours` of supervised practice to certify them to `Level 3 (Independent)`.

### Key Calculations
$$\text{Work-Centre Utilization \%} = \frac{\text{4-Week Scheduled In-House Hours}}{\text{4-Week Effective Capacity Hours}} \times 100$$

$$\text{Line Balance Efficiency \%} = \frac{\frac{1}{M}\sum_{w=1}^{M} \text{Avg Utilization}_w\%}{\max_{w} \left(\text{Avg Utilization}_w\%\right)} \times 100$$

$$\text{Weekly Capacity Gained from Shift Coverage Move} = 8\text{ h/shift} \times 5\text{ days} \times 0.88 = 35.2\text{ std hrs/wk}$$

### Scenario 5A — Unlocking Welding Capacity via `OP-05` + Combined `$0 Lean` Preset
- **Action**: Check **Workforce & ERP** (`Shift Staffing vs Minimum Required` & `High-ROI Cross-Training Plan`), then click the **`$0 Lean`** preset button in the sidebar.
- **What you see**:
  - **Immediate Rebalance Move**: `WC-03 Metal Forming & Welding` (Afternoon shift) requires `3` welders but only has `2` assigned (`OP-10`, `OP-11`), throttling total welding capacity to `5/6 = 83.3%`. Meanwhile `OP-05 Devon Brooks` on Afternoon `WC-02 CNC Routing` holds **Skill Level 3** in welding! Moving `OP-05` to `WC-03` unlocks **`+35.2h/week`** of welding capacity at `\$0` overtime premium.
  - **Combined `$0 Lean` Result** (Levelling + Campaign Batching + Crew Rebalance together):
    - **OTD jumps `+18.8%`** (from `50.0%` to **`68.8%`**; `11` of `16` orders now on time).
    - **Total late days drop by `63%`** (from `52d` down to `19d`).
    - **Line Balance Efficiency rises** from `56.1%` to **`63.3%`**.
    - **Penalty exposure drops by `\$18,450`** (from `\$31,650` down to `\$13,200`) with **`\$0` extra spend**!
  - **30-Day Training Priority**: Certifying `OP-15 Lucas Peltier` (Afternoon `WC-04`, currently `Level 2` in `WC-03` Welding) and `OP-19 Gavin Fraser` (Afternoon `WC-05`, `Level 2` in `WC-06` Electrical) requires just `12h` each to permanently close both Afternoon shift gaps.

---

## Step 6: Paid Trade-Off Decisions (Overtime vs. Subcontract vs. PO Expedite)

### Where in the App
- **Levelling & trade-offs** tab (**Cost vs. On-Time Delivery Trade-Off Frontier**, **Side-by-Side Strategy Trade-Off Matrix**, and **Order-by-Order Recovery Prescriptions**).
- **Sidebar → 3. Paid Trade-Off Levers** (`Bottleneck overtime cap %`, `Subcontract overflow steps`, `Expedite gating long-lead POs`) or click **Recover**.

### Operational Concept
Once all `$0` Lean levers are exhausted, remaining lateness comes from genuine physical capacity ceilings or external long-lead supplier dates. At that point, the **Production Manager** faces an **economic trade-off**: does spending money on **overtime wages** ($1.5\times$), **outside subcontracting**, or **air-freight PO expediting** cost *less* than the liquidated-damage penalties and customer goodwill lost by shipping late? Plotting all options on a **Cost vs. OTD Pareto Frontier** makes the trade-off transparent for leadership.

### Key Calculations
$$\text{Overtime Cost} = \sum_{w} \text{OT Hours}_w \times \text{OT Burdened Rate}_w$$

$$\text{Subcontract Premium} = \sum_{w} \text{Subcontract Hours}_w \times \max\big(0,\ \text{Subcontract Rate}_w - 0.5 \times \text{Internal Rate}_w\big)$$

$$\text{Incremental Spend} = \text{Overtime Cost} + \text{Subcontract Premium} + \sum_{p \in \text{Used Expedited POs}} \text{Expedite Fee}_p$$

$$\text{Net Financial Benefit} = \big(\text{Baseline Penalty Exposure} - \text{Scenario Penalty Exposure}\big) - \text{Incremental Spend}$$

### Scenario 6A — Choosing Between Targeted Overtime (`81.2% OTD`) and Full Recovery (`93.8% OTD`)
- **Action**: Inspect the **Side-by-Side Strategy Trade-Off Matrix** on **Levelling & trade-offs**, then click **Recover** in the sidebar.
- **What the 7-Strategy Matrix shows**:

| Strategy | OTD % | Late Jobs | Late Days | Extra Cost | Penalties Saved | Net Financial Gain | Verdict |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `0. Base Schedule (As-Is)` | 50.0% | 8 | 52 | \$0 | \$0 | \$0 | Baseline |
| `4. Combined Lean Levers ($0)` | **68.8%** | 5 | 19 | **\$0** | **\$18,450** | **+\$18,450** | **Best Zero-Cost & Best ROI** |
| `5. Lean + Targeted Overtime` | **81.2%** | 3 | 14 | \$15,634 | \$20,700 | **+\$5,066** | Net-positive OT step |
| `6. Full Recovery (Lean + Expedite + OT/Sub)` | **93.8%** | **1** | **3** | \$28,760 | \$30,000 | **+\$1,240** | **Max Customer OTD** |

- **Decision Insight**:
  - If plant cash budget is frozen, choose **Option 4 (`$0 Lean`)** for an instant `+\$18,450` bottom-line protection.
  - If customer OTD is paramount (e.g., protecting flagship rail & hospitality accounts `CO-2405` and `CO-2409`), choose **Option 6 (`Recover`)**: even after paying PO air-freight expedite fees + targeted OT + overflow subcontracting (`\$28,760`), the plant **still comes out `+\$1,240` ahead** against contractual penalties while hitting **`93.8%` OTD** (`15` of `16` orders on time)!

### Scenario 6B — Stress-Testing a Supplier Delay (`What-If`)
- **Action**: Click **Base**, then in **Sidebar → 4. Supply Risk What-If**, set **Supplier slips (+) or recovers (-)** to **`SUP-07 Solstice Outdoor Displays`** and slide to **`+10 days`**.
- **What you see**: Penalty exposure jumps by **`+\$3,750`** (from `\$31,650` to `\$35,400`) because all three Digital Totem orders (`CO-2405`, `CO-2411`, `CO-2416`) slip by 10 days—quantifying exact justification to dual-source or pre-expedite air freight with `SUP-07`.

---

## Step 7: ERP Transaction Hygiene, Alerts & Weekly Production Action Log

### Where in the App
- **Workforce & ERP** (bottom table: **ERP Transaction Hygiene & Manufacturing Variances**)
- **Alerts & actions** tab + **Data & exports** tab.

### Operational Concept
Accurate finite scheduling depends on **clean ERP state** (SAP PP `COGI` / Epicor Kinetic Job Closing). Unposted shipments overstate floor WIP and block customer invoicing (**Cash** pillar); missing clock-outs and uninvestigated labour/scrap variances corrupt routing standard hours (**Cost** pillar). Finally, closing the planning loop requires turning analytical findings into **named, due-dated actions** reviewed every week with Purchasing, Engineering, Sales/CS, and Supervision, then distributing standardized packs.

### Key Calculations
$$\text{ERP Exception Age (days)} = \text{As-Of Date} - \text{Created Date}, \quad \text{Overdue} \iff \text{Age} > \text{ERP Max Age Days (3d)}$$

- **Alert Priority Ranking**: Sorted deterministically by `(Severity Rank [Critical → Warning → Info], Due Date ascending, Financial Impact descending)`.

### Scenario 7A — Clearing Month-End WIP & Locking the Weekly Action Pack
- **Action**:
  1. Check **Workforce & ERP → ERP items to clear**: spot `3` overdue items (`>3 days`), led by `ERP-401` (`CO-2400A` shipped 6 days ago, **`\$4,550` unposted completion** blocking invoicing) and `ERP-402` (`CO-2401` welding `+8.5h` / `\$697` labour variance).
  2. Switch to **Alerts & actions**, filter `Severity = Critical`, and click **Add top critical and warning alerts to the action log**. Edit owners or statuses directly in the **Action Log** table.
  3. Open **Data & exports** and download:
     - **📊 Formatted Excel Report (`.xlsx`)** for detailed planner/buyer follow-up.
     - **📄 Schedule & Trade-Off Pack (`.pdf`)** for the weekly Operations & Sales alignment meeting.
     - **Tier 2 board (PDF)** for tomorrow morning's 06:00 shop-floor stand-up.
     - **🔌 Power Query / Power BI (`.xlsx`)** if feeding corporate BI dashboards (`tbl_master_schedule`, `tbl_tradeoff_matrix`, `tbl_alerts`, etc.).

---

## Working with FlowLine Materials Planner

When material is planned in FlowLine, run the two apps as one loop each Monday:

1. **FlowLine → Data & exports → material_status.csv.** Load it here with the shop data. The header's suite line
   says how many orders FlowLine gates; **Material & sub-assemblies** shows *Material dates from: FlowLine* per order.
2. Plan as usual (steps 2 to 6), then publish the plan version on **Plan versions**.
3. **Data & exports → production_schedule.csv** back to FlowLine. FlowLine moves each project's build start and
   length to this schedule, so its need dates, PO messages and inventory landing follow real capacity.
4. Watch two alerts: *FlowLine material status is from …* (the file is more than a week old) and *FlowLine projects
   are not orders here* (job numbers differ between the apps; use one job number in both).

## Using Your Own Factory Data

1. In **Sidebar → Data**, select **Upload Excel or CSV** and click **Download blank .xlsx template**.
2. Populate your orders, multi-level BOM, open POs, work centres, and routings (see [data-format.md](data-format.md) and [erp-mapping.md](erp-mapping.md) for SAP PP & Epicor Kinetic field mappings).
3. Drag and drop your `.xlsx` file (or `.csv` files) into the sidebar uploader — the **Data Health** panel in **Data & exports** automatically validates every ID reference and runs the entire scheduling, levelling, and trade-off engine on your live plant data.
