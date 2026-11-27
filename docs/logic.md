# APS Scheduling, Levelling & Trade-Off Logic (v0.2.0)

This document specifies the deterministic mathematical rules in `src/shopfloor/`. All plant parameters live in `settings` and `work_centers` — no work-centre IDs or setup multipliers are hard-coded.

---

## 1. Multi-Level BOM Netting, Cycle Detection & Sub-Assembly Work Orders (`bom_mrp.py`)

1. **Cycle Detection**: `find_bom_cycles` performs a 3-color depth-first search (`unvisited / visiting / done`) across `bom` before explosion or cost rollup, reporting exact cycle paths (`A -> B -> C -> A`).
2. **Sub-Assembly Netting & Routing Link**:
   - Every `Make` item at `level > 0` nets unrestricted `on_hand` stock first.
   - Any positive `net_qty` generates a **Sub-Assembly Work Order** linked to the parent operation sequence `consume_at_seq`.
   - If `sub_item_id` has steps in `routings`, the finite scheduler loads those operations onto shop work centres and gates parent step `consume_at_seq` on sub-assembly completion (`completed_date + 1 day`). If unrouted, a fixed `lead_time_days` offset is applied and a validation warning is raised.

---

## 2. Per-Day Finite Capacity, Parallel Limits, WIP & Overflow (`scheduler.py`)

1. **Per-Day Calendar**: Builds `horizon_weeks × 7` calendar days starting on `as_of_date`. Each work centre runs on weekdays `< days_per_week`, modified by `capacity_calendar` exact-date entries (`Holiday` at `0%`, `Maintenance` partial `%`, and Saturday/weekend `Overtime_Shift` windows).
2. **Single-Job Parallel Machine Cap (`max_parallel`)**:
   $$\text{Effective Parallel} = \min\big(\text{step.max\_parallel},\ \text{wc.machines},\ \lceil \text{qty} \rceil\big)$$
   $$\text{Job Daily Ceiling}(w, d) = C_{\text{day}}(w, d) \times \frac{\text{Effective Parallel}}{\text{wc.machines}}$$
   *(Guarantees a `qty = 1` job can never run across 2 machines at once.)*
3. **WIP Partial Completion**: On an `In progress` order at `seq == from_seq` with `current_op_pct_complete > 0`, `setup_hours = 0` and remaining run hours scale by $(1 - \text{pct}/100)$. `Completed` orders use `actual_finish_date` (never an invented `due_date`).
4. **Explicit Overtime Policy (`overtime_trigger`)**:
   - `late_or_risk` (default): Overtime hours are drawn **only** when projected finish exceeds `due_date - overtime_risk_buffer_days`.
   - `priority_1_2`: Overtime allowed only on Priority 1–2 orders.
   - `any_queue`: Overtime allowed whenever regular hours fill up.
5. **Realistic Subcontracting**: Capped weekly per work centre by `subcontract_max_hrs_week`, adds `subcontract_lead_days` calendar days before the next step starts, and books full external cash cost `sub_hours × subcontract_rate_hr` (since short-term straight-time shop wages are fixed).
6. **Honest Beyond-Horizon Overflow**: If an operation still has `rem > 0` after the final calendar day of the horizon, leftover hours are recorded in `unscheduled_hours`, `scheduled_finish` is set to `NaT`, and `schedule_status = "Beyond horizon"`.

---

## 3. SQLite Versioning, Frozen Zone & Manual Pinning (`db.py`, `dispatch.py`)

1. **Dispatch Hierarchy**: `Active Manual Pins (priority_rank)` → `Frozen Horizon Orders (within frozen_days of published plan)` → `In progress` → `Chosen Dispatch Rule`.
2. **Schedule Stability %**: Comparing live schedule against published SQLite version `vN`:
   $$\text{Schedule Stability \%} = \frac{\text{Active Orders with } |\text{New Finish} - \text{Baseline Finish}| \le 1\text{ day}}{\text{Active Orders}} \times 100$$


## 4. Hand-off with FlowLine Materials Planner (`exchange.py`)

1. **Material status in.** `material_status` rows are matched on `order_id` (FlowLine's `project_id` column is read
   as `order_id`). For each matched order that is not completed:
   $$\text{Release gate} = \max(\text{As-of},\ \text{FlowLine material-ready},\ \text{design-ready if unapproved})$$
   Status maps Clear to build → *Ready now*, Clear by start → *Ready by release*, At risk / Late → *Material delay*,
   In build → *In progress*. The gate applies to every operation (`step_material_gates[(order, 0)]`) and to the
   order's sub-assembly work orders; this app's own per-step gates and shortages for that order are dropped, so the
   two apps never disagree. Orders FlowLine does not list keep the internal MRP (`material_source`).
2. **Production schedule out.** One row per open order: first operation start, last operation finish, status (On
   time, At risk, Late, Beyond horizon) and bottleneck, stamped with the published plan version. An order whose
   release gate is after the horizon goes out as *After horizon* with no dates, so FlowLine keeps its own dates and
   does not read it as a capacity problem.
