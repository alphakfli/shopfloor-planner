"""Core data structures, table schemas, strict validation (including BOM cycle checks), and normalization."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

ACTIVE_ORDER_STATUSES = ("Open", "Released", "In progress")
COMPLETED_STATUS = "Completed"
OVERTIME_TRIGGERS = ("late_or_risk", "priority_1_2", "any_queue")


@dataclass
class Settings:
    company: str = "Northstar Custom Signs & Graphics"
    as_of_date: date = date(2026, 11, 23)
    currency: str = "$"
    horizon_weeks: int = 8
    ot_multiplier: float = 1.5
    subcontract_markup: float = 1.35
    target_otd_pct: float = 95.0
    target_fpy_pct: float = 97.0
    target_attainment_pct: float = 95.0
    target_productivity_pct: float = 96.0
    max_util_pct: float = 92.0
    past_due_arrival_days: int = 7
    erp_max_age_days: int = 3
    shop_day_start_hour: float = 6.0
    shop_now_hour: float = 12.0
    # Data-driven scheduling, levelling, rebalancing & frozen-zone parameters (no hard-coded magic numbers)
    levelling_min_priority: int = 3
    levelling_min_slack_days: int = 7
    levelling_defer_fraction: float = 0.60
    levelling_max_defer_days: int = 8
    levelling_safety_buffer_days: int = 5
    rebalance_assist_factor: float = 0.35
    overtime_trigger: str = "late_or_risk"
    overtime_risk_buffer_days: int = 2
    frozen_days: int = 3
    # Order Promise
    order_release_buffer_days: int = 1
    default_pack_ship_days: int = 1


@dataclass
class ValidationIssue:
    severity: str       # "error" | "warning"
    table: str
    message: str


# Schema registry: table_name -> list of (col_name, kind, default, description)
SCHEMA: dict[str, list[tuple[str, str, object, str]]] = {
    "orders": [
        ("order_id", "str", "", "Unique customer order / job number (e.g. CO-2401)"),
        ("customer", "str", "", "Fictional customer account name"),
        ("project_name", "str", "", "Short description of the make-to-order job"),
        ("item_id", "str", "", "Top-level finished item ID in items"),
        ("product_family", "str", "", "Routing family for top-level assembly"),
        ("colour_group", "str", "Standard White", "Coating / print setup family used to batch changeovers"),
        ("qty", "float", 1.0, "Ordered quantity in finished units (> 0)"),
        ("priority", "int", 2, "1 = Critical / Rush, 2 = High, 3 = Standard, 4 = Flexible"),
        ("order_date", "date", None, "Date customer order was booked"),
        ("design_ready_date", "date", None, "Date technical drawings / print proofs are approved"),
        ("design_approved", "bool", True, "True if engineering / artwork sign-off is complete"),
        ("planned_release_date", "date", None, "Target date to release job traveller to shop floor"),
        ("due_date", "date", None, "Customer required ship / installation date"),
        ("actual_finish_date", "date", None, "Actual completion/ship date for Completed orders"),
        ("sell_price", "float", 0.0, "Total contract sell value"),
        ("penalty_per_day", "float", 0.0, "Late delivery liquidated damages per calendar day late"),
        ("status", "str", "Open", "Open | Released | In progress | Completed"),
        ("from_seq", "int", 10, "Current active routing sequence step (10 if not started)"),
        ("current_op_pct_complete", "float", 0.0, "0..99 % already completed on current from_seq step (WIP)"),
        ("notes", "str", "", "Planner notes"),
    ],
    "items": [
        ("item_id", "str", "", "Unique part or assembly ID"),
        ("description", "str", "", "Part or sub-assembly description"),
        ("item_type", "str", "Buy", "Make (in-house assembly) or Buy (purchased raw material / component)"),
        ("uom", "str", "EA", "Unit of measure (EA, SET, SHEET, M, KIT)"),
        ("lead_time_days", "int", 7, "Purchasing lead time (or fallback offset if unrouted Make item)"),
        ("std_cost", "float", 0.0, "Standard unit cost"),
        ("on_hand", "float", 0.0, "Unrestricted stock currently in warehouse"),
        ("safety_stock", "float", 0.0, "Target buffer stock for common / repeat items"),
        ("long_lead", "bool", False, "True if long-lead component requiring early procurement tracking"),
        ("primary_supplier_id", "str", "", "Default supplier ID for Buy items"),
        ("expedite_fee", "float", 0.0, "Typical air-freight / rush fee to pull in an unplaced order"),
        ("expedite_save_days", "int", 0, "Days saved when expediting a new order"),
        ("product_family", "str", "", "Order Promise: routing family a finished item is made with (blank = taken from orders)"),
        ("make_to", "str", "Order", "Order Promise: Stock (shipped from stock, ATP) or Order (made per order, CTP)"),
        ("pack_size", "int", 1, "Order Promise: order quantity must be a whole multiple of this"),
        ("obsolete", "bool", False, "Order Promise: True if the item should no longer be sold (warning at intake)"),
    ],
    "bom": [
        ("parent_item", "str", "", "Parent Make item ID"),
        ("component_item", "str", "", "Child Make or Buy component item ID"),
        ("qty_per", "float", 1.0, "Net quantity required per 1 unit of parent (> 0)"),
        ("scrap_pct", "float", 0.0, "Expected process scrap allowance (%)"),
        ("consume_at_seq", "int", 10, "Parent routing seq where this component/sub-assembly is needed"),
        ("notes", "str", "", "BOM engineering note"),
    ],
    "suppliers": [
        ("supplier_id", "str", "", "Unique supplier code"),
        ("name", "str", "", "Fictional supplier name"),
        ("category", "str", "", "Commodity category"),
        ("country", "str", "CA", "Country code"),
        ("lead_time_days", "int", 14, "Typical quoted lead time (days)"),
        ("otd_pct", "float", 92.0, "Historical on-time delivery (%)"),
        ("quality_ppm", "float", 800.0, "Defective parts per million"),
        ("expedite_capable", "bool", True, "Whether supplier supports rush / expedite slots"),
        ("payment_terms", "str", "Net 45", "Standard payment terms"),
    ],
    "purchase_orders": [
        ("po_number", "str", "", "Purchase order number"),
        ("po_line", "int", 1, "PO line number"),
        ("supplier_id", "str", "", "Supplier ID"),
        ("item_id", "str", "", "Purchased item ID"),
        ("order_id", "str", "", "Pegged customer order_id (blank if free stock replenishment)"),
        ("qty_open", "float", 0.0, "Open quantity remaining to receive"),
        ("unit_price", "float", 0.0, "PO unit price"),
        ("order_date", "date", None, "PO placement date"),
        ("promised_date", "date", None, "Supplier current promised delivery date"),
        ("expeditable", "bool", False, "True if supplier can pull this PO line forward for a fee"),
        ("expedite_cost", "float", 0.0, "Extra fee / air-freight cost to pull this PO line in"),
        ("days_saved_if_expedited", "int", 0, "Calendar days earlier the PO arrives if expedited"),
    ],
    "work_centers": [
        ("wc_id", "str", "", "Work centre code (e.g. WC-01)"),
        ("name", "str", "", "Work centre name"),
        ("department", "str", "", "Shop department"),
        ("machines", "int", 1, "Number of parallel stations / machines (>= 1)"),
        ("shifts_per_day", "int", 2, "Active shifts per day (1=Day, 2=Day+Afternoon, 3=24h)"),
        ("hours_per_shift", "float", 8.0, "Paid productive hours per shift (> 0)"),
        ("days_per_week", "int", 5, "Standard operating days per week (5=Mon-Fri, 6=Mon-Sat, 7=Mon-Sun)"),
        ("efficiency_pct", "float", 90.0, "Historical OEE / labour efficiency factor (%)"),
        ("hourly_rate", "float", 65.0, "Standard burdened internal rate per hour"),
        ("ot_hourly_rate", "float", 92.0, "Overtime burdened rate per hour"),
        ("max_ot_hours_week", "float", 24.0, "Maximum weekday/Saturday overtime hours per week"),
        ("campaign_mode", "str", "none", "Setup campaign key: none | colour | family_colour"),
        ("campaign_setup_factor", "float", 1.0, "Setup multiplier when consecutive jobs match campaign_mode (e.g. 0.35)"),
        ("subcontract_capable", "bool", False, "True if overflow hours can be subcontracted"),
        ("subcontract_rate_hr", "float", 115.0, "External vendor cash cost per standard hour outsourced"),
        ("subcontract_lead_days", "int", 4, "Calendar days for outside vendor turnaround + transit"),
        ("subcontract_max_hrs_week", "float", 24.0, "Maximum hours per week external vendor can accept"),
        ("min_operators_shift", "int", 2, "Minimum qualified operators needed per active shift"),
        ("max_colours", "int", 0, "Print stations (0 = not a printing machine / no check)"),
        ("max_blank_in", "float", 0.0, "Longest blank the machine takes, inches (0 = no check)"),
    ],
    "routings": [
        ("product_family", "str", "", "Product family OR Make sub-assembly item_id (e.g. SUB-CAB-ALU)"),
        ("seq", "int", 10, "Operation sequence number (10, 20, 30...)"),
        ("wc_id", "str", "", "Work centre performing the operation"),
        ("operation", "str", "", "Operation description"),
        ("setup_hours", "float", 1.0, "Changeover / setup hours"),
        ("run_hours_per_unit", "float", 1.0, "Machine / station run hours per unit"),
        ("labour_hours_per_unit", "float", 1.0, "Direct operator hours per unit"),
        ("max_parallel", "int", 1, "Max parallel machines one job can occupy at once on this step (>= 1)"),
        ("transfer_batch_days", "int", 0, "Cure / dry / queue calendar lag days after step finishes"),
        ("crew_size", "int", 0, "People on this step while it runs (0 = the work centre's min_operators_shift)"),
    ],
    "capacity_calendar": [
        ("date", "date", None, "Exact calendar date for holiday, PM, or Saturday overtime (optional if week_start set)"),
        ("week_start", "date", None, "Optional Monday of week if applying a week-wide availability %"),
        ("wc_id", "str", "ALL", "Work centre ID or ALL for plant-wide calendar rule"),
        ("day_type", "str", "Working", "Working | Holiday | Maintenance | Overtime_Shift"),
        ("available_pct", "float", 100.0, "Percentage of normal daily/weekly regular capacity available (0 for Holiday)"),
        ("overtime_hours", "float", 0.0, "Extra Saturday/weekend overtime hours unlocked on this specific date"),
        ("reason", "str", "", "Reason (Statutory holiday, PM shutdown, Saturday OT shift)"),
    ],
    "overrides": [
        ("override_id", "str", "", "Manual planner override ID (e.g. OVR-01)"),
        ("order_id", "str", "", "Customer order ID to pin or prioritize"),
        ("wc_id", "str", "", "Specific work centre ID to pin on (blank = applies to whole order)"),
        ("pinned_date", "date", None, "Earliest/target date supervisor pinned this job/step to start"),
        ("priority_rank", "int", 1, "Dispatch rank among pinned jobs (1 = runs first)"),
        ("allow_overtime", "bool", False, "Force-enable overtime for this order even if global OT is 0"),
        ("note", "str", "", "Supervisor / scheduler reason for manual lock"),
        ("active", "bool", True, "True if this manual override is active"),
    ],
    "operators": [
        ("operator_id", "str", "", "Employee badge ID"),
        ("name", "str", "", "Fictional employee name"),
        ("shift", "str", "Day", "Assigned shift (Day, Afternoon, Night)"),
        ("home_wc_id", "str", "", "Primary home work centre"),
        ("hourly_wage", "float", 32.0, "Base hourly rate"),
        ("active", "bool", True, "True if currently available for scheduling"),
    ],
    "skills": [
        ("operator_id", "str", "", "Employee badge ID"),
        ("wc_id", "str", "", "Work centre ID"),
        ("skill_level", "int", 0, "0=Untrained, 1=Trainee, 2=Assisted, 3=Independent, 4=Lead/Trainer"),
    ],
    "shift_log": [
        ("date", "date", None, "Production date"),
        ("shift", "str", "Day", "Shift name"),
        ("wc_id", "str", "", "Work centre ID"),
        ("order_id", "str", "", "Primary order worked"),
        ("planned_hours", "float", 0.0, "Scheduled standard hours"),
        ("earned_hours", "float", 0.0, "Earned standard hours completed"),
        ("actual_hours", "float", 0.0, "Actual clocked operator/station hours"),
        ("overtime_hours", "float", 0.0, "Overtime hours worked"),
        ("people_needed", "int", 0, "Operators required by plan"),
        ("people_assigned", "int", 0, "Operators present on shift"),
        ("downtime_min", "float", 0.0, "Unplanned downtime minutes"),
        ("downtime_reason", "str", "", "Downtime reason category"),
    ],
    "hourly_output": [
        ("date", "date", None, "Production date"),
        ("hour", "int", 6, "Hour of day (24h clock)"),
        ("wc_id", "str", "", "Work centre ID"),
        ("planned_hours", "float", 0.0, "Planned standard hours in this hour"),
        ("earned_hours", "float", 0.0, "Earned standard hours in this hour"),
    ],
    "quality_events": [
        ("event_id", "str", "", "Inspection / NCR ID"),
        ("date", "date", None, "Inspection date"),
        ("wc_id", "str", "", "Work centre ID"),
        ("order_id", "str", "", "Customer order ID"),
        ("inspected", "int", 0, "Units or panels inspected"),
        ("passed", "int", 0, "Units passing first time without rework"),
        ("defect_type", "str", "", "Non-conformance category"),
        ("rework_hours", "float", 0.0, "Rework hours spent"),
        ("scrap_cost", "float", 0.0, "Scrapped material cost"),
        ("capa_status", "str", "Closed", "Open | Containment | Root cause | Closed"),
        ("capa_owner", "str", "", "Person owning corrective action"),
        ("root_cause", "str", "", "Brief root cause summary"),
    ],
    "safety_events": [
        ("event_id", "str", "", "Safety log ID"),
        ("date", "date", None, "Event date"),
        ("wc_id", "str", "", "Work centre ID"),
        ("shift", "str", "Day", "Shift"),
        ("severity", "str", "Near miss", "Near miss | Hazard fixed | First aid | Recordable"),
        ("description", "str", "", "Observation or incident summary"),
        ("status", "str", "Closed", "Open | Closed"),
    ],
    "erp_variances": [
        ("tx_id", "str", "", "ERP exception / variance ID"),
        ("created_date", "date", None, "Date exception arose"),
        ("order_id", "str", "", "Customer order ID"),
        ("wc_id", "str", "", "Work centre ID"),
        ("kind", "str", "", "Unposted completion | Missing clock-out | Labour variance | Material scrap variance | BOM backflush error"),
        ("hours_var", "float", 0.0, "Standard vs actual hours variance"),
        ("cost_var", "float", 0.0, "Dollar variance or unposted value"),
        ("owner", "str", "", "Supervisor / planner responsible"),
        ("status", "str", "Open", "Open | Cleared"),
    ],
    "countermeasures": [
        ("cm_id", "str", "", "Countermeasure ID"),
        ("date", "date", None, "Date raised at Tier 1 / Tier 2 board"),
        ("tier", "str", "Delivery", "SQDCC pillar (Safety, Quality, Delivery, Cost, Cash)"),
        ("wc_id", "str", "", "Work centre ID"),
        ("issue", "str", "", "Missed target or bottleneck problem"),
        ("root_cause", "str", "", "5-Why root cause"),
        ("countermeasure", "str", "", "Corrective action"),
        ("owner", "str", "", "Assigned leader"),
        ("due_date", "date", None, "Target closure date"),
        ("status", "str", "Open", "Open | In progress | Done"),
        ("event_id", "str", "", "Kaizen event the countermeasure comes from (blank = raised at the board)"),
        ("expected_effect", "str", "", "Expected effect on the KPI"),
    ],
    "material_status": [
        ("order_id", "str", "", "Customer order ID = FlowLine project_id (FlowLine's file uses project_id; both are read)"),
        ("ctb_status", "str", "", "FlowLine status: Clear to build | Clear by start | At risk | Late | In build"),
        ("material_ready_date", "date", None, "Date every part is available (FlowLine material-ready date)"),
        ("gating_part", "str", "", "Part that sets the material-ready date (blank = none)"),
        ("kit_lines_short", "int", 0, "Kit lines still short for builds starting soon"),
        ("as_of_date", "date", None, "FlowLine planning date of the export"),
    ],
    "customers": [
        ("customer_id", "str", "", "Order Promise: customer code (e.g. CU-01)"),
        ("name", "str", "", "Fictional customer name (matches orders.customer)"),
        ("default_ship_to", "str", "", "Default delivery address or site"),
        ("standard_lead_days", "int", 15, "Calendar days the customer normally allows from order to delivery"),
        ("priority_class", "str", "B", "A | B | C (A customers may pull ahead of C)"),
        ("pack_ship_days", "int", 1, "Working days from production finish to shipment"),
    ],
    "sales_orders": [
        ("order_id", "str", "", "Sales order number (e.g. SO-5001)"),
        ("customer_id", "str", "", "Customer code in customers"),
        ("po_number", "str", "", "Customer purchase order number"),
        ("order_date", "date", None, "Date the order was received"),
        ("requested_date", "date", None, "Delivery date the customer asked for (lines may differ)"),
        ("ship_to", "str", "", "Delivery address or site"),
        ("status", "str", "Entered", "Entered | Validated | Promised | Confirmed | Released | In production | Completed | Shipped | Closed | On hold | Cancelled"),
        ("entered_by", "str", "", "Person who entered the order"),
    ],
    "order_lines": [
        ("order_id", "str", "", "Sales order number in sales_orders"),
        ("line_no", "int", 1, "Line number within the order"),
        ("item_id", "str", "", "Finished item in items"),
        ("qty", "float", 1.0, "Ordered quantity"),
        ("uom", "str", "EA", "Unit of measure"),
        ("requested_date", "date", None, "Delivery date the customer asked for"),
        ("promise_date", "date", None, "Delivery date promised to the customer"),
        ("promise_method", "str", "", "ATP | CTP | Manual (blank until promised)"),
        ("work_order_id", "str", "", "Work order in orders made for this line (blank for lines filled from stock)"),
        ("line_status", "str", "Entered", "Entered | Validated | Promised | Confirmed | Released | In production | Completed | Shipped | Closed | On hold | Cancelled"),
        ("shipped_date", "date", None, "Actual ship date (blank until shipped)"),
        ("shipped_qty", "float", 0.0, "Quantity shipped (0 = not recorded; in full when it reaches qty)"),
        ("notes", "str", "", "Line note (e.g. split shipment of line 1)"),
    ],
    "promise_log": [
        ("order_id", "str", "", "Sales order number"),
        ("line_no", "int", 1, "Line number"),
        ("timestamp", "str", "", "When the promise was made or changed (UTC)"),
        ("old_date", "date", None, "Previous promise date (blank for the first promise)"),
        ("new_date", "date", None, "New promise date"),
        ("reason_code", "str", "", "First promise | Capacity | Material shortage | Customer change | Quality hold | Engineering change | Other"),
        ("plan_version", "str", "", "Plan version or workbench draft the promise was booked with"),
        ("user", "str", "", "Person who made the promise"),
    ],
    "order_events": [
        ("order_id", "str", "", "Sales order number"),
        ("line_no", "int", 0, "Line number (0 = whole order)"),
        ("event", "str", "", "Entered | Validated | Promised | Confirmed | Released | Completed | Shipped | Closed"),
        ("timestamp", "str", "", "When it happened (UTC)"),
        ("user", "str", "", "Person who did it"),
        ("note", "str", "", "Detail (e.g. reason, option chosen)"),
        ("errors", "int", 0, "Validation errors found at this event (used for order entry accuracy on Entered)"),
    ],
    "wo_actuals": [
        ("work_order_id", "str", "", "Order Promise close-out: work order in orders (or a closed one from history)"),
        ("release_date", "date", None, "Date the work order was released to the shop floor"),
        ("completed_date", "date", None, "Date the last operation was reported"),
        ("qty_produced", "float", 0.0, "Good quantity produced"),
        ("actual_hours", "float", 0.0, "Actual hours booked on all operations"),
        ("material_issued", "float", 0.0, "Material issued to the work order at standard cost"),
        ("notes", "str", "", "Close-out note"),
    ],
    "sku_specs": [
        ("item_id", "str", "", "Packaging plant: finished SKU in items"),
        ("customer_id", "str", "", "Customer the SKU is made for"),
        ("style", "str", "", "RSC | HSC | Die-cut tray | Die-cut mailer | Display | Partition set"),
        ("flute", "str", "", "B | C | E | BC (double wall)"),
        ("wall", "str", "Single", "Single | Double"),
        ("board_grade", "str", "", "Board grade (e.g. 32 ECT, 48 ECT DW)"),
        ("liner", "str", "Kraft", "Kraft | White"),
        ("colours", "int", 0, "Number of print colours (0 = unprinted)"),
        ("inks", "str", "", "Inks, comma separated, light to dark"),
        ("die_id", "str", "", "Die (tooling item) for die-cut SKUs"),
        ("plate_id", "str", "", "Print plate set (tooling item) for printed SKUs"),
        ("length_in", "float", 0.0, "Box length (in)"),
        ("width_in", "float", 0.0, "Box width (in)"),
        ("depth_in", "float", 0.0, "Box depth (in)"),
        ("ups", "int", 1, "Pieces cut from one sheet"),
    ],
    "changeover_matrix": [
        ("wc_id", "str", "", "Work centre"),
        ("element", "str", "", "same_sku | size | flute | wall | plate_per_station | ink_light_to_dark | ink_dark_to_light | die | new_tooling"),
        ("minutes", "float", 0.0, "Minutes this change element adds to a setup on this work centre"),
    ],
    "job_log": [
        ("job_id", "str", "", "Production record (one run of a work order on a work centre)"),
        ("work_order_id", "str", "", "Work order"),
        ("item_id", "str", "", "SKU run"),
        ("wc_id", "str", "", "Work centre"),
        ("start", "str", "", "Start (YYYY-MM-DD HH:MM)"),
        ("end", "str", "", "End (YYYY-MM-DD HH:MM)"),
        ("shift", "str", "Day", "Shift"),
        ("setup_min", "float", 0.0, "Setup minutes"),
        ("run_min", "float", 0.0, "Run minutes"),
        ("good_pcs", "float", 0.0, "Good pieces"),
        ("waste_pcs", "float", 0.0, "Waste pieces"),
        ("operator_id", "str", "", "Lead operator"),
    ],
    "work_elements": [
        ("element_id", "str", "", "Kaizen: work element ID (e.g. EL-BND-01)"),
        ("product_family", "str", "", "Routing step: product family (blank with a setup element = every step on the work centre)"),
        ("seq", "int", 0, "Routing step: operation seq (0 = setup of the work centre)"),
        ("wc_id", "str", "", "Work centre"),
        ("item_id", "str", "", "Item the element was defined on (optional)"),
        ("kind", "str", "run", "run (per unit or cycle) | setup (per changeover)"),
        ("element_no", "int", 1, "Order of the element within the step"),
        ("description", "str", "", "What the operator or machine does"),
        ("type", "str", "manual", "manual | machine | walk | wait"),
        ("value_add", "str", "VA", "VA | NVA-required | waste"),
        ("predecessors", "str", "", "Elements that must be done first, comma separated (line balancing)"),
        ("smed", "str", "", "Setup elements: internal (machine stopped) | external (while it runs)"),
        ("key_point", "str", "", "Key quality or safety point (standard work sheet)"),
        ("tools", "str", "", "Tools and materials (work instruction)"),
        ("std_wip", "float", 0.0, "Standard work in process at this element (pieces)"),
    ],
    "time_studies": [
        ("study_id", "str", "", "Kaizen: time study ID (e.g. TS-01)"),
        ("product_family", "str", "", "Routing step studied: product family (blank for a work-centre setup)"),
        ("seq", "int", 0, "Routing step studied: seq (0 = setup)"),
        ("wc_id", "str", "", "Work centre"),
        ("kind", "str", "run", "run | setup"),
        ("item_id", "str", "", "Item studied (optional)"),
        ("operator_id", "str", "", "Operator observed"),
        ("observer", "str", "", "Person who timed the study"),
        ("date", "date", None, "Study date"),
        ("method", "str", "snapback", "snapback | continuous"),
        ("units_observed", "float", 1.0, "Units made in one cycle (run studies; 1 for setups)"),
        ("rating_pct", "float", 100.0, "Performance rating (100 = normal pace, 110 = faster)"),
        ("element_ratings", "str", "", "Rating per element where it differs from rating_pct (e.g. E2=95; E3=105)"),
        ("study_type", "str", "regular", "regular | line trial (first timing of a new product)"),
        ("allowance_pct", "float", 12.0, "Personal, fatigue and delay allowance (%)"),
        ("status", "str", "Open", "Open | Submitted | Approved | Rejected"),
        ("notes", "str", "", "Notes (e.g. method studied)"),
    ],
    "observations": [
        ("study_id", "str", "", "Time study"),
        ("element_id", "str", "", "Work element timed"),
        ("cycle_no", "int", 1, "Cycle number"),
        ("seconds", "float", 0.0, "Seconds for this element in this cycle"),
        ("abnormal", "bool", False, "True to leave the cycle out (dropped part, machine fault...)"),
        ("abnormal_reason", "str", "", "Why the cycle is abnormal"),
        ("source", "str", "typed", "How the cycle was recorded: stopwatch | typed | pasted"),
        ("recorded_at", "str", "", "When the cycle was recorded (UTC; blank for older studies)"),
    ],
    "standards": [
        ("standard_id", "str", "", "Kaizen: standard ID (e.g. STD-07)"),
        ("product_family", "str", "", "Routing step: product family (blank with a setup = every step on the work centre)"),
        ("seq", "int", 0, "Routing step: seq (0 = setup)"),
        ("wc_id", "str", "", "Work centre"),
        ("kind", "str", "run", "run (seconds per unit) | setup (seconds per changeover)"),
        ("study_id", "str", "", "Time study it comes from (blank = taken from the routing)"),
        ("version", "int", 1, "Version of the standard for this routing step"),
        ("normal_time_sec", "float", 0.0, "Normal time (seconds per unit or per setup)"),
        ("allowance_pct", "float", 12.0, "Allowance (%)"),
        ("standard_time_sec", "float", 0.0, "Standard time (seconds per unit or per setup)"),
        ("crew_size", "int", 1, "People working the step"),
        ("status", "str", "Approved", "Provisional (estimate) | Draft | Proposed (waiting for approval) | Approved | Retired (replaced) | Rejected"),
        ("effective_date", "date", None, "Date the standard took effect"),
        ("proposed_by", "str", "", "Person who submitted it"),
        ("approved_by", "str", "", "Person who approved it"),
        ("draft_id", "int", 0, "Planning workbench draft that carries it (0 = none)"),
        ("note", "str", "", "Note"),
        ("estimate_sec", "float", 0.0, "Estimated standard before the line trial (seconds per unit; 0 = none)"),
        ("element_estimates", "str", "", "Estimated standard seconds per element (e.g. E1=3.36; E5=7)"),
    ],
    "line_balance": [
        ("line_id", "str", "", "Kaizen: line ID (one routing step with a crew, e.g. LN-BND)"),
        ("product_family", "str", "", "Routing step: product family"),
        ("seq", "int", 10, "Routing step: seq"),
        ("wc_id", "str", "", "Work centre"),
        ("available_min_shift", "float", 450.0, "Available working minutes per shift (after breaks)"),
        ("demand_per_shift", "float", 0.0, "Customer demand per shift (units or cycles)"),
        ("element_id", "str", "", "Work element"),
        ("station", "int", 1, "Station (operator position) the element is assigned to"),
        ("overridden", "bool", False, "True if the planner placed it by hand"),
        ("version", "int", 1, "Balance version"),
        ("approved_by", "str", "", "Person who approved this balance"),
    ],
    "crew_options": [
        ("option_id", "str", "", "Kaizen: crew option ID (e.g. LN-FILL-A)"),
        ("line_id", "str", "", "Line in line_balance the option is for"),
        ("name", "str", "", "Option name"),
        ("stations", "int", 1, "Number of stations"),
        ("elements", "str", "", "Elements per station: stations separated by |, elements by commas (e.g. E1, E2 | E3 | E4, E5)"),
        ("people", "str", "", "People per station, separated by | (e.g. 2 | 1 | 2)"),
        ("labour_rate", "float", 0.0, "Labour rate per person per hour"),
        ("chosen", "bool", False, "True for the option the planner chose (its crew goes on the standard)"),
    ],
    "labour_log": [
        ("date", "date", None, "Kaizen: production date"),
        ("shift", "str", "Day", "Shift"),
        ("operator_id", "str", "", "Operator"),
        ("wc_id", "str", "", "Work centre"),
        ("product_family", "str", "", "Routing step worked: product family"),
        ("seq", "int", 10, "Routing step worked: seq"),
        ("good_units", "float", 0.0, "Good units credited to this operator (the crew's output divided by the crew)"),
        ("hours_on_standard", "float", 0.0, "Hours on standard (measured) work"),
        ("hours_paid", "float", 0.0, "Hours paid for the shift"),
    ],
    "kaizen_events": [
        ("event_id", "str", "", "Kaizen: event ID (e.g. KZ-01)"),
        ("title", "str", "", "Event title"),
        ("event_type", "str", "Quality problem solving", "Setup reduction (SMED) | 5S | Waste walk | Line rebalance | Quality problem solving"),
        ("area", "str", "", "Work centre the event is on"),
        ("sponsor", "str", "", "Sponsor"),
        ("leader", "str", "", "Event leader (owner)"),
        ("team", "str", "", "Team members, comma separated"),
        ("start_date", "date", None, "Start of the event"),
        ("end_date", "date", None, "End of the event"),
        ("status", "str", "Planned", "Planned | Running | Sustain | Closed"),
        ("kpi", "str", "", "Linked KPI: setup_min | downtime_min | defects | waste_pct | labour_eff"),
        ("kpi_filter", "str", "", "Downtime reason or defect type the KPI counts (blank = all)"),
        ("kpi_unit", "str", "", "Unit of baseline, target and achieved (e.g. min per setup)"),
        ("baseline", "float", 0.0, "KPI before the event"),
        ("target", "float", 0.0, "KPI target"),
        ("target_date", "date", None, "Date the target should be met"),
        ("achieved", "float", 0.0, "KPI achieved (0 = not yet measured)"),
        ("study_before", "str", "", "Time study of the old method (time-based events)"),
        ("study_after", "str", "", "Time study of the new method"),
        ("line_id", "str", "", "Line the event rebalances"),
        ("sustain_30", "float", 0.0, "KPI at the 30-day check (0 = not done)"),
        ("sustain_60", "float", 0.0, "KPI at the 60-day check (0 = not done)"),
        ("sustain_90", "float", 0.0, "KPI at the 90-day check (0 = not done)"),
        ("annual_volume", "float", 0.0, "Times a year the KPI saving repeats (setups, weeks...)"),
        ("savings_rate", "float", 0.0, "Money per unit of KPI saved, per occurrence (labour rate per minute, scrap cost...)"),
        ("savings_basis", "str", "hours", "hours (hours saved x labour rate) | material (waste reduced x material cost)"),
    ],
    "a3": [
        ("event_id", "str", "", "Kaizen event"),
        ("background", "str", "", "Why this problem matters"),
        ("current_state", "str", "", "Current state notes (the charts are pulled from shop-floor data)"),
        ("target_statement", "str", "", "Measurable goal and date"),
        ("why_1", "str", "", "5 Whys: why 1"),
        ("why_2", "str", "", "5 Whys: why 2"),
        ("why_3", "str", "", "5 Whys: why 3"),
        ("why_4", "str", "", "5 Whys: why 4"),
        ("why_5", "str", "", "5 Whys: why 5 (root cause)"),
        ("fish_man", "str", "", "Fishbone: Man (causes separated by ;)"),
        ("fish_machine", "str", "", "Fishbone: Machine"),
        ("fish_method", "str", "", "Fishbone: Method"),
        ("fish_material", "str", "", "Fishbone: Material"),
        ("fish_measurement", "str", "", "Fishbone: Measurement"),
        ("fish_environment", "str", "", "Fishbone: Environment"),
        ("verified_causes", "str", "", "Causes verified with data, separated by ;"),
        ("plan", "str", "", "Implementation plan"),
        ("results", "str", "", "Results notes"),
        ("follow_up", "str", "", "Follow-up and sustain notes"),
    ],
    "doc_revisions": [
        ("doc_id", "str", "", "Standard work: document ID (e.g. SWS-BND-20)"),
        ("doc_type", "str", "Standard work sheet", "Standard work sheet | Work instruction | Combination sheet"),
        ("product_family", "str", "", "Routing step: product family (blank for a work-centre setup)"),
        ("seq", "int", 0, "Routing step: seq (0 = setup)"),
        ("wc_id", "str", "", "Work centre"),
        ("kind", "str", "run", "run | setup"),
        ("revision", "int", 1, "Revision number"),
        ("revision_date", "date", None, "Date the revision took effect"),
        ("approved_by", "str", "", "Person who approved the revision"),
        ("change_note", "str", "", "What changed"),
        ("standard_id", "str", "", "Standard the revision is based on"),
        ("study_id", "str", "", "Time study the element times come from"),
    ],
    "cost_rates": [
        ("rate_id", "str", "", "Plant P&L: unique rate ID"),
        ("rate_type", "str", "", "material ($/unit) | std_hours (h/unit) | labour ($/h) | overtime ($/h) | machine_overhead ($/h) | scrap_allowance (% of material)"),
        ("item_id", "str", "", "Item the rate is for (material); blank = the whole product family"),
        ("product_family", "str", "", "Product family (material, std_hours); blank = all"),
        ("wc_id", "str", "", "Work centre (std_hours, machine_overhead, scrap_allowance); blank = all"),
        ("rate", "float", 0.0, "Standard rate in the unit of its type"),
        ("effective_date", "date", None, "First day the rate applies (the latest effective rate is used)"),
        ("notes", "str", "", "Source or comment"),
    ],
    "selling_prices": [
        ("item_id", "str", "", "Plant P&L: finished item in items"),
        ("customer_id", "str", "", "Customer the price is for; blank = list price for every customer"),
        ("price", "float", 0.0, "Selling price per unit"),
        ("effective_date", "date", None, "First day the price applies"),
    ],
    "budget": [
        ("version", "str", "", "Plant P&L: budget version label (versions are kept; the last one listed is in force)"),
        ("month", "date", None, "First day of the budget month"),
        ("cost_line", "str", "", "volume_units | revenue | material | direct_labour | overtime_premium | maintenance | utilities | indirect_labour | other_overhead"),
        ("amount", "float", 0.0, "Budget amount (units for volume_units, money for the rest)"),
        ("behaviour", "str", "", "variable (flexes with volume) | fixed; blank = the line's usual behaviour"),
        ("notes", "str", "", "Assumption behind the figure"),
    ],
    "actual_costs": [
        ("month", "date", None, "Plant P&L: first day of the month (month-end close)"),
        ("cost_line", "str", "", "Money lines (revenue, material, labour_cost, overtime_premium, maintenance, utilities, indirect_labour, other_overhead) or drivers (volume_units, labour_hours, earned_hours, overtime_hours, scrap_value, scrap_units, downtime_min)"),
        ("wc_id", "str", "", "Work centre (labour, overtime, scrap and downtime lines); blank = plant"),
        ("product_family", "str", "", "Product family (volume_units, revenue); blank = all"),
        ("shift", "str", "", "Shift (labour lines); blank = all"),
        ("amount", "float", 0.0, "Actual amount for the month"),
        ("notes", "str", "", "Source or comment"),
    ],
    "savings_log": [
        ("savings_id", "str", "", "Plant P&L: unique improvement ID"),
        ("source_type", "str", "Kaizen event", "Kaizen event | Countermeasure | Lever"),
        ("source_id", "str", "", "Kaizen event_id, countermeasure cm_id or lever name"),
        ("description", "str", "", "What changed"),
        ("cost_line", "str", "direct_labour", "P&L line the saving lands on (direct_labour, material, overtime_premium, maintenance, ...)"),
        ("wc_id", "str", "", "Work centre; blank = plant"),
        ("monthly_saving", "float", 0.0, "Expected saving per month"),
        ("start_month", "date", None, "First month the saving counts"),
        ("verified", "bool", False, "True once the saving is seen in the month-end figures"),
        ("notes", "str", "", "How it was measured"),
    ],
    "actions": [
        ("action_id", "str", "", "Action ID"),
        ("area", "str", "", "Planning area"),
        ("order_id", "str", "", "Related order or work centre"),
        ("action", "str", "", "Action description"),
        ("owner", "str", "", "Person or role responsible"),
        ("due_date", "date", None, "Target completion date"),
        ("status", "str", "Open", "Open | In progress | Done"),
        ("impact_note", "str", "", "Expected operational benefit"),
    ],
}


@dataclass
class Dataset:
    settings: Settings
    orders: pd.DataFrame
    items: pd.DataFrame
    bom: pd.DataFrame
    suppliers: pd.DataFrame
    purchase_orders: pd.DataFrame
    work_centers: pd.DataFrame
    routings: pd.DataFrame
    capacity_calendar: pd.DataFrame
    operators: pd.DataFrame
    skills: pd.DataFrame
    shift_log: pd.DataFrame
    hourly_output: pd.DataFrame
    quality_events: pd.DataFrame
    safety_events: pd.DataFrame
    erp_variances: pd.DataFrame
    countermeasures: pd.DataFrame
    actions: pd.DataFrame = field(default_factory=lambda: empty_table("actions"))
    overrides: pd.DataFrame = field(default_factory=lambda: empty_table("overrides"))
    material_status: pd.DataFrame = field(default_factory=lambda: empty_table("material_status"))
    customers: pd.DataFrame = field(default_factory=lambda: empty_table("customers"))
    sales_orders: pd.DataFrame = field(default_factory=lambda: empty_table("sales_orders"))
    order_lines: pd.DataFrame = field(default_factory=lambda: empty_table("order_lines"))
    promise_log: pd.DataFrame = field(default_factory=lambda: empty_table("promise_log"))
    order_events: pd.DataFrame = field(default_factory=lambda: empty_table("order_events"))
    wo_actuals: pd.DataFrame = field(default_factory=lambda: empty_table("wo_actuals"))
    sku_specs: pd.DataFrame = field(default_factory=lambda: empty_table("sku_specs"))
    changeover_matrix: pd.DataFrame = field(default_factory=lambda: empty_table("changeover_matrix"))
    job_log: pd.DataFrame = field(default_factory=lambda: empty_table("job_log"))
    work_elements: pd.DataFrame = field(default_factory=lambda: empty_table("work_elements"))
    time_studies: pd.DataFrame = field(default_factory=lambda: empty_table("time_studies"))
    observations: pd.DataFrame = field(default_factory=lambda: empty_table("observations"))
    standards: pd.DataFrame = field(default_factory=lambda: empty_table("standards"))
    line_balance: pd.DataFrame = field(default_factory=lambda: empty_table("line_balance"))
    crew_options: pd.DataFrame = field(default_factory=lambda: empty_table("crew_options"))
    labour_log: pd.DataFrame = field(default_factory=lambda: empty_table("labour_log"))
    kaizen_events: pd.DataFrame = field(default_factory=lambda: empty_table("kaizen_events"))
    a3: pd.DataFrame = field(default_factory=lambda: empty_table("a3"))
    doc_revisions: pd.DataFrame = field(default_factory=lambda: empty_table("doc_revisions"))
    cost_rates: pd.DataFrame = field(default_factory=lambda: empty_table("cost_rates"))
    selling_prices: pd.DataFrame = field(default_factory=lambda: empty_table("selling_prices"))
    budget: pd.DataFrame = field(default_factory=lambda: empty_table("budget"))
    actual_costs: pd.DataFrame = field(default_factory=lambda: empty_table("actual_costs"))
    savings_log: pd.DataFrame = field(default_factory=lambda: empty_table("savings_log"))

    def supplier_names(self) -> dict[str, str]:
        if self.suppliers.empty:
            return {}
        return dict(zip(self.suppliers["supplier_id"], self.suppliers["name"], strict=False))

    def wc_names(self) -> dict[str, str]:
        if self.work_centers.empty:
            return {}
        return dict(zip(self.work_centers["wc_id"], self.work_centers["name"], strict=False))


def empty_table(name: str) -> pd.DataFrame:
    cols = {c: pd.Series(dtype="object") for c, _, _, _ in SCHEMA[name]}
    return normalize(name, pd.DataFrame(cols))


def _to_bool(series: pd.Series, default: bool = False) -> pd.Series:
    if pd.api.types.is_bool_dtype(series):
        return series.fillna(default)
    mapped = (
        series.astype(str)
        .str.strip()
        .str.lower()
        .map({"true": True, "1": True, "yes": True, "y": True, "false": False, "0": False, "no": False, "n": False})
    )
    return mapped.where(mapped.notna(), default).astype(bool)


def normalize(name: str, df: pd.DataFrame | None) -> pd.DataFrame:
    """Coerce columns, types, and defaults to match SCHEMA[name]."""
    spec = SCHEMA[name]
    if df is None or df.empty:
        out = pd.DataFrame({c: pd.Series(dtype="object") for c, _, _, _ in spec})
    else:
        out = df.copy()
        out.columns = [str(c).strip().lower() for c in out.columns]
        if name == "material_status" and "order_id" not in out.columns and "project_id" in out.columns:
            out = out.rename(columns={"project_id": "order_id"})   # FlowLine's export keys on project_id
    for col, kind, default, _ in spec:
        if col not in out.columns:
            out[col] = default
        if kind == "str":
            s = out[col].where(out[col].notna(), default if default is not None else "")
            out[col] = s.astype(str).replace({"nan": "", "None": "", "<NA>": ""}).str.strip()
        elif kind == "float":
            out[col] = pd.to_numeric(out[col], errors="coerce").fillna(float(default or 0.0)).astype(float)
        elif kind == "int":
            out[col] = np.round(pd.to_numeric(out[col], errors="coerce").fillna(int(default or 0))).astype(int)
        elif kind == "bool":
            out[col] = _to_bool(out[col], bool(default))
        elif kind == "date":
            out[col] = pd.to_datetime(out[col], errors="coerce")
    return out[[c for c, _, _, _ in spec]]


def settings_to_df(s: Settings) -> pd.DataFrame:
    rows = [
        ("company", s.company, "Company or plant display name"),
        ("as_of_date", s.as_of_date.isoformat(), "Planning snapshot date (YYYY-MM-DD)"),
        ("currency", s.currency, "Currency symbol for cost and revenue displays"),
        ("horizon_weeks", str(s.horizon_weeks), "Finite scheduling horizon in weeks"),
        ("ot_multiplier", str(s.ot_multiplier), "Overtime cost multiplier vs base wage"),
        ("subcontract_markup", str(s.subcontract_markup), "Subcontract rate multiplier when not specified"),
        ("target_otd_pct", str(s.target_otd_pct), "Customer on-time delivery target (%)"),
        ("target_fpy_pct", str(s.target_fpy_pct), "First-pass yield quality target (%)"),
        ("target_attainment_pct", str(s.target_attainment_pct), "Daily schedule attainment target (%)"),
        ("target_productivity_pct", str(s.target_productivity_pct), "Earned vs actual labour productivity target (%)"),
        ("max_util_pct", str(s.max_util_pct), "Work centre overload warning threshold (%)"),
        ("past_due_arrival_days", str(s.past_due_arrival_days), "Assumed days from today for past-due POs to arrive"),
        ("erp_max_age_days", str(s.erp_max_age_days), "Max age in days before an open ERP exception turns overdue"),
        ("shop_day_start_hour", str(s.shop_day_start_hour), "Day shift start hour (24h)"),
        ("shop_now_hour", str(s.shop_now_hour), "Current clock hour for intra-shift attainment"),
        ("levelling_min_priority", str(s.levelling_min_priority), "Minimum priority tier eligible for slack levelling (e.g. 3)"),
        ("levelling_min_slack_days", str(s.levelling_min_slack_days), "Minimum slack workdays required before levelling defers an order"),
        ("levelling_defer_fraction", str(s.levelling_defer_fraction), "Fraction of excess slack deferred when levelling (0..1)"),
        ("levelling_max_defer_days", str(s.levelling_max_defer_days), "Max working days a flexible job may be deferred by levelling"),
        ("levelling_safety_buffer_days", str(s.levelling_safety_buffer_days), "Minimum working days buffer preserved before due date"),
        ("rebalance_assist_factor", str(s.rebalance_assist_factor), "Cell output boost fraction per extra cross-trained assist operator"),
        ("overtime_trigger", s.overtime_trigger, "When overtime activates: late_or_risk | priority_1_2 | any_queue"),
        ("overtime_risk_buffer_days", str(s.overtime_risk_buffer_days), "Buffer days before due date below which late_or_risk triggers OT"),
        ("frozen_days", str(s.frozen_days), "Frozen horizon working days protected when locking to a published plan"),
        ("order_release_buffer_days", str(s.order_release_buffer_days), "Order Promise: working days from today before a new work order can start"),
        ("default_pack_ship_days", str(s.default_pack_ship_days), "Order Promise: working days from finish to shipment when the customer has none"),
    ]
    return pd.DataFrame(rows, columns=["setting", "value", "description"])


def parse_settings(df: pd.DataFrame | None) -> Settings:
    s = Settings()
    if df is None or df.empty:
        return s
    d = df.copy()
    d.columns = [str(c).strip().lower() for c in d.columns]
    if "setting" not in d.columns or "value" not in d.columns:
        return s
    kv = {str(r.setting).strip().lower(): str(r.value).strip() for r in d.itertuples() if pd.notna(r.setting)}
    if kv.get("company"):
        s.company = kv["company"]
    if kv.get("as_of_date"):
        dt = pd.to_datetime(kv["as_of_date"], errors="coerce")
        if pd.notna(dt):
            s.as_of_date = dt.date()
    if kv.get("currency"):
        s.currency = kv["currency"]
    if kv.get("overtime_trigger") in OVERTIME_TRIGGERS:
        s.overtime_trigger = kv["overtime_trigger"]
    for attr in (
        "horizon_weeks", "past_due_arrival_days", "erp_max_age_days",
        "levelling_min_priority", "levelling_min_slack_days", "levelling_max_defer_days",
        "levelling_safety_buffer_days", "overtime_risk_buffer_days", "frozen_days",
        "order_release_buffer_days", "default_pack_ship_days",
    ):
        if attr in kv:
            try:
                setattr(s, attr, int(float(kv[attr])))
            except ValueError:
                pass
    for attr in (
        "ot_multiplier", "subcontract_markup", "target_otd_pct", "target_fpy_pct",
        "target_attainment_pct", "target_productivity_pct", "max_util_pct",
        "shop_day_start_hour", "shop_now_hour", "levelling_defer_fraction", "rebalance_assist_factor",
    ):
        if attr in kv:
            try:
                setattr(s, attr, float(kv[attr]))
            except ValueError:
                pass
    return s


def find_bom_cycles(bom: pd.DataFrame) -> list[list[str]]:
    """Detect circular BOM loops via depth-first search; returns list of cycle paths."""
    adj: dict[str, list[str]] = {}
    for r in bom.itertuples():
        if r.parent_item and r.component_item:
            adj.setdefault(str(r.parent_item), []).append(str(r.component_item))

    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []
    cycles: list[list[str]] = []

    def dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in adj.get(node, []):
            st = state.get(nxt, 0)
            if st == 1:
                idx = stack.index(nxt)
                cycles.append([*stack[idx:], nxt])
            elif st == 0:
                dfs(nxt)
        stack.pop()
        state[node] = 2

    for n in sorted(adj):
        if state.get(n, 0) == 0:
            dfs(n)
    return cycles


def validate_dataset(data: Dataset) -> list[ValidationIssue]:
    """Comprehensive schema, domain, referential, routing, and BOM cycle validation."""
    issues: list[ValidationIssue] = []
    if data.orders.empty:
        issues.append(ValidationIssue("error", "orders", "No customer orders found."))
    if data.items.empty:
        issues.append(ValidationIssue("error", "items", "No items master found."))
    if data.work_centers.empty:
        issues.append(ValidationIssue("error", "work_centers", "No work centres defined."))
    if data.routings.empty:
        issues.append(ValidationIssue("error", "routings", "No manufacturing routings defined."))

    item_ids = set(data.items["item_id"]) - {""}
    wc_ids = set(data.work_centers["wc_id"]) - {""}
    routed_keys = set(data.routings["product_family"]) - {""}
    routed_items = set(data.items.loc[data.items["product_family"].isin(routed_keys), "item_id"]) if not data.items.empty else set()

    # Duplicate primary keys
    if not data.orders.empty:
        dup_o = data.orders["order_id"][data.orders["order_id"].duplicated()].unique().tolist()
        if dup_o:
            issues.append(ValidationIssue("error", "orders", f"Duplicate order_id(s): {', '.join(dup_o)}"))
    if not data.items.empty:
        dup_i = data.items["item_id"][data.items["item_id"].duplicated()].unique().tolist()
        if dup_i:
            issues.append(ValidationIssue("error", "items", f"Duplicate item_id(s): {', '.join(dup_i)}"))
    if not data.work_centers.empty:
        dup_w = data.work_centers["wc_id"][data.work_centers["wc_id"].duplicated()].unique().tolist()
        if dup_w:
            issues.append(ValidationIssue("error", "work_centers", f"Duplicate wc_id(s): {', '.join(dup_w)}"))

    # Orders checks
    for o in data.orders.itertuples():
        if not o.order_id:
            issues.append(ValidationIssue("error", "orders", "Blank order_id row found."))
        if o.item_id not in item_ids:
            issues.append(ValidationIssue("error", "orders", f"Order {o.order_id} references unknown item_id '{o.item_id}'."))
        if float(o.qty) <= 0:
            issues.append(ValidationIssue("error", "orders", f"Order {o.order_id} has non-positive qty ({o.qty})."))
        if o.product_family not in routed_keys and o.item_id not in routed_keys:
            issues.append(ValidationIssue("warning", "orders", f"Order {o.order_id} product_family '{o.product_family}' has no routing."))
        if pd.isna(o.due_date):
            issues.append(ValidationIssue("warning", "orders", f"Order {o.order_id} is missing a due_date."))
        if not (0.0 <= float(o.current_op_pct_complete) < 100.0):
            issues.append(ValidationIssue("error", "orders", f"Order {o.order_id} current_op_pct_complete ({o.current_op_pct_complete}) must be in [0, 100)."))

    # Items checks & unrouted Make sub-assemblies
    bom_parents = set(data.bom["parent_item"]) if not data.bom.empty else set()
    top_items = set(data.orders["item_id"]) if not data.orders.empty else set()
    for it in data.items.itertuples():
        if float(it.on_hand) < 0 or float(it.std_cost) < 0:
            issues.append(ValidationIssue("error", "items", f"Item {it.item_id} has negative on_hand or std_cost."))
        if it.item_type == "Make" and it.item_id in bom_parents and it.item_id not in top_items and it.item_id not in routed_keys and it.item_id not in routed_items:
            issues.append(
                ValidationIssue(
                    "warning",
                    "items",
                    f"Make sub-assembly '{it.item_id}' has no routing in routings; fixed lead_time_days ({it.lead_time_days}d) offset will be used without shop capacity loading.",
                )
            )

    # BOM checks & circular loop detection
    for b in data.bom.itertuples():
        if b.parent_item not in item_ids:
            issues.append(ValidationIssue("warning", "bom", f"BOM parent '{b.parent_item}' is not in items."))
        if b.component_item not in item_ids:
            issues.append(ValidationIssue("error", "bom", f"BOM component '{b.component_item}' is not in items."))
        if float(b.qty_per) <= 0:
            issues.append(ValidationIssue("error", "bom", f"BOM {b.parent_item} -> {b.component_item} has qty_per <= 0 ({b.qty_per})."))
        if float(b.scrap_pct) < 0:
            issues.append(ValidationIssue("error", "bom", f"BOM {b.parent_item} -> {b.component_item} has negative scrap_pct."))

    for cyc in find_bom_cycles(data.bom):
        issues.append(ValidationIssue("error", "bom", f"Circular BOM loop detected: {' -> '.join(cyc)}"))

    # Work centres checks
    for wc in data.work_centers.itertuples():
        if int(wc.machines) <= 0 or float(wc.hours_per_shift) <= 0 or int(wc.shifts_per_day) <= 0:
            issues.append(ValidationIssue("error", "work_centers", f"Work centre {wc.wc_id} must have positive machines, shifts_per_day, and hours_per_shift."))
        if not (1 <= int(wc.days_per_week) <= 7):
            issues.append(ValidationIssue("error", "work_centers", f"Work centre {wc.wc_id} days_per_week ({wc.days_per_week}) must be 1..7."))
        if not (0.0 < float(wc.efficiency_pct) <= 150.0):
            issues.append(ValidationIssue("error", "work_centers", f"Work centre {wc.wc_id} efficiency_pct ({wc.efficiency_pct}) out of valid range (0, 150]."))

    # Routings checks
    if not data.routings.empty:
        dup_rt = data.routings[data.routings.duplicated(subset=["product_family", "seq"], keep=False)]
        if not dup_rt.empty:
            fams = sorted(dup_rt["product_family"].unique())
            issues.append(ValidationIssue("error", "routings", f"Duplicate routing seq numbers in: {', '.join(fams)}"))
        for r in data.routings.itertuples():
            if not r.wc_id or r.wc_id not in wc_ids:
                issues.append(ValidationIssue("error", "routings", f"Routing '{r.product_family}' seq {r.seq} references missing/unknown wc_id '{r.wc_id}'."))
            if int(r.seq) <= 0:
                issues.append(ValidationIssue("error", "routings", f"Routing '{r.product_family}' has non-positive seq ({r.seq})."))
            if float(r.setup_hours) < 0 or float(r.run_hours_per_unit) < 0:
                issues.append(ValidationIssue("error", "routings", f"Routing '{r.product_family}' seq {r.seq} has negative setup or run hours."))
            if int(r.max_parallel) < 1:
                issues.append(ValidationIssue("error", "routings", f"Routing '{r.product_family}' seq {r.seq} max_parallel must be >= 1."))

    return issues
