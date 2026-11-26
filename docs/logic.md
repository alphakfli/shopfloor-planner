# Scheduling, Levelling & Trade-Off Logic

This document explains the deterministic calculations inside `src/shopfloor/`.

---

## 1. Multi-Level BOM Netting & Clear-to-Release (`bom_mrp.py`)

1. **Order Allocation Priority**: Active orders are allocated supply in sequence of operational commitment: `In progress` → `Released` → `Open` (ordered by `priority`, `planned_release_date`, and `due_date`).
2. **Sub-Assembly Netting**: When exploding a `Make` sub-assembly (`level > 0`), unrestricted `on_hand` stock of that sub-assembly is netted first. Only the remaining net quantity is exploded to child components, with child `need_date` offset earlier by the sub-assembly's `lead_time_days` and child gross quantity adjusted by `(1 + scrap_pct / 100)`.
3. **Pegged vs. Free Supply Lots**: For `Buy` components, open purchase order lines pegged to a specific `order_id` are allocated exclusively to that order first; remaining requirements draw from `Stock` (available on `as_of_date`) and unpegged `PO` lines in expected arrival order.
4. **Past-Due & Expedited POs**:
   - Any PO with `promised_date < as_of_date` is flagged `Past due` and assumed to arrive `as_of_date + past_due_arrival_days`.
   - When `expedite_pos=True`, expeditable POs pull forward by `days_saved_if_expedited` (floored at `as_of_date + 1 day`), accumulating `expedite_cost` only for PO lots actually consumed by open orders.
5. **Release Gate Date**:
   $$\text{Release Gate} = \max(\text{As-Of Date},\ \text{Material Ready Date},\ \text{Design Ready Date if unapproved})$$

---

## 2. Finite-Capacity Multi-Step Scheduling (`scheduler.py`)

1. **Daily Effective Capacity**: Across `horizon_weeks × 5` working days, each work centre's daily straight-time capacity (in standard hours) is:
   $$C_{\text{reg}}(w, d) = \text{machines} \times \text{shifts} \times \text{hours/shift} \times \frac{\text{efficiency}\%}{100} \times \text{staff\_factor}(w) \times \text{calendar\_factor}(w, d)$$
   where `staff_factor(w) = min(1.0, assigned_operators / required_operators)`.
2. **Routing Precedence & Changeovers**: Each order steps through `routings` in ascending `seq`. If a work centre runs consecutive operations in the same week matching the previous job's `colour_group` (for Coating/Print) or `product_family:colour_group`, `setup_hours` is multiplied by `0.35` (65% campaign changeover reduction).
3. **Finite Loading Cascade**: On each working day `d >= earliest_start`:
   - Consume available regular capacity `reg_left[wc, d]`.
   - If regular capacity is exhausted and overtime is enabled (`overtime_cap_pct > 0`) for urgent/queued orders, consume up to `ot_left[wc, d]`.
   - If `subcontract_overflow=True`, the work centre is `subcontract_capable`, and the step approaches/exceeds `due_date`, offload remaining hours to subcontract capacity at `subcontract_rate_hr`.

---

## 3. Interactive Levelling, Balancing & Trade-Off Frontier (`levelling.py`)

1. **Heijunka Slack Levelling (`level_load=True`)**: Orders with `priority >= 3` (Standard/Flexible) and raw slack `>= 7` working days defer their earliest release by `min(8 workdays, 0.6 × (raw_slack - 5))`, preserving at least a 5-workday safety buffer while smoothing Weeks 1–2 peak utilization.
2. **Cross-Trained Crew Rebalancing (`rebalance_operators=True`)**: Scans `operators` and `skills` (`skill_level >= 3`) on the same shift to transfer operators from cells with surplus headcount (or low backlog) into cells with staffing shortfalls or `>= 2.2` weeks of routing backlog.
3. **Line Balance Efficiency**:
   $$\text{Line Balance Efficiency}\% = \frac{\text{Mean 4-Week Work-Centre Utilization}\%}{\text{Peak Bottleneck 4-Week Utilization}\%} \times 100$$
4. **Net Financial Benefit (Trade-Off Matrix)**:
   $$\text{Net Benefit} = (\text{Baseline Penalty Exposure} - \text{Scenario Penalty Exposure}) - (\text{OT Cost} + \text{Subcontract Premium} + \text{PO Expedite Fees})$$
