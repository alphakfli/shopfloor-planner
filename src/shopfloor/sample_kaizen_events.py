"""Kaizen events, A3 sheets and their countermeasures for the two sample companies (all fictional).

Sheet plant: KZ-01 setup reduction on RDC-1 (scenario 1: 42 to 26 minutes, the new standard waits for approval),
KZ-02 feed jams on FFG-2 (in sustain after the humid September), KZ-03 glue failures on SFG-1 (running; linked to the
board's existing countermeasure CM-01). Sign shop: KZ-01 rebalance of the WC-07 kitting line (planned), KZ-02 waste walk
on the shipping dock (in sustain), KZ-03 5S in the CNC and laser cell (closed after its 90-day check).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pandas as pd

from shopfloor.kaizen import kpi_weekly
from shopfloor.models import Dataset


def _mean(k: pd.DataFrame, lo: date | None = None, hi: date | None = None) -> float:
    if lo is not None:
        k = k[k["week"] > pd.Timestamp(lo)]
    if hi is not None:
        k = k[k["week"] < pd.Timestamp(hi)]
    return round(float(k["value"].mean()), 1) if len(k) else 0.0


def sheet_events(data: Dataset, labour: pd.DataFrame) -> dict:
    d = replace(data, labour_log=labour)
    rate = data.work_centers.set_index("wc_id")["hourly_rate"]
    rdc_setups_year = round(float((data.job_log["wc_id"] == "RDC-1").sum()) / 12 * 50)
    feed = kpi_weekly(d, "downtime_min", "FFG-2", "Feed jam")
    feed_before = _mean(feed[(feed["week"] >= pd.Timestamp(2026, 9, 7)) & (feed["week"] <= pd.Timestamp(2026, 9, 21))])
    after = feed[feed["week"] > pd.Timestamp(2026, 10, 2)]
    glue = kpi_weekly(d, "defects", "SFG-1", "Glue failure")
    glue_before = round(float(glue[glue["week"] < pd.Timestamp(2026, 11, 16)].tail(8)["value"].mean()), 2)
    glue_cost = float(data.quality_events.loc[data.quality_events["defect_type"] == "Glue failure", "scrap_cost"].mean())
    events = [
        dict(event_id="KZ-01", title="Cut RDC-1 setup time (SMED)", event_type="Setup reduction (SMED)", area="RDC-1",
             sponsor="Plant manager", leader="Process engineer", team="OP-03, OP-15, maintenance technician, quality lead",
             start_date=date(2026, 11, 9), end_date=date(2026, 11, 20), status="Running", kpi="setup_min",
             kpi_unit="min per setup (standard)", baseline=42.0, target=25.0, target_date=date(2027, 1, 8), achieved=26.0,
             study_before="TS-B01", study_after="TS-B02", annual_volume=rdc_setups_year,
             savings_rate=round(float(rate["RDC-1"]) / 60, 4), savings_basis="hours"),
        dict(event_id="KZ-02", title="Stop feed jams on FFG-2", event_type="Quality problem solving", area="FFG-2",
             sponsor="Operations manager", leader="Converting supervisor", team="OP-02, OP-09, maintenance technician",
             start_date=date(2026, 9, 28), end_date=date(2026, 10, 2), status="Sustain", kpi="downtime_min", kpi_filter="Feed jam",
             kpi_unit="min per week", baseline=round(feed_before, 0), target=150.0, target_date=date(2026, 10, 30),
             achieved=round(_mean(after), 0), sustain_30=round(_mean(after.iloc[:4]), 0), sustain_60=round(_mean(after.iloc[-4:]), 0),
             annual_volume=12.0, savings_rate=round(float(rate["FFG-2"]) / 60, 4), savings_basis="hours"),
        dict(event_id="KZ-03", title="Glue failures on crash-lock trays (SFG-1)", event_type="Quality problem solving", area="SFG-1",
             sponsor="Quality manager", leader="Quality lead", team="OP-05, OP-16, glue supplier technician",
             start_date=date(2026, 11, 16), end_date=date(2026, 11, 27), status="Running", kpi="defects", kpi_filter="Glue failure",
             kpi_unit="defects per week", baseline=glue_before, target=0.2, target_date=date(2026, 12, 31),
             annual_volume=50.0, savings_rate=round(glue_cost, 2), savings_basis="material"),
    ]
    a3 = [
        dict(event_id="KZ-01",
             background="RDC-1 is the only rotary die cutter, so every minute of setup is a minute of die-cut capacity. Die-cut "
                        "trays and mailers are a quarter of the order book.",
             current_state="The approved setup standard is 42 min (study TS-B01): die, plates and inks are fetched with the "
                           "machine stopped, and first piece waits for quality. The job log shows 68 min a setup on average "
                           "because RDC-1 runs in due-date order and changes die, plates and inks almost every time "
                           "(sequencing losses, see the Changeovers tab).",
             target_statement="Cut the RDC-1 setup standard from 42 to 25 minutes by 8 January 2027 (week 6).",
             why_1="Why is the RDC-1 setup long? The machine is stopped for every step of the changeover.",
             why_2="Why for every step? Fetching the die, plates and inks starts only when the last job ends.",
             why_3="Why so late? Nobody is assigned to stage the next job while the current one runs.",
             why_4="Why is nobody assigned? The setup was never split into internal and external steps.",
             why_5="Why was it never split? There was no setup standard, only a total time in the routing.",
             fish_man="Nobody stages the next job; first piece waits for quality",
             fish_machine="Die bolts seize; plates mounted on the press",
             fish_method="All steps internal; no preset settings per job", fish_material="Inks washed up on the machine",
             fish_measurement="Setup time known only as a routing average", fish_environment="Die rack far from the machine",
             verified_causes="All steps internal; Die rack far from the machine",
             plan="Week 1 film and time the setup; week 2 SMED workshop; weeks 3-4 setup cart, quick clamps, second ink set and "
                  "plate sleeves; week 5 time the new method and submit the standard; week 6 train both shifts.",
             results="New method timed at 26 min (study TS-B02), 38% below the 42 min standard and one minute off the target.",
             follow_up="Submit TS-B02 for approval, issue the new standard work sheet and work instruction, retrain RDC-1 operators."),
        dict(event_id="KZ-02",
             background="Feed jams on FFG-2 cost about 23 hours of downtime in three weeks of September and made 4-colour orders late.",
             current_state="Feed jams were the top downtime reason on FFG-2 from 7 to 25 September; warped sheets at the feeder.",
             target_statement="Keep feed-jam downtime on FFG-2 under 150 minutes a week from October.",
             why_1="Why does FFG-2 jam? Sheets arrive warped at the feeder.",
             why_2="Why are they warped? They sit in the dock while it is humid.",
             why_3="Why do they sit in the dock? Sheets are delivered two days before they run.",
             why_4="Why two days early? The mill's delivery window was set for the old schedule.",
             fish_machine="Feeder vacuum set for flat board", fish_method="Sheets delivered two days early",
             fish_material="Warped C-flute sheets", fish_measurement="No moisture check at receiving",
             fish_environment="Humid dock in September", verified_causes="Warped C-flute sheets; Humid dock in September",
             plan="Deliver sheets the day before they run, cover the dock bays, check moisture at receiving.",
             results="Feed-jam downtime fell from the September level to about 100 minutes a week.",
             follow_up="90-day check due at the end of December."),
        dict(event_id="KZ-03",
             background="Glue failures on crash-lock trays reach customers and cost scrap and goodwill.",
             current_state="Glue failures are a recurring defect on SFG-1 over the last 8 weeks; lot GL-2611 has low tack.",
             target_statement="Fewer than one glue failure a month on SFG-1 by 31 December 2026.",
             why_1="Why do the trays open? The glue does not hold the crash-lock flap.",
             why_2="Why does it not hold? Lot GL-2611 has low tack.",
             why_3="Why was a low-tack lot used? Incoming lots are not tested.",
             fish_machine="Glue pot temperature drifts", fish_method="No tack test on new lots",
             fish_material="Glue lot GL-2611 low tack", verified_causes="Glue lot GL-2611 low tack",
             plan="Quarantine the lot, test tack on each new lot, add a glue pot temperature check to start-up."),
    ]
    cms = [
        dict(cm_id="CM-03", date=date(2026, 11, 20), tier="Cost", wc_id="RDC-1", issue="Cut RDC-1 setup time (SMED)",
             root_cause="All setup steps done with the machine stopped",
             countermeasure="Setup cart: stage the die, plates and inks while the machine runs", owner="Converting supervisor",
             due_date=date(2026, 12, 4), status="Done", event_id="KZ-01", expected_effect="-7 min per setup"),
        dict(cm_id="CM-04", date=date(2026, 11, 20), tier="Cost", wc_id="RDC-1", issue="Cut RDC-1 setup time (SMED)",
             root_cause="Die bolts seize", countermeasure="Quick-release clamps and locating pins on the die cylinder",
             owner="Maintenance lead", due_date=date(2026, 12, 11), status="In progress", event_id="KZ-01",
             expected_effect="-5 min per setup"),
        dict(cm_id="CM-05", date=date(2026, 11, 20), tier="Cost", wc_id="RDC-1", issue="Cut RDC-1 setup time (SMED)",
             root_cause="First piece waits for quality", countermeasure="Operator and quality sign off the first piece together",
             owner="Quality lead", due_date=date(2026, 12, 4), status="Open", event_id="KZ-01", expected_effect="-2 min per setup"),
        dict(cm_id="CM-06", date=date(2026, 10, 2), tier="Delivery", wc_id="FFG-2", issue="Stop feed jams on FFG-2",
             root_cause="Sheets warp in the humid dock", countermeasure="Deliver sheets the day before they run; cover the dock bays",
             owner="Buyer", due_date=date(2026, 10, 16), status="Done", event_id="KZ-02",
             expected_effect="Feed jams under 150 min a week"),
    ]
    return dict(events=events, a3=a3, cms=cms, link_cm={"CM-01": "KZ-03"}, labour=labour)


def sign_events(data: Dataset, labour: pd.DataFrame) -> dict:
    walk_end = date(2026, 10, 9)   # before the waste walk the dock lost time looking for cartons and labels
    ll = labour.copy()
    m = (ll["wc_id"] == "WC-08") & (ll["date"] <= pd.Timestamp(walk_end))
    ll.loc[m, "good_units"] = (ll.loc[m, "good_units"] * 0.89).round(1)
    m = (ll["wc_id"] == "WC-02") & (ll["date"] <= pd.Timestamp(2026, 8, 21))   # searching for tools before the 5S event
    ll.loc[m, "good_units"] = (ll.loc[m, "good_units"] * 0.96).round(1)
    d = replace(data, labour_log=ll)
    eff = {wc: kpi_weekly(d, "labour_eff", wc) for wc in ("WC-02", "WC-07", "WC-08")}
    rate = data.work_centers.set_index("wc_id")["hourly_rate"]
    events = [
        dict(event_id="KZ-01", title="Rebalance the WC-07 kitting line", event_type="Line rebalance", area="WC-07",
             sponsor="Operations manager", leader="Assembly lead", team="OP-20, OP-21, industrial engineer",
             start_date=date(2026, 12, 7), end_date=date(2026, 12, 11), status="Planned", kpi="labour_eff",
             kpi_unit="% labour efficiency", baseline=_mean(eff["WC-07"]), target=99.0, target_date=date(2027, 1, 15),
             line_id="LN-KIT", annual_volume=2000.0, savings_rate=round(float(rate["WC-07"]) / 100, 4), savings_basis="hours"),
        dict(event_id="KZ-02", title="Waste walk on the shipping dock (WC-08)", event_type="Waste walk", area="WC-08",
             sponsor="Plant manager", leader="Shipping lead", team="OP-26, OP-27, OP-28",
             start_date=date(2026, 10, 5), end_date=walk_end, status="Sustain", kpi="labour_eff", kpi_unit="% labour efficiency",
             baseline=_mean(eff["WC-08"], hi=date(2026, 10, 5)), target=95.0, target_date=date(2026, 11, 6),
             achieved=_mean(eff["WC-08"], lo=walk_end), sustain_30=_mean(eff["WC-08"], lo=walk_end, hi=date(2026, 11, 9)),
             annual_volume=2000.0, savings_rate=round(float(rate["WC-08"]) / 100, 4), savings_basis="hours"),
        dict(event_id="KZ-03", title="5S in the CNC and laser cell (WC-02)", event_type="5S", area="WC-02",
             sponsor="Operations manager", leader="Fabrication lead", team="OP-04, OP-05, OP-06",
             start_date=date(2026, 8, 17), end_date=date(2026, 8, 21), status="Closed", kpi="labour_eff",
             kpi_unit="% labour efficiency", baseline=_mean(eff["WC-02"], hi=date(2026, 8, 17)), target=96.0,
             target_date=date(2026, 9, 18), achieved=_mean(eff["WC-02"], lo=date(2026, 8, 21)),
             sustain_30=_mean(eff["WC-02"], lo=date(2026, 9, 14), hi=date(2026, 9, 28)),
             sustain_60=_mean(eff["WC-02"], lo=date(2026, 10, 12), hi=date(2026, 10, 26)),
             sustain_90=_mean(eff["WC-02"], lo=date(2026, 11, 9), hi=date(2026, 11, 23)), annual_volume=3500.0, savings_rate=round(float(rate["WC-02"]) / 100, 4),
             savings_basis="hours"),
    ]
    a3 = [
        dict(event_id="KZ-01", background="Retail rollout kits are the highest-volume job on final assembly; a 400-store rollout "
             "is quoted for January.", current_state="Two stations; station 2 carries most of the work.",
             target_statement="Run the January rollout on two stations at 99% labour efficiency.",
             why_1="Why is station 2 the bottleneck? Graphics QC and boxing both sit there.",
             fish_method="Element split never revisited since the rollout began", plan="Time the line, rebalance, trial for a week."),
        dict(event_id="KZ-02", background="The shipping dock earned less than standard: packers searched for cartons, labels and dunnage.",
             current_state="Labour efficiency on WC-08 below 90% in August and September.",
             target_statement="WC-08 labour efficiency above 95% by 6 November 2026.",
             why_1="Why is WC-08 below standard? Packers walk to fetch cartons and labels.",
             why_2="Why do they walk? Cartons and labels are stored at the far wall.",
             why_3="Why there? The dock layout predates the retail rollout volume.",
             fish_method="No kanban for cartons", fish_environment="Cartons stored at the far wall",
             fish_material="Labels printed in the office", verified_causes="Cartons stored at the far wall",
             plan="Point-of-use carton rack, label printer at the bench, carton kanban.",
             results="Efficiency rose to standard after the walk.", follow_up="60-day check due."),
        dict(event_id="KZ-03", background="Searching for tools and offcuts in the CNC and laser cell.",
             target_statement="96% labour efficiency on WC-02.",
             plan="Sort, set in order, shine, standardise, sustain; shadow boards; offcut rack.", results="Held at the 90-day check.",
             follow_up="Closed."),
    ]
    cms = [
        dict(cm_id="CM-05", date=date(2026, 10, 9), tier="Cost", wc_id="WC-08", issue="Waste walk on the shipping dock (WC-08)",
             root_cause="Cartons stored at the far wall", countermeasure="Point-of-use carton rack and label printer at the bench",
             owner="Shipping lead", due_date=date(2026, 10, 23), status="Done", event_id="KZ-02", expected_effect="+8 points efficiency"),
        dict(cm_id="CM-06", date=date(2026, 10, 9), tier="Cost", wc_id="WC-08", issue="Waste walk on the shipping dock (WC-08)",
             root_cause="No replenishment signal", countermeasure="Two-bin kanban for cartons and dunnage", owner="Buyer",
             due_date=date(2026, 11, 6), status="Done", event_id="KZ-02", expected_effect="No stock-outs at the bench"),
        dict(cm_id="CM-07", date=date(2026, 8, 21), tier="Safety", wc_id="WC-02", issue="5S in the CNC and laser cell (WC-02)",
             root_cause="Tools not returned", countermeasure="Shadow boards at each machine", owner="Fabrication lead",
             due_date=date(2026, 9, 4), status="Done", event_id="KZ-03", expected_effect="No searching for tools"),
    ]
    return dict(events=events, a3=a3, cms=cms, link_cm={}, labour=ll)
