# Order Promise

Order Promise adds the front end of the planner's job: take a customer order, check it, give a promise date the plan
can keep, confirm it, follow the order to shipment and close it. It sits in the **Order promise** tab (Order intake,
Promise desk, Order book, Confirmations, Close-out, Delivery KPIs) and reuses the finite-capacity schedule and the
Planning workbench.

Built in two steps: Step A (Order intake, Promise desk, Order book, demo scenarios 1–3) and Step B (Confirmations and
re-promise, Close-out with `wo_actuals`, Delivery KPIs, demo scenario 4).

## Design decisions (agreed 29 Nov 2026)

1. **Sales orders and work orders are separate.** `sales_orders` and `order_lines` are the customer side. A line
   made to order becomes a work order (a row in `orders`) only when its promise is booked; `order_lines.work_order_id`
   is that work order. A line filled from stock never becomes a work order. The scheduler is unchanged.
2. **Material reservation goes through the file exchange.** The two apps only exchange files, so there is no live
   reservation in FlowLine. A booked line appears in `production_schedule.csv` like any other job, and FlowLine
   treats it as demand once it loads that file. A true reservation needs FlowLine to accept new jobs from that file
   (a follow-up in FlowLine). The acceptance test "accepting a promise reserves materials in FlowLine" therefore
   holds *via the next file exchange*.
3. **The Promise desk reuses the Planning workbench.** CTP asks the same engine as the urgent order check (finite
   capacity, frozen jobs untouched, overtime). Accept books the order as a workbench draft, proposed by the planner
   and approved by someone else, so promises go through the same approval as any other plan change.
4. **Close-out actuals** (produced quantity, actual hours, material issued per work order) come from the
   `wo_actuals` table in the sample data and the upload format.
5. **Two steps**, as above.

## Data

New tables (all in the upload workbook and the blank template; see [data-format.md](data-format.md)):

| Table | One row per | Notes |
| --- | --- | --- |
| `customers` | customer | `priority_class` A/B/C, `standard_lead_days`, `pack_ship_days` |
| `sales_orders` | order header | customer, PO number, order and requested dates, ship-to, status |
| `order_lines` | order line | item, qty, requested and promise dates, `promise_method` (ATP/CTP/Manual), `work_order_id`, status, `shipped_date` |
| `promise_log` | promise or re-promise | old and new date, reason code, the plan version or workbench draft it was booked with |
| `order_events` | status change | Entered (with the validation errors found), Validated, Promised, Re-promised, Confirmed, Closed, … with user and note |
| `wo_actuals` | finished work order | release and completion dates, quantity produced, actual hours, material issued at standard cost |

`items` gains `product_family` (routing family of a finished item), `make_to` (Stock or Order), `pack_size` and
`obsolete`. Settings gain `order_release_buffer_days` and `default_pack_ship_days`.

In the app the order tables start from the loaded data and are then kept in SQLite per company (like actions and
overrides); **Order book → Reset the order book** puts them back.

## Logic (`shopfloor.order_promise`)

**Validation.** Errors block a promise; warnings let it through with a flag: unknown customer, ship-to differs from
the default; unknown item, no BOM or routing, obsolete or new item; quantity not above 0 or not a multiple of the
pack size, above 3x the item's average order; requested date before the order date or inside the customer's
standard lead time; duplicate customer PO, same item and quantity within 7 days; routing work centre missing,
purchased component without a lead time.

**Dates.** A promise date is the ship date given to the customer. A work order must finish `pack_ship_days` working
days earlier, so its `due_date` is that latest finish. A date that can be met early is promised as the requested
date, never earlier.

**ATP** (items made to stock). Projected stock per day = on hand + free purchase orders + stock work orders − lines
already promised from stock. *Uncommitted* on a day is the minimum projected balance from that day on, so a new
promise never takes stock a later promise needs.

**CTP** (items made to order, or the shortfall of a stock item). A trial work order is added at the lowest priority
(it uses capacity nobody else needs, so no other order moves) and held for the order release buffer. Material
comes from the plan's MRP: each operation waits for the material it consumes. Promise = finish + pack and ship days.

**Levers** when CTP misses the requested date, each with its cost (extra spend and change in penalty exposure), the
orders that slip and any confirmed promise it would break:

- *Split shipment*: what stock covers now on the requested date, the rest when made.
- *Overtime*: on the work centres where the trial work order waits (each work centre's weekly overtime limit spread
  over the weekdays). When that is not enough, the work order is pulled ahead and overtime goes where the orders that
  slip wait, so they keep their dates.
- *Pull ahead*: raise the work order's priority (A customers up to top rank, B customers to high priority, C
  customers not at all). Orders that slip are listed; the lever is flagged when any of them is confirmed or from the
  same or a higher customer class.

The recommended option is the cheapest one that meets the requested date without breaking a confirmed promise;
otherwise the CTP date.

**Booking.** Accept writes the promise to each line (a split becomes two lines), a `promise_log` row and an
`order_events` row. If any line needs capacity, its actions (the work order and any lever) are saved as a workbench
draft and proposed; the work order joins the plan when the draft is approved. If the draft is rejected, the line goes
back to Validated for a new promise.

**Order book.** All open lines with their status (moved on by the work order's progress once confirmed), booking
state (From stock, Awaiting approval, In plan), scheduled finish and planned ship date. A line is *at risk* when its
planned ship date passes its promise date, with the cause (material or capacity).

**Re-promise.** An at-risk line is re-promised (Order book) to its planned ship date with a reason code: Capacity,
Material shortage, Customer change, Quality hold, Engineering change or Other. Each re-promise writes a `promise_log`
row (old date, new date, reason) and a *Re-promised* event.

**Confirmations.** An order needs a confirmation when a line is Promised, and a revised one when a line was re-promised
after its last confirmation (read from the order of the events). The app drafts a one-page PDF and a plain-text email
(PO, lines, quantity, requested and promised date per line, split shipments line by line); the planner sends it from
their own mail and marks it sent, which moves Promised lines to Confirmed.

**Close-out.** Every shipped line waits for close-out. For a line with a work order the check reads `wo_actuals` and
flags: quantity produced vs ordered off by more than 2%; actual hours vs routing hours (setup + run × quantity, top
routing plus routed sub-assemblies) off by more than 10%; material issued vs the BOM's rolled standard cost × quantity
produced off by more than 5%; no actuals reported; still open more than 7 days after shipping. Close moves the line
to Closed; a flagged line needs a note.

**Delivery KPIs** (lines shipped in the chosen period):

| KPI | Formula | Target |
| --- | --- | --- |
| On-time delivery to promise | lines shipped on or before the promise date ÷ lines shipped | 95% |
| On-time delivery to request | lines shipped on or before the requested date ÷ lines shipped | 85% |
| Production lead time | average of completion − release, working days (`wo_actuals`), also by item family | per family |
| Promise accuracy | lines never re-promised for an internal reason (all codes except Customer change) ÷ lines shipped | 90% |
| Order entry accuracy | orders with zero validation errors on first entry ÷ orders entered (order date in the period) | 98% |
| Quoted lead time | average of promise date − order date, calendar days | track only |

Lines shipped after the requested date are split by cause for the Pareto: the last re-promise reason; otherwise
*Missed the promise* (shipped after the promise) or *Promised later than requested* (quoted late, kept). The weekly
trend groups by ship week.

**Breakdowns.** The Planning workbench has a *Work centre down (breakdown)* change: a work centre at 0% (or a
reduced %) for a date range, written as capacity calendar rows. Approved, it is part of the plan in force, so the
order book shows the lines it pushes past their promise.

## Demo scenarios in the sample data

The sample (Northstar Custom Signs & Graphics, fictional) has 20 customers (4 A, 8 B, 8 C) and about 600 order lines
from 1 Sep 2026: shipped and closed history, the 16 open work orders as order lines, open stock allocations, and new
orders waiting at intake. One free acrylic PO (`PO-8820`, 1 Dec) is added; it lands on the day the unordered acrylic
would, so the existing schedule does not change.

1. **ATP hit** — `SO-5201`, Lakeshore Dental Group: 12 sidewalk A-frames from stock, promised for the requested
   date.
2. **CTP with material wait** — `SO-5202`, Starling Bakery Cafes (C): 14 campaign kits. The acrylic sheet PO lands
   on 1 Dec, so the promise (7 Dec) is set by material; overtime would cost about $5,200 and still miss the request.
3. **CTP with capacity clash and levers** — `SO-5203`, Pinehurst Grocery Co (A): a rush order of 10 campaign kits for
   3 Dec. Free capacity gives 7 Dec. Pulling it ahead with overtime on CNC (WC-02) meets the date for about $3,600
   with no promise broken; pulling it ahead alone costs no overtime but breaks Clearwater Municipal Parks' confirmed
   promise (+$2,000 penalty exposure).

4. **At risk and re-promise** — in the Planning workbench, record *WC-02 down 24–27 Nov (CNC spindle failure)* and
   approve it. Three confirmed lines go past their promise: Summit Trail Hospitality (CO-2409), Redwood Financial Plaza
   (CO-2411) and Clearwater Municipal Parks (CO-2414). In the Order book, re-promise them with reason *Capacity*;
   Confirmations then lists three revised confirmations to download and send.

History for the KPIs and close-out: about 560 shipped lines from 1 Sep, their promise log (first promises and
re-promises with reason codes), entry events (about 5% of orders had errors on first entry) and actuals for every
finished work order, a few outside the close-out tolerances.

Intake also shows deliberate entry errors: an unknown item (`SO-5204`), a duplicate customer PO (`SO-5205`), a
negative quantity (`SO-5206`), and an obsolete item with a quantity that is not a multiple of the pack size
(`SO-5207`).
