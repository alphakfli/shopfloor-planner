"""Core data structures, table schemas, validation, and normalization."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

ACTIVE_ORDER_STATUSES = ("Open", "Released", "In progress")
COMPLETED_STATUS = "Completed"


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


@dataclass
class ValidationIssue:
    severity: str       # "error" | "warning"
    table: str
    message: str


# Schema registry: table_name -> list of (col_name, kind, default, description)
# kind: "str" | "float" | "int" | "bool" | "date"
SCHEMA: dict[str, list[tuple[str, str, object, str]]] = {
    "orders": [
        ("order_id", "str", "", "Unique customer order / job number (e.g. CO-2401)"),
        ("customer", "str", "", "Fictional customer account name"),
        ("project_name", "str", "", "Short description of the make-to-order job"),
        ("item_id", "str", "", "Top-level finished item ID in items"),
        ("product_family", "str", "", "Routing family (Pylon Sign, Channel Letters, Digital Totem, Retail Rollout, Wayfinding)"),
        ("colour_group", "str", "Standard White", "Coating / print setup family used to batch changeovers"),
        ("qty", "float", 1.0, "Ordered quantity in finished units"),
        ("priority", "int", 2, "1 = Critical / Rush, 2 = High, 3 = Standard, 4 = Flexible"),
        ("order_date", "date", None, "Date customer order was booked"),
        ("design_ready_date", "date", None, "Date technical drawings / print proofs are approved"),
        ("design_approved", "bool", True, "True if engineering / artwork sign-off is complete"),
        ("planned_release_date", "date", None, "Target date to release job traveller to shop floor"),
        ("due_date", "date", None, "Customer required ship / installation date"),
        ("sell_price", "float", 0.0, "Total contract sell value"),
        ("penalty_per_day", "float", 0.0, "Late delivery liquidated damages or expedite risk per day late"),
        ("status", "str", "Open", "Open | Released | In progress | Completed"),
        ("from_seq", "int", 10, "Current routing sequence step (10 if not started; >10 if partially complete)"),
        ("notes", "str", "", "Planner notes"),
    ],
    "items": [
        ("item_id", "str", "", "Unique part or assembly ID"),
        ("description", "str", "", "Part or sub-assembly description"),
        ("item_type", "str", "Buy", "Make (in-house assembly) or Buy (purchased raw material / component)"),
        ("uom", "str", "EA", "Unit of measure (EA, SET, SHEET, M, KIT)"),
        ("lead_time_days", "int", 7, "Standard purchasing or sub-assembly lead time in calendar days"),
        ("std_cost", "float", 0.0, "Standard unit cost (material cost for Buy; rolled or processing cost for Make)"),
        ("on_hand", "float", 0.0, "Unrestricted stock currently in warehouse"),
        ("safety_stock", "float", 0.0, "Target buffer stock for common / repeat items"),
        ("long_lead", "bool", False, "True if long-lead component requiring early procurement tracking"),
        ("primary_supplier_id", "str", "", "Default supplier ID for Buy items"),
        ("expedite_fee", "float", 0.0, "Typical air-freight / rush fee to pull in an unplaced order"),
        ("expedite_save_days", "int", 0, "Days saved when expediting a new order"),
    ],
    "bom": [
        ("parent_item", "str", "", "Parent Make item ID"),
        ("component_item", "str", "", "Child Make or Buy component item ID"),
        ("qty_per", "float", 1.0, "Net quantity required per 1 unit of parent"),
        ("scrap_pct", "float", 0.0, "Expected process scrap allowance (%)"),
        ("notes", "str", "", "BOM engineering note"),
    ],
    "suppliers": [
        ("supplier_id", "str", "", "Unique supplier code"),
        ("name", "str", "", "Fictional supplier name"),
        ("category", "str", "", "Commodity category (Extrusions, LED & Power, Substrates, Coatings, Displays, Hardware)"),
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
        ("department", "str", "", "Shop department (Pre-Press, Fabrication, Print, Finishing, Assembly, Shipping)"),
        ("machines", "int", 1, "Number of parallel stations / machines"),
        ("shifts_per_day", "int", 2, "Active shifts per day (1, 2, or 3 for 24h)"),
        ("hours_per_shift", "float", 8.0, "Paid productive hours per shift"),
        ("days_per_week", "int", 5, "Standard operating days per week"),
        ("efficiency_pct", "float", 90.0, "Historical OEE / labour efficiency factor (%)"),
        ("hourly_rate", "float", 65.0, "Standard burdened machine + labour rate per hour"),
        ("ot_hourly_rate", "float", 92.0, "Overtime burdened rate per hour"),
        ("max_ot_hours_week", "float", 24.0, "Maximum practical overtime hours per week"),
        ("subcontract_capable", "bool", False, "True if overflow hours can be subcontracted to an outside shop"),
        ("subcontract_rate_hr", "float", 115.0, "Effective cost per standard hour when outsourced"),
        ("min_operators_shift", "int", 2, "Minimum qualified operators needed per active shift"),
    ],
    "routings": [
        ("product_family", "str", "", "Product family matching orders.product_family"),
        ("seq", "int", 10, "Operation sequence number (10, 20, 30...)"),
        ("wc_id", "str", "", "Work centre performing the operation"),
        ("operation", "str", "", "Operation description"),
        ("setup_hours", "float", 1.0, "Changeover / setup hours when switching product or colour family"),
        ("run_hours_per_unit", "float", 1.0, "Machine / station hours per unit"),
        ("labour_hours_per_unit", "float", 1.0, "Direct operator hours per unit"),
        ("transfer_batch_days", "int", 0, "Queue / cure / dry lag days before next step can finish"),
    ],
    "capacity_calendar": [
        ("week_start", "date", None, "Monday of the affected week"),
        ("wc_id", "str", "ALL", "Work centre ID or ALL for plant-wide holiday / PM shutdown"),
        ("available_pct", "float", 100.0, "Percentage of normal weekly capacity available"),
        ("reason", "str", "", "Reason (Preventive maintenance, Holiday, Press calibration)"),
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
        ("defect_type", "str", "", "Non-conformance category (Weld porosity, Colour delta, LED dim, Delamination, Cut tolerance)"),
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
    ],
    "actions": [
        ("action_id", "str", "", "Action ID"),
        ("area", "str", "", "Planning area (Schedule, Levelling, Materials, Staffing, Quality, ERP)"),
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
        ("erp_max_age_days", str(s.erp_max_age_days), "Maximum age in days before an open ERP exception turns overdue"),
        ("shop_day_start_hour", str(s.shop_day_start_hour), "Day shift start hour (24h)"),
        ("shop_now_hour", str(s.shop_now_hour), "Current clock hour for intra-shift attainment"),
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
    for attr in ("horizon_weeks", "past_due_arrival_days", "erp_max_age_days"):
        if attr in kv:
            try:
                setattr(s, attr, int(float(kv[attr])))
            except ValueError:
                pass
    for attr in (
        "ot_multiplier", "subcontract_markup", "target_otd_pct", "target_fpy_pct",
        "target_attainment_pct", "target_productivity_pct", "max_util_pct",
        "shop_day_start_hour", "shop_now_hour",
    ):
        if attr in kv:
            try:
                setattr(s, attr, float(kv[attr]))
            except ValueError:
                pass
    return s


def validate_dataset(data: Dataset) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if data.orders.empty:
        issues.append(ValidationIssue("error", "orders", "No customer orders found."))
    if data.items.empty:
        issues.append(ValidationIssue("error", "items", "No items master found."))
    if data.work_centers.empty:
        issues.append(ValidationIssue("error", "work_centers", "No work centres defined."))
    if data.routings.empty:
        issues.append(ValidationIssue("error", "routings", "No manufacturing routings defined."))

    item_ids = set(data.items["item_id"])
    wc_ids = set(data.work_centers["wc_id"])
    fams = set(data.routings["product_family"])

    for o in data.orders.itertuples():
        if o.item_id not in item_ids:
            issues.append(ValidationIssue("error", "orders", f"Order {o.order_id} references unknown item_id '{o.item_id}'."))
        if o.product_family not in fams:
            issues.append(ValidationIssue("warning", "orders", f"Order {o.order_id} product_family '{o.product_family}' has no routing."))
        if pd.isna(o.due_date):
            issues.append(ValidationIssue("warning", "orders", f"Order {o.order_id} is missing a due_date."))

    for b in data.bom.itertuples():
        if b.parent_item not in item_ids:
            issues.append(ValidationIssue("warning", "bom", f"BOM parent '{b.parent_item}' is not in items."))
        if b.component_item not in item_ids:
            issues.append(ValidationIssue("error", "bom", f"BOM component '{b.component_item}' is not in items."))

    for r in data.routings.itertuples():
        if r.wc_id not in wc_ids:
            issues.append(ValidationIssue("error", "routings", f"Routing {r.product_family} seq {r.seq} references unknown wc_id '{r.wc_id}'."))

    return issues
