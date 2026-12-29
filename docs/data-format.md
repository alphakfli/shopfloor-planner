# Data Format Reference

ShopFloor Planner reads either **one multi-sheet `.xlsx` workbook** (one sheet per table below) or **a set of `.csv` files** named `orders.csv`, `items.csv`, `bom.csv`, etc.

Download a ready-to-fill blank workbook from the sidebar (**Download blank .xlsx template**) or generate one via `shopfloor template shopfloor_template.xlsx`.

## `settings`

| Setting | Default | Description |
| --- | --- | --- |
| `company` | `Northstar Custom Signs & Graphics` | Company or plant display name |
| `as_of_date` | `2026-11-23` | Planning snapshot date (YYYY-MM-DD) |
| `currency` | `$` | Currency symbol for cost and revenue displays |
| `horizon_weeks` | `8` | Finite scheduling horizon in weeks |
| `ot_multiplier` | `1.5` | Overtime cost multiplier vs base wage |
| `subcontract_markup` | `1.35` | Subcontract rate multiplier when not specified |
| `target_otd_pct` | `95.0` | Customer on-time delivery target (%) |
| `target_fpy_pct` | `97.0` | First-pass yield quality target (%) |
| `target_attainment_pct` | `95.0` | Daily schedule attainment target (%) |
| `target_productivity_pct` | `96.0` | Earned vs actual labour productivity target (%) |
| `max_util_pct` | `92.0` | Work centre overload warning threshold (%) |
| `past_due_arrival_days` | `7` | Assumed days from today for past-due POs to arrive |
| `erp_max_age_days` | `3` | Max age in days before an open ERP exception turns overdue |
| `shop_day_start_hour` | `6.0` | Day shift start hour (24h) |
| `shop_now_hour` | `12.0` | Current clock hour for intra-shift attainment |
| `levelling_min_priority` | `3` | Minimum priority tier eligible for slack levelling (e.g. 3) |
| `levelling_min_slack_days` | `7` | Minimum slack workdays required before levelling defers an order |
| `levelling_defer_fraction` | `0.6` | Fraction of excess slack deferred when levelling (0..1) |
| `levelling_max_defer_days` | `8` | Max working days a flexible job may be deferred by levelling |
| `levelling_safety_buffer_days` | `5` | Minimum working days buffer preserved before due date |
| `rebalance_assist_factor` | `0.35` | Cell output boost fraction per extra cross-trained assist operator |
| `overtime_trigger` | `late_or_risk` | When overtime activates: late_or_risk | priority_1_2 | any_queue |
| `overtime_risk_buffer_days` | `2` | Buffer days before due date below which late_or_risk triggers OT |
| `frozen_days` | `3` | Frozen horizon working days protected when locking to a published plan |
| `order_release_buffer_days` | `1` | Order Promise: working days from today before a new work order can start |
| `default_pack_ship_days` | `1` | Order Promise: working days from finish to shipment when the customer has none |

## `orders`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `order_id` | `str` | *(blank)* | Unique customer order / job number (e.g. CO-2401) |
| `customer` | `str` | *(blank)* | Fictional customer account name |
| `project_name` | `str` | *(blank)* | Short description of the make-to-order job |
| `item_id` | `str` | *(blank)* | Top-level finished item ID in items |
| `product_family` | `str` | *(blank)* | Routing family for top-level assembly |
| `colour_group` | `str` | `Standard White` | Coating / print setup family used to batch changeovers |
| `qty` | `float` | `1.0` | Ordered quantity in finished units (> 0) |
| `priority` | `int` | `2` | 1 = Critical / Rush, 2 = High, 3 = Standard, 4 = Flexible |
| `order_date` | `date` | *(blank)* | Date customer order was booked |
| `design_ready_date` | `date` | *(blank)* | Date technical drawings / print proofs are approved |
| `design_approved` | `bool` | `True` | True if engineering / artwork sign-off is complete |
| `planned_release_date` | `date` | *(blank)* | Target date to release job traveller to shop floor |
| `due_date` | `date` | *(blank)* | Customer required ship / installation date |
| `actual_finish_date` | `date` | *(blank)* | Actual completion/ship date for Completed orders |
| `sell_price` | `float` | `0.0` | Total contract sell value |
| `penalty_per_day` | `float` | `0.0` | Late delivery liquidated damages per calendar day late |
| `status` | `str` | `Open` | Open | Released | In progress | Completed |
| `from_seq` | `int` | `10` | Current active routing sequence step (10 if not started) |
| `current_op_pct_complete` | `float` | `0.0` | 0..99 % already completed on current from_seq step (WIP) |
| `notes` | `str` | *(blank)* | Planner notes |

## `items`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `item_id` | `str` | *(blank)* | Unique part or assembly ID |
| `description` | `str` | *(blank)* | Part or sub-assembly description |
| `item_type` | `str` | `Buy` | Make (in-house assembly) or Buy (purchased raw material / component) |
| `uom` | `str` | `EA` | Unit of measure (EA, SET, SHEET, M, KIT) |
| `lead_time_days` | `int` | `7` | Purchasing lead time (or fallback offset if unrouted Make item) |
| `std_cost` | `float` | `0.0` | Standard unit cost |
| `on_hand` | `float` | `0.0` | Unrestricted stock currently in warehouse |
| `safety_stock` | `float` | `0.0` | Target buffer stock for common / repeat items |
| `long_lead` | `bool` | `False` | True if long-lead component requiring early procurement tracking |
| `primary_supplier_id` | `str` | *(blank)* | Default supplier ID for Buy items |
| `expedite_fee` | `float` | `0.0` | Typical air-freight / rush fee to pull in an unplaced order |
| `expedite_save_days` | `int` | `0` | Days saved when expediting a new order |
| `product_family` | `str` | *(blank)* | Order Promise: routing family a finished item is made with (blank = taken from orders) |
| `make_to` | `str` | `Order` | Order Promise: Stock (shipped from stock, ATP) or Order (made per order, CTP) |
| `pack_size` | `int` | `1` | Order Promise: order quantity must be a whole multiple of this |
| `obsolete` | `bool` | `False` | Order Promise: True if the item should no longer be sold (warning at intake) |

## `bom`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `parent_item` | `str` | *(blank)* | Parent Make item ID |
| `component_item` | `str` | *(blank)* | Child Make or Buy component item ID |
| `qty_per` | `float` | `1.0` | Net quantity required per 1 unit of parent (> 0) |
| `scrap_pct` | `float` | `0.0` | Expected process scrap allowance (%) |
| `consume_at_seq` | `int` | `10` | Parent routing seq where this component/sub-assembly is needed |
| `notes` | `str` | *(blank)* | BOM engineering note |

## `suppliers`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `supplier_id` | `str` | *(blank)* | Unique supplier code |
| `name` | `str` | *(blank)* | Fictional supplier name |
| `category` | `str` | *(blank)* | Commodity category |
| `country` | `str` | `CA` | Country code |
| `lead_time_days` | `int` | `14` | Typical quoted lead time (days) |
| `otd_pct` | `float` | `92.0` | Historical on-time delivery (%) |
| `quality_ppm` | `float` | `800.0` | Defective parts per million |
| `expedite_capable` | `bool` | `True` | Whether supplier supports rush / expedite slots |
| `payment_terms` | `str` | `Net 45` | Standard payment terms |

## `purchase_orders`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `po_number` | `str` | *(blank)* | Purchase order number |
| `po_line` | `int` | `1` | PO line number |
| `supplier_id` | `str` | *(blank)* | Supplier ID |
| `item_id` | `str` | *(blank)* | Purchased item ID |
| `order_id` | `str` | *(blank)* | Pegged customer order_id (blank if free stock replenishment) |
| `qty_open` | `float` | `0.0` | Open quantity remaining to receive |
| `unit_price` | `float` | `0.0` | PO unit price |
| `order_date` | `date` | *(blank)* | PO placement date |
| `promised_date` | `date` | *(blank)* | Supplier current promised delivery date |
| `expeditable` | `bool` | `False` | True if supplier can pull this PO line forward for a fee |
| `expedite_cost` | `float` | `0.0` | Extra fee / air-freight cost to pull this PO line in |
| `days_saved_if_expedited` | `int` | `0` | Calendar days earlier the PO arrives if expedited |

## `work_centers`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `wc_id` | `str` | *(blank)* | Work centre code (e.g. WC-01) |
| `name` | `str` | *(blank)* | Work centre name |
| `department` | `str` | *(blank)* | Shop department |
| `machines` | `int` | `1` | Number of parallel stations / machines (>= 1) |
| `shifts_per_day` | `int` | `2` | Active shifts per day (1=Day, 2=Day+Afternoon, 3=24h) |
| `hours_per_shift` | `float` | `8.0` | Paid productive hours per shift (> 0) |
| `days_per_week` | `int` | `5` | Standard operating days per week (5=Mon-Fri, 6=Mon-Sat, 7=Mon-Sun) |
| `efficiency_pct` | `float` | `90.0` | Historical OEE / labour efficiency factor (%) |
| `hourly_rate` | `float` | `65.0` | Standard burdened internal rate per hour |
| `ot_hourly_rate` | `float` | `92.0` | Overtime burdened rate per hour |
| `max_ot_hours_week` | `float` | `24.0` | Maximum weekday/Saturday overtime hours per week |
| `campaign_mode` | `str` | `none` | Setup campaign key: none | colour | family_colour |
| `campaign_setup_factor` | `float` | `1.0` | Setup multiplier when consecutive jobs match campaign_mode (e.g. 0.35) |
| `subcontract_capable` | `bool` | `False` | True if overflow hours can be subcontracted |
| `subcontract_rate_hr` | `float` | `115.0` | External vendor cash cost per standard hour outsourced |
| `subcontract_lead_days` | `int` | `4` | Calendar days for outside vendor turnaround + transit |
| `subcontract_max_hrs_week` | `float` | `24.0` | Maximum hours per week external vendor can accept |
| `min_operators_shift` | `int` | `2` | Minimum qualified operators needed per active shift |
| `max_colours` | `int` | `0` | Print stations (0 = not a printing machine / no check) |
| `max_blank_in` | `float` | `0.0` | Longest blank the machine takes, inches (0 = no check) |

## `routings`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `product_family` | `str` | *(blank)* | Product family OR Make sub-assembly item_id (e.g. SUB-CAB-ALU) |
| `seq` | `int` | `10` | Operation sequence number (10, 20, 30...) |
| `wc_id` | `str` | *(blank)* | Work centre performing the operation |
| `operation` | `str` | *(blank)* | Operation description |
| `setup_hours` | `float` | `1.0` | Changeover / setup hours |
| `run_hours_per_unit` | `float` | `1.0` | Machine / station run hours per unit |
| `labour_hours_per_unit` | `float` | `1.0` | Direct operator hours per unit |
| `max_parallel` | `int` | `1` | Max parallel machines one job can occupy at once on this step (>= 1) |
| `transfer_batch_days` | `int` | `0` | Cure / dry / queue calendar lag days after step finishes |
| `crew_size` | `int` | `0` | People on this step while it runs (0 = the work centre's min_operators_shift) |

## `capacity_calendar`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `date` | `date` | *(blank)* | Exact calendar date for holiday, PM, or Saturday overtime (optional if week_start set) |
| `week_start` | `date` | *(blank)* | Optional Monday of week if applying a week-wide availability % |
| `wc_id` | `str` | `ALL` | Work centre ID or ALL for plant-wide calendar rule |
| `day_type` | `str` | `Working` | Working | Holiday | Maintenance | Overtime_Shift |
| `available_pct` | `float` | `100.0` | Percentage of normal daily/weekly regular capacity available (0 for Holiday) |
| `overtime_hours` | `float` | `0.0` | Extra Saturday/weekend overtime hours unlocked on this specific date |
| `reason` | `str` | *(blank)* | Reason (Statutory holiday, PM shutdown, Saturday OT shift) |

## `overrides`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `override_id` | `str` | *(blank)* | Manual planner override ID (e.g. OVR-01) |
| `order_id` | `str` | *(blank)* | Customer order ID to pin or prioritize |
| `wc_id` | `str` | *(blank)* | Specific work centre ID to pin on (blank = applies to whole order) |
| `pinned_date` | `date` | *(blank)* | Earliest/target date supervisor pinned this job/step to start |
| `priority_rank` | `int` | `1` | Dispatch rank among pinned jobs (1 = runs first) |
| `allow_overtime` | `bool` | `False` | Force-enable overtime for this order even if global OT is 0 |
| `note` | `str` | *(blank)* | Supervisor / scheduler reason for manual lock |
| `active` | `bool` | `True` | True if this manual override is active |

## `operators`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `operator_id` | `str` | *(blank)* | Employee badge ID |
| `name` | `str` | *(blank)* | Fictional employee name |
| `shift` | `str` | `Day` | Assigned shift (Day, Afternoon, Night) |
| `home_wc_id` | `str` | *(blank)* | Primary home work centre |
| `hourly_wage` | `float` | `32.0` | Base hourly rate |
| `active` | `bool` | `True` | True if currently available for scheduling |

## `skills`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `operator_id` | `str` | *(blank)* | Employee badge ID |
| `wc_id` | `str` | *(blank)* | Work centre ID |
| `skill_level` | `int` | `0` | 0=Untrained, 1=Trainee, 2=Assisted, 3=Independent, 4=Lead/Trainer |

## `shift_log`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `date` | `date` | *(blank)* | Production date |
| `shift` | `str` | `Day` | Shift name |
| `wc_id` | `str` | *(blank)* | Work centre ID |
| `order_id` | `str` | *(blank)* | Primary order worked |
| `planned_hours` | `float` | `0.0` | Scheduled standard hours |
| `earned_hours` | `float` | `0.0` | Earned standard hours completed |
| `actual_hours` | `float` | `0.0` | Actual clocked operator/station hours |
| `overtime_hours` | `float` | `0.0` | Overtime hours worked |
| `people_needed` | `int` | `0` | Operators required by plan |
| `people_assigned` | `int` | `0` | Operators present on shift |
| `downtime_min` | `float` | `0.0` | Unplanned downtime minutes |
| `downtime_reason` | `str` | *(blank)* | Downtime reason category |

## `hourly_output`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `date` | `date` | *(blank)* | Production date |
| `hour` | `int` | `6` | Hour of day (24h clock) |
| `wc_id` | `str` | *(blank)* | Work centre ID |
| `planned_hours` | `float` | `0.0` | Planned standard hours in this hour |
| `earned_hours` | `float` | `0.0` | Earned standard hours in this hour |

## `quality_events`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `event_id` | `str` | *(blank)* | Inspection / NCR ID |
| `date` | `date` | *(blank)* | Inspection date |
| `wc_id` | `str` | *(blank)* | Work centre ID |
| `order_id` | `str` | *(blank)* | Customer order ID |
| `inspected` | `int` | `0` | Units or panels inspected |
| `passed` | `int` | `0` | Units passing first time without rework |
| `defect_type` | `str` | *(blank)* | Non-conformance category |
| `rework_hours` | `float` | `0.0` | Rework hours spent |
| `scrap_cost` | `float` | `0.0` | Scrapped material cost |
| `capa_status` | `str` | `Closed` | Open | Containment | Root cause | Closed |
| `capa_owner` | `str` | *(blank)* | Person owning corrective action |
| `root_cause` | `str` | *(blank)* | Brief root cause summary |

## `safety_events`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `event_id` | `str` | *(blank)* | Safety log ID |
| `date` | `date` | *(blank)* | Event date |
| `wc_id` | `str` | *(blank)* | Work centre ID |
| `shift` | `str` | `Day` | Shift |
| `severity` | `str` | `Near miss` | Near miss | Hazard fixed | First aid | Recordable |
| `description` | `str` | *(blank)* | Observation or incident summary |
| `status` | `str` | `Closed` | Open | Closed |

## `erp_variances`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `tx_id` | `str` | *(blank)* | ERP exception / variance ID |
| `created_date` | `date` | *(blank)* | Date exception arose |
| `order_id` | `str` | *(blank)* | Customer order ID |
| `wc_id` | `str` | *(blank)* | Work centre ID |
| `kind` | `str` | *(blank)* | Unposted completion | Missing clock-out | Labour variance | Material scrap variance | BOM backflush error |
| `hours_var` | `float` | `0.0` | Standard vs actual hours variance |
| `cost_var` | `float` | `0.0` | Dollar variance or unposted value |
| `owner` | `str` | *(blank)* | Supervisor / planner responsible |
| `status` | `str` | `Open` | Open | Cleared |

## `countermeasures`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `cm_id` | `str` | *(blank)* | Countermeasure ID |
| `date` | `date` | *(blank)* | Date raised at Tier 1 / Tier 2 board |
| `tier` | `str` | `Delivery` | SQDCC pillar (Safety, Quality, Delivery, Cost, Cash) |
| `wc_id` | `str` | *(blank)* | Work centre ID |
| `issue` | `str` | *(blank)* | Missed target or bottleneck problem |
| `root_cause` | `str` | *(blank)* | 5-Why root cause |
| `countermeasure` | `str` | *(blank)* | Corrective action |
| `owner` | `str` | *(blank)* | Assigned leader |
| `due_date` | `date` | *(blank)* | Target closure date |
| `status` | `str` | `Open` | Open | In progress | Done |
| `event_id` | `str` | *(blank)* | Kaizen event the countermeasure comes from (blank = raised at the board) |
| `expected_effect` | `str` | *(blank)* | Expected effect on the KPI |

## `material_status`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `order_id` | `str` | *(blank)* | Customer order ID = FlowLine project_id (FlowLine's file uses project_id; both are read) |
| `ctb_status` | `str` | *(blank)* | FlowLine status: Clear to build | Clear by start | At risk | Late | In build |
| `material_ready_date` | `date` | *(blank)* | Date every part is available (FlowLine material-ready date) |
| `gating_part` | `str` | *(blank)* | Part that sets the material-ready date (blank = none) |
| `kit_lines_short` | `int` | `0` | Kit lines still short for builds starting soon |
| `as_of_date` | `date` | *(blank)* | FlowLine planning date of the export |

## `customers`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `customer_id` | `str` | *(blank)* | Order Promise: customer code (e.g. CU-01) |
| `name` | `str` | *(blank)* | Fictional customer name (matches orders.customer) |
| `default_ship_to` | `str` | *(blank)* | Default delivery address or site |
| `standard_lead_days` | `int` | `15` | Calendar days the customer normally allows from order to delivery |
| `priority_class` | `str` | `B` | A | B | C (A customers may pull ahead of C) |
| `pack_ship_days` | `int` | `1` | Working days from production finish to shipment |

## `sales_orders`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `order_id` | `str` | *(blank)* | Sales order number (e.g. SO-5001) |
| `customer_id` | `str` | *(blank)* | Customer code in customers |
| `po_number` | `str` | *(blank)* | Customer purchase order number |
| `order_date` | `date` | *(blank)* | Date the order was received |
| `requested_date` | `date` | *(blank)* | Delivery date the customer asked for (lines may differ) |
| `ship_to` | `str` | *(blank)* | Delivery address or site |
| `status` | `str` | `Entered` | Entered | Validated | Promised | Confirmed | Released | In production | Completed | Shipped | Closed | On hold | Cancelled |
| `entered_by` | `str` | *(blank)* | Person who entered the order |

## `order_lines`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `order_id` | `str` | *(blank)* | Sales order number in sales_orders |
| `line_no` | `int` | `1` | Line number within the order |
| `item_id` | `str` | *(blank)* | Finished item in items |
| `qty` | `float` | `1.0` | Ordered quantity |
| `uom` | `str` | `EA` | Unit of measure |
| `requested_date` | `date` | *(blank)* | Delivery date the customer asked for |
| `promise_date` | `date` | *(blank)* | Delivery date promised to the customer |
| `promise_method` | `str` | *(blank)* | ATP | CTP | Manual (blank until promised) |
| `work_order_id` | `str` | *(blank)* | Work order in orders made for this line (blank for lines filled from stock) |
| `line_status` | `str` | `Entered` | Entered | Validated | Promised | Confirmed | Released | In production | Completed | Shipped | Closed | On hold | Cancelled |
| `shipped_date` | `date` | *(blank)* | Actual ship date (blank until shipped) |
| `shipped_qty` | `float` | `0.0` | Quantity shipped (0 = not recorded; in full when it reaches qty) |
| `notes` | `str` | *(blank)* | Line note (e.g. split shipment of line 1) |

## `promise_log`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `order_id` | `str` | *(blank)* | Sales order number |
| `line_no` | `int` | `1` | Line number |
| `timestamp` | `str` | *(blank)* | When the promise was made or changed (UTC) |
| `old_date` | `date` | *(blank)* | Previous promise date (blank for the first promise) |
| `new_date` | `date` | *(blank)* | New promise date |
| `reason_code` | `str` | *(blank)* | First promise | Capacity | Material shortage | Customer change | Quality hold | Engineering change | Other |
| `plan_version` | `str` | *(blank)* | Plan version or workbench draft the promise was booked with |
| `user` | `str` | *(blank)* | Person who made the promise |

## `order_events`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `order_id` | `str` | *(blank)* | Sales order number |
| `line_no` | `int` | `0` | Line number (0 = whole order) |
| `event` | `str` | *(blank)* | Entered | Validated | Promised | Confirmed | Released | Completed | Shipped | Closed |
| `timestamp` | `str` | *(blank)* | When it happened (UTC) |
| `user` | `str` | *(blank)* | Person who did it |
| `note` | `str` | *(blank)* | Detail (e.g. reason, option chosen) |
| `errors` | `int` | `0` | Validation errors found at this event (used for order entry accuracy on Entered) |

## `wo_actuals`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `work_order_id` | `str` | *(blank)* | Order Promise close-out: work order in orders (or a closed one from history) |
| `release_date` | `date` | *(blank)* | Date the work order was released to the shop floor |
| `completed_date` | `date` | *(blank)* | Date the last operation was reported |
| `qty_produced` | `float` | `0.0` | Good quantity produced |
| `actual_hours` | `float` | `0.0` | Actual hours booked on all operations |
| `material_issued` | `float` | `0.0` | Material issued to the work order at standard cost |
| `notes` | `str` | *(blank)* | Close-out note |

## `sku_specs`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `item_id` | `str` | *(blank)* | Packaging plant: finished SKU in items |
| `customer_id` | `str` | *(blank)* | Customer the SKU is made for |
| `style` | `str` | *(blank)* | RSC | HSC | Die-cut tray | Die-cut mailer | Display | Partition set |
| `flute` | `str` | *(blank)* | B | C | E | BC (double wall) |
| `wall` | `str` | `Single` | Single | Double |
| `board_grade` | `str` | *(blank)* | Board grade (e.g. 32 ECT, 48 ECT DW) |
| `liner` | `str` | `Kraft` | Kraft | White |
| `colours` | `int` | `0` | Number of print colours (0 = unprinted) |
| `inks` | `str` | *(blank)* | Inks, comma separated, light to dark |
| `die_id` | `str` | *(blank)* | Die (tooling item) for die-cut SKUs |
| `plate_id` | `str` | *(blank)* | Print plate set (tooling item) for printed SKUs |
| `length_in` | `float` | `0.0` | Box length (in) |
| `width_in` | `float` | `0.0` | Box width (in) |
| `depth_in` | `float` | `0.0` | Box depth (in) |
| `ups` | `int` | `1` | Pieces cut from one sheet |

## `changeover_matrix`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `wc_id` | `str` | *(blank)* | Work centre |
| `element` | `str` | *(blank)* | same_sku | size | flute | wall | plate_per_station | ink_light_to_dark | ink_dark_to_light | die | new_tooling |
| `minutes` | `float` | `0.0` | Minutes this change element adds to a setup on this work centre |

## `job_log`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `job_id` | `str` | *(blank)* | Production record (one run of a work order on a work centre) |
| `work_order_id` | `str` | *(blank)* | Work order |
| `item_id` | `str` | *(blank)* | SKU run |
| `wc_id` | `str` | *(blank)* | Work centre |
| `start` | `str` | *(blank)* | Start (YYYY-MM-DD HH:MM) |
| `end` | `str` | *(blank)* | End (YYYY-MM-DD HH:MM) |
| `shift` | `str` | `Day` | Shift |
| `setup_min` | `float` | `0.0` | Setup minutes |
| `run_min` | `float` | `0.0` | Run minutes |
| `good_pcs` | `float` | `0.0` | Good pieces |
| `waste_pcs` | `float` | `0.0` | Waste pieces |
| `operator_id` | `str` | *(blank)* | Lead operator |

## `work_elements`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `element_id` | `str` | *(blank)* | Kaizen: work element ID (e.g. EL-BND-01) |
| `product_family` | `str` | *(blank)* | Routing step: product family (blank with a setup element = every step on the work centre) |
| `seq` | `int` | `0` | Routing step: operation seq (0 = setup of the work centre) |
| `wc_id` | `str` | *(blank)* | Work centre |
| `item_id` | `str` | *(blank)* | Item the element was defined on (optional) |
| `kind` | `str` | `run` | run (per unit or cycle) | setup (per changeover) |
| `element_no` | `int` | `1` | Order of the element within the step |
| `description` | `str` | *(blank)* | What the operator or machine does |
| `type` | `str` | `manual` | manual | machine | walk | wait |
| `value_add` | `str` | `VA` | VA | NVA-required | waste |
| `predecessors` | `str` | *(blank)* | Elements that must be done first, comma separated (line balancing) |
| `smed` | `str` | *(blank)* | Setup elements: internal (machine stopped) | external (while it runs) |
| `key_point` | `str` | *(blank)* | Key quality or safety point (standard work sheet) |
| `tools` | `str` | *(blank)* | Tools and materials (work instruction) |
| `std_wip` | `float` | `0.0` | Standard work in process at this element (pieces) |

## `time_studies`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `study_id` | `str` | *(blank)* | Kaizen: time study ID (e.g. TS-01) |
| `product_family` | `str` | *(blank)* | Routing step studied: product family (blank for a work-centre setup) |
| `seq` | `int` | `0` | Routing step studied: seq (0 = setup) |
| `wc_id` | `str` | *(blank)* | Work centre |
| `kind` | `str` | `run` | run | setup |
| `item_id` | `str` | *(blank)* | Item studied (optional) |
| `operator_id` | `str` | *(blank)* | Operator observed |
| `observer` | `str` | *(blank)* | Person who timed the study |
| `date` | `date` | *(blank)* | Study date |
| `method` | `str` | `snapback` | snapback | continuous |
| `units_observed` | `float` | `1.0` | Units made in one cycle (run studies; 1 for setups) |
| `rating_pct` | `float` | `100.0` | Performance rating (100 = normal pace, 110 = faster) |
| `element_ratings` | `str` | *(blank)* | Rating per element where it differs from rating_pct (e.g. E2=95; E3=105) |
| `study_type` | `str` | `regular` | regular | line trial (first timing of a new product) |
| `allowance_pct` | `float` | `12.0` | Personal, fatigue and delay allowance (%) |
| `status` | `str` | `Open` | Open | Submitted | Approved | Rejected |
| `notes` | `str` | *(blank)* | Notes (e.g. method studied) |

## `observations`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `study_id` | `str` | *(blank)* | Time study |
| `element_id` | `str` | *(blank)* | Work element timed |
| `cycle_no` | `int` | `1` | Cycle number |
| `seconds` | `float` | `0.0` | Seconds for this element in this cycle |
| `abnormal` | `bool` | `False` | True to leave the cycle out (dropped part, machine fault...) |
| `abnormal_reason` | `str` | *(blank)* | Why the cycle is abnormal |
| `source` | `str` | `typed` | How the cycle was recorded: stopwatch | typed | pasted |
| `recorded_at` | `str` | *(blank)* | When the cycle was recorded (UTC; blank for older studies) |

## `standards`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `standard_id` | `str` | *(blank)* | Kaizen: standard ID (e.g. STD-07) |
| `product_family` | `str` | *(blank)* | Routing step: product family (blank with a setup = every step on the work centre) |
| `seq` | `int` | `0` | Routing step: seq (0 = setup) |
| `wc_id` | `str` | *(blank)* | Work centre |
| `kind` | `str` | `run` | run (seconds per unit) | setup (seconds per changeover) |
| `study_id` | `str` | *(blank)* | Time study it comes from (blank = taken from the routing) |
| `version` | `int` | `1` | Version of the standard for this routing step |
| `normal_time_sec` | `float` | `0.0` | Normal time (seconds per unit or per setup) |
| `allowance_pct` | `float` | `12.0` | Allowance (%) |
| `standard_time_sec` | `float` | `0.0` | Standard time (seconds per unit or per setup) |
| `crew_size` | `int` | `1` | People working the step |
| `status` | `str` | `Approved` | Provisional (estimate) | Draft | Proposed (waiting for approval) | Approved | Retired (replaced) | Rejected |
| `effective_date` | `date` | *(blank)* | Date the standard took effect |
| `proposed_by` | `str` | *(blank)* | Person who submitted it |
| `approved_by` | `str` | *(blank)* | Person who approved it |
| `draft_id` | `int` | `0` | Planning workbench draft that carries it (0 = none) |
| `note` | `str` | *(blank)* | Note |
| `estimate_sec` | `float` | `0.0` | Estimated standard before the line trial (seconds per unit; 0 = none) |
| `element_estimates` | `str` | *(blank)* | Estimated standard seconds per element (e.g. E1=3.36; E5=7) |

## `line_balance`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `line_id` | `str` | *(blank)* | Kaizen: line ID (one routing step with a crew, e.g. LN-BND) |
| `product_family` | `str` | *(blank)* | Routing step: product family |
| `seq` | `int` | `10` | Routing step: seq |
| `wc_id` | `str` | *(blank)* | Work centre |
| `available_min_shift` | `float` | `450.0` | Available working minutes per shift (after breaks) |
| `demand_per_shift` | `float` | `0.0` | Customer demand per shift (units or cycles) |
| `element_id` | `str` | *(blank)* | Work element |
| `station` | `int` | `1` | Station (operator position) the element is assigned to |
| `overridden` | `bool` | `False` | True if the planner placed it by hand |
| `version` | `int` | `1` | Balance version |
| `approved_by` | `str` | *(blank)* | Person who approved this balance |

## `crew_options`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `option_id` | `str` | *(blank)* | Kaizen: crew option ID (e.g. LN-FILL-A) |
| `line_id` | `str` | *(blank)* | Line in line_balance the option is for |
| `name` | `str` | *(blank)* | Option name |
| `stations` | `int` | `1` | Number of stations |
| `elements` | `str` | *(blank)* | Elements per station: stations separated by |, elements by commas (e.g. E1, E2 | E3 | E4, E5) |
| `people` | `str` | *(blank)* | People per station, separated by | (e.g. 2 | 1 | 2) |
| `labour_rate` | `float` | `0.0` | Labour rate per person per hour |
| `chosen` | `bool` | `False` | True for the option the planner chose (its crew goes on the standard) |

## `labour_log`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `date` | `date` | *(blank)* | Kaizen: production date |
| `shift` | `str` | `Day` | Shift |
| `operator_id` | `str` | *(blank)* | Operator |
| `wc_id` | `str` | *(blank)* | Work centre |
| `product_family` | `str` | *(blank)* | Routing step worked: product family |
| `seq` | `int` | `10` | Routing step worked: seq |
| `good_units` | `float` | `0.0` | Good units credited to this operator (the crew's output divided by the crew) |
| `hours_on_standard` | `float` | `0.0` | Hours on standard (measured) work |
| `hours_paid` | `float` | `0.0` | Hours paid for the shift |

## `kaizen_events`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `event_id` | `str` | *(blank)* | Kaizen: event ID (e.g. KZ-01) |
| `title` | `str` | *(blank)* | Event title |
| `event_type` | `str` | `Quality problem solving` | Setup reduction (SMED) | 5S | Waste walk | Line rebalance | Quality problem solving |
| `area` | `str` | *(blank)* | Work centre the event is on |
| `sponsor` | `str` | *(blank)* | Sponsor |
| `leader` | `str` | *(blank)* | Event leader (owner) |
| `team` | `str` | *(blank)* | Team members, comma separated |
| `start_date` | `date` | *(blank)* | Start of the event |
| `end_date` | `date` | *(blank)* | End of the event |
| `status` | `str` | `Planned` | Planned | Running | Sustain | Closed |
| `kpi` | `str` | *(blank)* | Linked KPI: setup_min | downtime_min | defects | waste_pct | labour_eff |
| `kpi_filter` | `str` | *(blank)* | Downtime reason or defect type the KPI counts (blank = all) |
| `kpi_unit` | `str` | *(blank)* | Unit of baseline, target and achieved (e.g. min per setup) |
| `baseline` | `float` | `0.0` | KPI before the event |
| `target` | `float` | `0.0` | KPI target |
| `target_date` | `date` | *(blank)* | Date the target should be met |
| `achieved` | `float` | `0.0` | KPI achieved (0 = not yet measured) |
| `study_before` | `str` | *(blank)* | Time study of the old method (time-based events) |
| `study_after` | `str` | *(blank)* | Time study of the new method |
| `line_id` | `str` | *(blank)* | Line the event rebalances |
| `sustain_30` | `float` | `0.0` | KPI at the 30-day check (0 = not done) |
| `sustain_60` | `float` | `0.0` | KPI at the 60-day check (0 = not done) |
| `sustain_90` | `float` | `0.0` | KPI at the 90-day check (0 = not done) |
| `annual_volume` | `float` | `0.0` | Times a year the KPI saving repeats (setups, weeks...) |
| `savings_rate` | `float` | `0.0` | Money per unit of KPI saved, per occurrence (labour rate per minute, scrap cost...) |
| `savings_basis` | `str` | `hours` | hours (hours saved x labour rate) | material (waste reduced x material cost) |

## `a3`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `event_id` | `str` | *(blank)* | Kaizen event |
| `background` | `str` | *(blank)* | Why this problem matters |
| `current_state` | `str` | *(blank)* | Current state notes (the charts are pulled from shop-floor data) |
| `target_statement` | `str` | *(blank)* | Measurable goal and date |
| `why_1` | `str` | *(blank)* | 5 Whys: why 1 |
| `why_2` | `str` | *(blank)* | 5 Whys: why 2 |
| `why_3` | `str` | *(blank)* | 5 Whys: why 3 |
| `why_4` | `str` | *(blank)* | 5 Whys: why 4 |
| `why_5` | `str` | *(blank)* | 5 Whys: why 5 (root cause) |
| `fish_man` | `str` | *(blank)* | Fishbone: Man (causes separated by ;) |
| `fish_machine` | `str` | *(blank)* | Fishbone: Machine |
| `fish_method` | `str` | *(blank)* | Fishbone: Method |
| `fish_material` | `str` | *(blank)* | Fishbone: Material |
| `fish_measurement` | `str` | *(blank)* | Fishbone: Measurement |
| `fish_environment` | `str` | *(blank)* | Fishbone: Environment |
| `verified_causes` | `str` | *(blank)* | Causes verified with data, separated by ; |
| `plan` | `str` | *(blank)* | Implementation plan |
| `results` | `str` | *(blank)* | Results notes |
| `follow_up` | `str` | *(blank)* | Follow-up and sustain notes |

## `doc_revisions`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `doc_id` | `str` | *(blank)* | Standard work: document ID (e.g. SWS-BND-20) |
| `doc_type` | `str` | `Standard work sheet` | Standard work sheet | Work instruction | Combination sheet |
| `product_family` | `str` | *(blank)* | Routing step: product family (blank for a work-centre setup) |
| `seq` | `int` | `0` | Routing step: seq (0 = setup) |
| `wc_id` | `str` | *(blank)* | Work centre |
| `kind` | `str` | `run` | run | setup |
| `revision` | `int` | `1` | Revision number |
| `revision_date` | `date` | *(blank)* | Date the revision took effect |
| `approved_by` | `str` | *(blank)* | Person who approved the revision |
| `change_note` | `str` | *(blank)* | What changed |
| `standard_id` | `str` | *(blank)* | Standard the revision is based on |
| `study_id` | `str` | *(blank)* | Time study the element times come from |

## `cost_rates`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `rate_id` | `str` | *(blank)* | Plant P&L: unique rate ID |
| `rate_type` | `str` | *(blank)* | material ($/unit) | std_hours (h/unit) | labour ($/h) | overtime ($/h) | machine_overhead ($/h) | scrap_allowance (% of material) |
| `item_id` | `str` | *(blank)* | Item the rate is for (material); blank = the whole product family |
| `product_family` | `str` | *(blank)* | Product family (material, std_hours); blank = all |
| `wc_id` | `str` | *(blank)* | Work centre (std_hours, machine_overhead, scrap_allowance); blank = all |
| `rate` | `float` | `0.0` | Standard rate in the unit of its type |
| `effective_date` | `date` | *(blank)* | First day the rate applies (the latest effective rate is used) |
| `notes` | `str` | *(blank)* | Source or comment |

## `selling_prices`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `item_id` | `str` | *(blank)* | Plant P&L: finished item in items |
| `customer_id` | `str` | *(blank)* | Customer the price is for; blank = list price for every customer |
| `price` | `float` | `0.0` | Selling price per unit |
| `effective_date` | `date` | *(blank)* | First day the price applies |

## `budget`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `version` | `str` | *(blank)* | Plant P&L: budget version label (versions are kept; the last one listed is in force) |
| `month` | `date` | *(blank)* | First day of the budget month |
| `cost_line` | `str` | *(blank)* | volume_units | revenue | material | direct_labour | overtime_premium | maintenance | utilities | indirect_labour | other_overhead |
| `amount` | `float` | `0.0` | Budget amount (units for volume_units, money for the rest) |
| `behaviour` | `str` | *(blank)* | variable (flexes with volume) | fixed; blank = the line's usual behaviour |
| `notes` | `str` | *(blank)* | Assumption behind the figure |

## `actual_costs`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `month` | `date` | *(blank)* | Plant P&L: first day of the month (month-end close) |
| `cost_line` | `str` | *(blank)* | Money lines (revenue, material, labour_cost, overtime_premium, maintenance, utilities, indirect_labour, other_overhead) or drivers (volume_units, labour_hours, earned_hours, overtime_hours, scrap_value, scrap_units, downtime_min) |
| `wc_id` | `str` | *(blank)* | Work centre (labour, overtime, scrap and downtime lines); blank = plant |
| `product_family` | `str` | *(blank)* | Product family (volume_units, revenue); blank = all |
| `shift` | `str` | *(blank)* | Shift (labour lines); blank = all |
| `amount` | `float` | `0.0` | Actual amount for the month |
| `notes` | `str` | *(blank)* | Source or comment |

## `savings_log`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `savings_id` | `str` | *(blank)* | Plant P&L: unique improvement ID |
| `source_type` | `str` | `Kaizen event` | Kaizen event | Countermeasure | Lever |
| `source_id` | `str` | *(blank)* | Kaizen event_id, countermeasure cm_id or lever name |
| `description` | `str` | *(blank)* | What changed |
| `cost_line` | `str` | `direct_labour` | P&L line the saving lands on (direct_labour, material, overtime_premium, maintenance, ...) |
| `wc_id` | `str` | *(blank)* | Work centre; blank = plant |
| `monthly_saving` | `float` | `0.0` | Expected saving per month |
| `start_month` | `date` | *(blank)* | First month the saving counts |
| `verified` | `bool` | `False` | True once the saving is seen in the month-end figures |
| `notes` | `str` | *(blank)* | How it was measured |

## `actions`

| Column | Type | Default | Description |
| --- | --- | --- | --- |
| `action_id` | `str` | *(blank)* | Action ID |
| `area` | `str` | *(blank)* | Planning area |
| `order_id` | `str` | *(blank)* | Related order or work centre |
| `action` | `str` | *(blank)* | Action description |
| `owner` | `str` | *(blank)* | Person or role responsible |
| `due_date` | `date` | *(blank)* | Target completion date |
| `status` | `str` | `Open` | Open | In progress | Done |
| `impact_note` | `str` | *(blank)* | Expected operational benefit |
