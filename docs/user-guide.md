# User Guide & Daily Workflows

**ShopFloor Planner** supports the three core operational roles in a make-to-order manufacturing plant:

1. **Production Supervisor (06:00 Shift Huddle — Tier 1 & Tier 2 SQDCC)**
2. **Senior Production Scheduler (08:30 Finite Schedule, Levelling & Release Gate)**
3. **Production Manager (10:00 Trade-Off Decisions, Cross-Training & ERP Variance Review)**

---

## Workflow 1: Morning Tier 1 / Tier 2 Shop-Floor Huddle (Production Supervisor)

1. Open **Daily Shop Floor (SQDCC)**.
2. Review the five **SQDCC cards** (`Safety`, `Quality`, `Delivery`, `Cost`, `Cash`):
   - Any **Red** or **Amber** pillar highlights the exact work centre, safety tag-out, open CAPA, or overdue ERP item needing escalation.
3. Inspect **Today's Shift Execution by Work Centre** and **Today's Cumulative Output by Hour** to spot work centres falling behind intra-shift plan (e.g., `WC-03 Metal Forming & Welding` due to shielding-gas manifold downtime and Afternoon shift welder shortfall).
4. Log or update corrective actions directly in the **Editable Tier 2 Countermeasure Tracker**, then click **Tier 2 SQDCC Daily Board (.pdf)** in **Data & Exports** to print or share the single-page landscape board.

---

## Workflow 2: Job Release Gate & Multi-Level BOM Check (Senior Production Scheduler)

Before releasing a job traveller to Pre-Press or Laser/CNC, verify that **both engineering artwork/CAD sign-off and multi-level materials** are clear:

1. Open **Master Schedule & Gantt** and inspect the `Gate` (`ctb_status`) column:
   - `Ready now`: design approved and all stock on hand.
   - `Ready by release`: open POs arrive on or before planned release date.
   - `Design hold`: artwork/proof approval pending (e.g., `CO-2411`) — hold traveller and escalate with Project Management.
   - `Material delay`: a long-lead component arrives after planned release (e.g., `CO-2405` gated by `PO-8804` 55-in outdoor LCD panels).
2. Switch to **BOM, MRP & Long-Lead** and select any order to inspect its exploded Level 1 sub-assemblies and Level 2 purchased parts, plus **PO Exception Messages** (`Past due`, `Expedite`, `Push out`).

---

## Workflow 3: Zero-Cost Load Levelling & Line Balancing (Scheduler + Supervisor)

In the baseline schedule (**Base** button in the sidebar), Weeks 1–2 overload `WC-03` (Welding) and `WC-05` (UV Print) because flexible Priority 3 orders release early alongside urgent Priority 1 store openings, and colour coats run in random sequence.

Test the three **$0 Lean levers** in the sidebar (or click the **`$0 Lean`** preset button):

1. **Level flexible slack jobs (`$0`)**: Paces Priority 3+ orders that have 7+ workdays of slack (`CO-2406`, `CO-2408`, `CO-2412`, etc.) into Weeks 3–4, clearing bottleneck queues in Weeks 1–2 without jeopardizing a single flexible due date.
2. **Batch colour / setup campaigns (`$0`)**: Sequences matching `Midnight Navy`, `Forest Green`, `Transit Slate`, and `Warm Espresso` jobs consecutively so `WC-04` (Powder Booth) and `WC-05` (UV Print) save ~65% of wash and media changeover hours.
3. **Rebalance cross-trained crew (`$0`)**: Uses the skills matrix to move certified Level 3 cross-trained operators from lighter cells (`WC-02` / `WC-07`) into short/overloaded cells (`WC-03` Welding & `WC-06` Electrical/LED).

Watch the top KPI strip update immediately with live deltas against the Base Case!

---

## Workflow 4: Paid Trade-Off Decisions (Production Manager)

When material delays or extreme demand spikes remain after `$0` Lean levelling:

1. Open **Levelling & Trade-offs** and examine the **Cost vs. On-Time Delivery Trade-Off Frontier** and **7-Option Strategy Matrix**.
2. Compare **Incremental Cost** (Overtime + Subcontract + Air-Freight PO Expedite) directly against **Contract Late Penalties Avoided** (`Net financial gain`).
3. Review **Order-by-Order Recovery Prescriptions** at the bottom of the tab to see whether a late order needs a `$0` queue resequence, a `$900–$1,450` long-lead PO expedite, or targeted bottleneck overtime.
4. Promote chosen actions in **Alerts & Action Log** and export the **Schedule & Trade-Off Pack (.pdf)** or **Formatted Excel Report (.xlsx)** for the weekly operations meeting.
