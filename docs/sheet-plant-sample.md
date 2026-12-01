# Second sample company: Cedarline Box Co. (corrugated sheet plant)

Pick it in the sidebar under **Sample company**. Everything in the app runs on it: the scheduler, the Planning
workbench, Order Promise, the SQDCC board, the skills matrix, and the new **Changeovers** tab. The sign shop sample
(Northstar Custom Signs & Graphics) is unchanged. All names, speeds and figures are fictional and illustrative.

Built from the sheet plant spec (Claude Doc "corrugated sheet plant sample data spec"). Decisions agreed on
1 Dec 2026: fit the plant into the existing tables; count setups from the changeover matrix and the actual run order,
while the scheduler keeps planning capacity with average setups; add a workbench change to move an operation to an
alternate work centre; build in two steps; name the plant Cedarline Box Co. (Maplecrest is a customer in the sign
shop sample).

## The plant

| Work centre | Type | Rated speed | Crew | Notes |
| --- | --- | --- | --- | --- |
| FFG-1 | Flexo folder-gluer, 2-colour, 66 in | 12,000 /h | 3 | RSC and HSC boxes; blanks up to 66 in |
| FFG-2 | Flexo folder-gluer, 4-colour, 50 in | 10,000 /h | 3 | printed RSC; blanks up to 50 in |
| RDC-1 | Rotary die cutter, 3-colour | 8,000 /h | 3 | die-cut trays and mailers |
| FDC-1 | Flatbed die cutter | 4,000 /h | 2 | displays, partitions |
| SFG-1 | Specialty folder-gluer | 6,000 /h | 2 | crash-lock bottoms, displays |
| PRT-1 | Partition assembler | 3,000 /h | 2 | partition sets |
| BND-1 | Bundling, strapping, palletizing (2 lines) | 15,000 /h | 1 | everything |

Two 8-hour shifts Monday to Friday, up to 8 hours of Saturday overtime a week, planned maintenance 2 hours per
machine on Friday's second shift. 24 operators with a skills matrix (3 or 4 = setup-qualified).

**Routings:** RSC 1–2 colour and HSC = FFG-1 → BND-1; RSC 3–4 colour = FFG-2 → BND-1; die-cut tray = RDC-1 → BND-1;
die-cut mailer = RDC-1 → SFG-1 → BND-1; display = FDC-1 → SFG-1 → BND-1; partition set = FDC-1 → PRT-1 → BND-1.

## Data and where it lives

| Spec item | In the app |
| --- | --- |
| 40 customers (6 A, 14 B, 20 C; 5 large accounts take about 40% of volume) | `customers` |
| About 300 SKUs: style, flute, board grade, liner, colours, inks, die, plate set, size, ups | `items` + `sku_specs` (new) |
| Combined board sheets (3-day lead time from the board mill, 5% overs) | purchased items `SHT-*`; per-job sheet POs = sheet receipts |
| Dies (7–10 days) and plate sets (5 days) | purchased items `DIE-*`, `PLT-*` (nominal quantity per piece); a new die on order = a PO pegged to its work order |
| About 1,700 order lines: 12 weeks of history and about 230 open work orders, 15% rush | `sales_orders`, `order_lines`, `orders`, `promise_log`, `order_events` |
| Shipments: ship date, quantity shipped vs ordered | `order_lines.shipped_date`, `shipped_qty` (new) |
| Production log: setup and run minutes, good and waste pieces, operator per run | `job_log` (new, 3,252 runs) |
| Downtime (630 events) | `shift_log` (one row per event, so the Pareto counts each) |
| Quality (60 events) | `quality_events` |
| Changeover matrix | `changeover_matrix` (new) |
| Print stations and blank size per machine | `work_centers.max_colours`, `max_blank_in` (new) |

**Planted problems:** FFG-2 feed jams spike in the humid weeks of September; RDC-1 runs in due-date order; the
largest customer (Harbor Foods) sends 3-day orders every Monday, overloading FFG-1; two new dies arrive late; glue
failures on SFG-1 trace to glue lot GL-2611; no setup-qualified operator for SFG-1 on the afternoon shift.

## Changeovers (setup minutes from the matrix)

Setup = the sum of what changes between one job and the next on that machine:

| Element | FFG-1/2 | RDC-1 | FDC-1 | SFG-1 |
| --- | --- | --- | --- | --- |
| Same SKU (repeat run, only this) | 5 | 5 | 5 | 5 |
| Box size | 15 | 15 | 10 | 20 |
| Flute (B, C, E) | 10 | 10 | 5 | 10 |
| Single ↔ double wall (instead of flute) | 20 | 20 | 10 | 15 |
| Print plates, per station the next job prints with | 10 | 12 | – | – |
| Ink wash-up per new ink replacing a lighter one (or a clean station) | 8 | 8 | – | – |
| Ink wash-up per new ink replacing a darker one | 20 | 20 | – | – |
| Die change | – | 25 | 30 | – |
| New tooling, first run (approval of the first good piece) | 30 | 30 | 30 | – |

Inks both jobs use stay on their station (no wash-up).

**Sequencing levers** (Changeovers tab, one machine-week): colour campaign, size wheel, flute and wall blocks, shared
dies, combined, and combined within each due day (the due-date guard). Each is simulated on the machine's week with
the matrix setups; the guard checks the day each job must leave the machine (due date minus one day per later
operation). A lever that would make a job late shows the trade-off and needs a tick before it goes into the draft.
Applying pins each job on that machine to its simulated start day, as a workbench draft. The scheduler keeps planning
capacity with average setups, so the minutes saved show as capacity freed.

**Alternate work centre:** *Move an operation to another work centre* (workbench change `move_wc`) runs the job on a
machine of the same department that has enough print stations and takes the blank (RSC blank = 2 × (length + width)
+ 1.5 in), at that machine's own speed and setup.

## Plant KPIs (Shop floor (SQDCC) tab)

| KPI | Formula | Target | Sample, last 4 weeks |
| --- | --- | --- | --- |
| OTIF | orders shipped on time (every line by its promise) and in full (shipped ≥ ordered) ÷ orders shipped | 95% | 81.3% (on time 85.9%, in full 93.7%) |
| Average lead time | ship date − order date, working days | ≤ 7 | 6.9 |
| Average setup time | setup minutes ÷ setups, per machine | FFG 25, RDC 35 min | FFG-1 38.9, FFG-2 83.8, RDC-1 70.1 |
| Uptime | (scheduled − downtime) ÷ scheduled minutes | 88% | 92.7% |
| Waste % | waste ÷ (good + waste) pieces | ≤ 4% | 2.68% |
| Labour productivity | good pieces ÷ direct labour hours (run + setup × crew) | trend up | 1,335 |
| Overtime % | overtime ÷ regular hours | ≤ 5% | 1.0% |

The Workforce & ERP tab now flags shifts without a setup-qualified operator per running machine.

## Demo scenarios (as the sample is built)

1. **Cut setup time on RDC-1** — Changeovers, RDC-1, week of 30 Nov: 13 jobs, 940 setup minutes in plan order. The
   combined sequence needs 856 (84 minutes, 8.9% less) with no job made late; the guarded sequence saves 10 minutes.
   Over the 57 days of history RDC-1's due-date order cost 7.6% more setup than the combined sequence (24,708 vs
   22,963 minutes). The spec expected about 40%: with the spec's matrix, die and plate changes, which no sequence
   avoids, are most of every RDC-1 setup.
2. **Monday rush** — Harbor Foods' 18 rush orders overload FFG-1 in the week of 23 Nov (peak load 100%); 7 other
   jobs finish a day past their promise (9 late orders in the plan with the two late dies). Changeovers, FFG-1: 5 of
   the 7 can run on FFG-2 (BX-0037 and BX-0038 need blanks over 50 in). Moving them: late orders 9 → 4, no extra
   spend. The overtime alternative (4 h a day Monday to Saturday on FFG-1): 9 → 2 for $1,555.
3. **Late die** — DIE-0215 (Pine Cosmetics, SO-71184, promised 27 Nov, now ships 2 Dec) and DIE-0213 (Willow
   Housewares, SO-71176, promised 30 Nov, now ships 4 Dec) arrive after their orders' promise dates. The Order book
   flags both (cause: Material, the die's PO); re-promise with *Material shortage* and send the revised
   confirmations.
4. **Feed jams on FFG-2** — the downtime chart (Shop floor, FFG-2) shows feed jams as the top cause: 4,930 of
   8,700 downtime minutes over 12 weeks, 4,125 of them in the three humid weeks from 7 Sep. Record a sheet storage and
   conditioning countermeasure with an owner and a due date in the tracker below the chart.
