# Kaizen & standard work

The industrial-engineering side of the shop floor: time studies give standard times, standards feed the routing and the
schedule, lines are balanced to takt, labour performance is measured against the standards, and kaizen events run on an
A3 whose countermeasures go into the countermeasure log. Open it on the **Kaizen & standard work** tab, which has five
pages: Kaizen, Time study, Line balance, Labour standards and Standard work. The two full sample companies carry sample
data; a third, small one shows the stopwatch, crew comparison and line trial.
All names and figures are fictional.

Built from the Kaizen & Standard Work module spec (Claude Doc). Decisions agreed on 1 Dec 2026:

1. A **routing step** is `product_family` + `seq`, because routings are per family. A setup standard may leave the
   family blank (with `seq` 0): it then covers every routing step on its work centre.
2. A **run** standard sets the step's run hours per unit (standard / 3600) and labour hours (x crew). A **setup**
   standard scales the step's setup hours, and the work centre's changeover matrix, by new / current standard.
   Approval goes through the Planning workbench: submitting a study proposes a draft with a `standard` action, someone
   else approves it, and it becomes a decision in force that every schedule run applies.
3. Labour data comes from a new `labour_log` table (clocked hours per operator), because the shift log has no operator.
4. A **line** is one routing step with a crew; stations are operator positions. Precedence comes from
   `work_elements.predecessors`. An approved rebalance that changes the number of stations proposes a `crew` action,
   which sets `routings.crew_size` (shown on the dispatch list).
5. The A3 current state is pulled from the data; FlowLine only exchanges material files, so its material status is
   shown instead of value stream data. The sign shop has fewer weeks of shift log history than 8.
6. Scenario 1 numbers: the setup study measures the setup itself (42 min today, 26 min after SMED); the routing's
   average setup on RDC-1 scales by the same ratio (51 to about 32 min); the job log's 68 min includes sequencing losses.
7. Scenario 3 is planted in `labour_log`; "assign training" adds Training rows to the actions list.
8. Document revisions are rows of `doc_revisions`; PDFs are generated from the data at that revision.
9. One tab with five pages rather than five new tabs.
10. Built in two steps (A: studies, standards, line balance, labour; B: kaizen A3, documents, scenario 1).

## Time study add-on: stopwatch, crew comparison, line trial

Built from the Time Study spec (Claude Doc). Everything sits on the existing **Time study** page, as four views; there is
no new page in the navigation.

- **Studies**: the study list, a new study with typed or pasted cycles, and the standards register. An element can have
  its own rating (blank = the study's rating).
- **Stopwatch**: pick an element, then Start, Lap at the end of each cycle, Undo, Stop. Timing runs in the browser
  (`app/stopwatch/`): each lap is the difference between two time stamps, so a slow connection does not change it. The run
  is kept in the browser and survives a refresh. Stop sends the laps to the app; a lap that arrives twice is saved once
  (known by its time stamp), and laps the app refuses stay on screen with the reason. A cycle can be marked abnormal with a
  reason during the run or afterwards: it stays on record but out of the average.
- **Crew comparison**: up to 4 options, each with its own stations and people per station, on the study's standard times.
  Options that miss demand are marked. More than one person at a station needs a confirmation that there is space and
  tooling for it. The chosen option goes to the Planning workbench as a proposal: its line cycle becomes the run time and
  its people the crew size.
- **Line trial**: a new product starts with an estimated, Provisional standard that does not change the plan. The trial's
  timed result is shown against it in seconds and percent, per element and in total, then submitted for approval.

Rules worth knowing:

- **Cycles still needed** is the larger of (n - valid cycles) and (10 - cycles timed). An abnormal cycle counts as timed.
- **Statuses** of a standard: Provisional, Draft, Proposed (waiting in the workbench), Approved, Retired, Rejected. Retired
  was called Superseded before; saved data is converted when it is loaded.
- Only an approved standard reaches the schedule, and the approver must be someone other than the proposer.
- Full precision is kept in the calculations; only the screens round.

| Crew comparison | Formula (`crew_options.evaluate_option`) |
| --- | --- |
| Station cycle | sum of the standard times at the station / people at the station |
| Line cycle | the longest station cycle |
| Units per hour, per shift | 3,600 / line cycle; available seconds / line cycle, rounded down |
| Units per labour hour | units per hour / total people |
| Balance efficiency | total standard time / (total people x line cycle) |
| Labour cost per unit | labour rate x total people / units per hour |
| Minimum people | total standard time / takt, rounded up |

## Calculations

| What | Formula | Code |
| --- | --- | --- |
| Observed time | mean of the valid cycles (abnormal cycles left out, listed with their reason) | `time_study.element_standard` |
| Normal time | observed x rating / 100 | same |
| Standard time | normal x (1 + allowance %); default allowance 12% (5 personal, 4 fatigue, 3 delay) | same |
| Sample size | n = (1.96 s / (0.05 x mean))², at least 10 cycles | `time_study.required_cycles` |
| Takt | available seconds per shift / demand per shift | `line_balance.takt_seconds` |
| Stations | largest candidate first, in precedence order, never over takt; hand moves are flagged | `line_balance.assign_stations`, `station_loads` |
| Balance efficiency | work content / (stations x takt); delay = 1 − efficiency | `line_balance.balance_metrics` |
| Line run time | bottleneck station / units per cycle; labour = run x stations | `standard_work.standard_action` |
| Earned hours | good units x standard labour hours per unit (routing, with the standards in force) | `standard_work.labour_performance` |
| Labour efficiency | earned / hours on standard work | `standard_work.labour_summary` |
| Utilization | hours on standard work / hours paid | same |
| Kaizen savings | KPI improvement x times a year x rate (labour rate per minute, or scrap cost) | `kaizen.savings` |
| Sustain | checks 30, 60, 90 days after the event; slipping back more than half the improvement reopens the event, a held 90-day check closes it | `kaizen.sustain_status`, `apply_sustain` |

## Tables

New: `work_elements`, `time_studies`, `observations`, `standards`, `line_balance`, `labour_log`, `kaizen_events`, `a3`,
`doc_revisions`, `crew_options`. Added for the time study add-on: `time_studies.element_ratings` and `study_type`,
`observations.source` and `recorded_at`, `standards.estimate_sec` and `element_estimates`. Changed: `routings.crew_size`; `countermeasures.event_id` and `expected_effect`. Column-by-column
descriptions are in [data-format.md](data-format.md).

In the app the study, standard, line, event, A3 and document tables start from the loaded data and are then kept in
SQLite per company, like actions and countermeasures.

## How a change reaches the plan

| Change | Path | Effect |
| --- | --- | --- |
| Study submitted | workbench draft with a `standard` action, proposed by name | waits for approval |
| Draft approved (by someone else) | decision in force; `sync_standards` marks the standard Approved and the old one Retired, with its end date | run or setup hours change in every schedule run; freed capacity shows on the load chart |
| Rebalance approved | balance saved as a new version; if stations change, a draft with a `crew` action | crew size on the routing step and the dispatch list |
| Kaizen countermeasure | row in `countermeasures` with `event_id` | SQDCC board and countermeasure log |
| New method | standard approved in the last 30 days | operators qualified on that work centre listed for retraining |
| New item (no study) | routing step has no approved standard | shown as Provisional; the routing's own time is used |
| Document revision | row in `doc_revisions` with date and approver | the revision current on any date can be rebuilt and printed |

## Sample data and demo scenarios

**Cedarline Box Co. (sheet plant)**

1. *Setup kaizen (KZ-01):* RDC-1's approved setup standard is 42 min (study TS-B01). The A3 shows the job-log setups,
   the SMED split and the new method's study TS-B02 at 26 min. Submit TS-B02 on the Time study page and approve the
   draft in the Planning workbench: RDC-1's setup hours drop and capacity is freed in the coming weeks.
2. *Line rebalance (LN-BND):* the bundling line runs on 3 stations at 450 unit loads a shift (takt 60 s). Raise demand
   to 540 (+20%): takt drops to 50 s and station 2 is over takt. Moving E5 (label) to station 1 and E6 (corner boards)
   to station 3, or showing the suggested balance, fixes it without a fourth person.
3. *Labour efficiency gap:* SFG-1's afternoon shift runs at 82% labour efficiency. The drill-down shows operators who
   are not yet independent on SFG-1; "Assign training" adds Training actions.

Other events: KZ-02 feed jams on FFG-2 (in sustain after the humid September), KZ-03 glue failures on SFG-1 (running,
linked to the board's countermeasure CM-01). Studies of the FFG-2 setup and the bundling line.

**Northstar Custom Signs & Graphics (sign shop)**: time studies of 6 routing steps (3 approved, 3 waiting: a 10%
faster blade assembly, an 8% slower template pack, a 6% faster UV print mode), the WC-07 kitting line, and 3 events
(WC-07 rebalance planned, a waste walk on the dock in sustain, 5S in the CNC cell closed). The kitting line's work
instruction has a second revision.

**Filling & Packing Demo Line (simulated data)**: one line, five elements, a new 500 ml pump bottle and its line trial
TS-F01. E5 starts from a 7.00 s estimate and is timed at 7.84 s (+12%). The estimates of E1 to E4 are assumed to be carried
over from a similar product. One person per element makes 3,443 units a shift against a demand of 4,500; three grouped
stations with the same five people make 5,184. Until an option is approved the last three orders are late; approving the
grouped stations brings them back on time.

## Known limits

- An unfinished stopwatch run is kept in that browser only: it cannot be continued on another device.

- Streamlit has no drag-and-drop: elements are moved between stations with a dropdown.
- The Changeovers tab still reads the data file's changeover matrix; an approved setup standard scales the matrix
  inside the plan (workbench evaluations) but not on that tab.
- A3 photos and video are out of scope; the work instruction has a placeholder per step.
