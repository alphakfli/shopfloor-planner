"""Sample data for Kaizen & Standard Work, for both sample companies (all names and figures fictional).

Added to a finished sample dataset by ``add_kaizen``; it uses its own random generator, so the rest of each sample is
unchanged. Planted for the demo scenarios:

* sheet plant, scenario 1 (setup kaizen, Step B): RDC-1's approved setup standard is 42 min (study TS-B01); a study of
  the new SMED method (TS-B02, not yet submitted) gives 26 min;
* sheet plant, scenario 2 (line rebalance): the bundling line LN-BND is balanced on 3 stations for 450 unit loads a shift
  (takt 60 s); at 540 (takt 50 s) station 2 is over takt, and moving two elements (E5 label to station 1, E6
  corner boards to station 3) balances it without a fourth person;
* sheet plant, scenario 3 (labour efficiency gap, 16 weeks of labour log): SFG-1's afternoon shift runs at 82% labour efficiency; its operators
  are not yet independent on SFG-1 (skill below 3), the same gap the crew coverage check already shows;
* sign shop: time studies for 6 routing steps (3 approved, 3 waiting) and the kitting line on WC-07.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pandas as pd

from shopfloor.models import Dataset, normalize
from shopfloor.sample_kaizen_events import sheet_events, sign_events
from shopfloor.standard_docs import DOC_TYPES, new_revision

# symmetric offsets: cycles keep the element's mean exactly, with a realistic spread (about 4%)
_OFFSETS = {12: np.array([-0.06, 0.04, -0.02, 0.05, -0.03, 0.01, 0.03, -0.05, 0.02, -0.01, 0.06, -0.04]),
            10: np.array([-0.05, 0.04, -0.02, 0.05, -0.03, 0.01, 0.03, -0.04, 0.02, -0.01])}
ALLOWANCE = 12.0


def _workdays_back(d0: date, n: int) -> list[date]:
    out, d = [], d0 - timedelta(days=1)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


class _Builder:
    def __init__(self, data: Dataset, seed: int):
        self.data = data
        self.rng = np.random.RandomState(seed)
        self.elements, self.studies, self.obs, self.standards = [], [], [], []

    def study(self, study_id: str, fam: str, seq: int, wc: str, kind: str, elements: list[tuple], std_cycle_sec: float,
              when: date, operator: str, observer: str, units: float = 1.0, status: str = "Approved", notes: str = "",
              prefix: str = "EL", abnormal: dict[int, str] | None = None, reuse: bool = False) -> None:
        """``elements``: (element_id, description, type, value_add, share of the cycle, predecessors, smed, key_point, tools).

        Cycles are generated so each element's standard time (rating 100%, allowance 12%) is its share of
        ``std_cycle_sec`` exactly. ``abnormal`` maps an element index to a reason: one extra cycle of that element is
        timed abnormally long and flagged.
        """
        total = sum(e[4] for e in elements)
        for k, e in enumerate(elements):
            eid, desc, typ, va, share, preds, smed, key_point, tools = e
            if not reuse:
                self.elements.append(dict(element_id=eid, product_family=fam, seq=seq, wc_id=wc, kind=kind, element_no=k + 1,
                                          description=desc, type=typ, value_add=va, predecessors=preds, smed=smed,
                                          key_point=key_point, tools=tools, std_wip=1.0 if kind == "run" else 0.0))
            if share <= 0:   # external element: done while the machine runs, not part of the timed setup
                continue
            std = std_cycle_sec * share / total
            mean = std / (1 + ALLOWANCE / 100.0)
            n = 12 if kind == "run" else 10
            for c, off in enumerate(_OFFSETS[n]):
                self.obs.append(dict(study_id=study_id, element_id=eid, cycle_no=c + 1, seconds=round(mean * (1 + off), 4),
                                     abnormal=False, abnormal_reason=""))
            if abnormal and k in abnormal:
                self.obs.append(dict(study_id=study_id, element_id=eid, cycle_no=n + 1, seconds=round(mean * 2.4, 2),
                                     abnormal=True, abnormal_reason=abnormal[k]))
        self.studies.append(dict(study_id=study_id, product_family=fam, seq=seq, wc_id=wc, kind=kind, item_id="",
                                 operator_id=operator, observer=observer, date=when, method="snapback", units_observed=units,
                                 rating_pct=100.0, allowance_pct=ALLOWANCE, status=status, notes=notes))
        if status == "Approved":
            self.standards.append(dict(standard_id=f"STD-{len(self.standards) + 1:02d}", product_family=fam, seq=seq, wc_id=wc,
                                       kind=kind, study_id=study_id, version=1,
                                       normal_time_sec=round(std_cycle_sec / (1 + ALLOWANCE / 100) / units, 4),
                                       allowance_pct=ALLOWANCE, standard_time_sec=round(std_cycle_sec / units, 4),
                                       crew_size=self._crew(fam, seq, wc), status="Approved", effective_date=when + timedelta(days=7),
                                       proposed_by=observer, approved_by="Plant manager", draft_id=0, note=notes))

    def _crew(self, fam: str, seq: int, wc: str) -> int:
        rt = self.data.routings
        r = rt[(rt["product_family"] == fam) & (rt["seq"] == seq)]
        if len(r) and int(r["crew_size"].iloc[0]) > 0:
            return int(r["crew_size"].iloc[0])
        return int(self.data.work_centers.set_index("wc_id").loc[wc, "min_operators_shift"])

    def run_sec(self, fam: str, seq: int) -> float:
        rt = self.data.routings
        return float(rt[(rt["product_family"] == fam) & (rt["seq"] == seq)]["run_hours_per_unit"].iloc[0]) * 3600.0


def _labour_log(data: Dataset, rng: np.random.RandomState, weeks: int, step_of: dict[str, tuple[str, int]],
                planted: dict[tuple[str, str], float] | None = None) -> pd.DataFrame:
    """Weeks of clocked hours per operator: crews of qualified operators on each work centre and shift."""
    d0 = data.settings.as_of_date
    ops = data.operators[data.operators["active"]]
    sk = data.skills.set_index(["operator_id", "wc_id"])["skill_level"].to_dict()
    lh = data.routings.drop_duplicates(["product_family", "seq"]).set_index(["product_family", "seq"])["labour_hours_per_unit"]
    shifts = ["Day", "Afternoon", "Night"]
    rows = []
    for day in _workdays_back(d0, 5 * weeks):
        for wc in data.work_centers.itertuples():
            if wc.wc_id not in step_of:
                continue
            fam, seq = step_of[wc.wc_id]
            per_unit = float(lh.get((fam, seq), 0.0))
            if per_unit <= 0:
                continue
            for sh in shifts[: int(wc.shifts_per_day)]:
                pool = ops[(ops["shift"] == sh)]
                ids = list(pool["operator_id"])
                trained = [o for o in ids if sk.get((o, wc.wc_id), 0) >= 3]
                learning = [o for o in ids if 1 <= sk.get((o, wc.wc_id), 0) < 3]
                crew = max(1, int(wc.min_operators_shift))
                picked = list(rng.choice(trained, size=min(crew, len(trained)), replace=False)) if trained else []
                if len(picked) < crew and learning:
                    picked += list(rng.choice(learning, size=min(crew - len(picked), len(learning)), replace=False))
                for o in picked:
                    lvl = sk.get((str(o), wc.wc_id), 0)
                    eff = float(rng.normal(0.97, 0.035)) if lvl >= 3 else float(rng.normal(0.80, 0.04))
                    std_h = round(float(rng.uniform(6.6, 7.4)), 2)
                    rows.append(dict(date=day, shift=sh, operator_id=str(o), wc_id=wc.wc_id, product_family=fam, seq=seq,
                                     good_units=round(std_h * eff / per_unit, 1), hours_on_standard=std_h, hours_paid=8.0))
    df = pd.DataFrame(rows)
    for (wc, sh), target in (planted or {}).items():   # hit the planted efficiency exactly
        m = (df["wc_id"] == wc) & (df["shift"] == sh)
        fam, seq = step_of[wc]
        earned = float((df.loc[m, "good_units"] * float(lh[(fam, seq)])).sum())
        df.loc[m, "good_units"] = (df.loc[m, "good_units"] * target * float(df.loc[m, "hours_on_standard"].sum()) / earned).round(2)
    return normalize("labour_log", df)


def _sheet_plant(data: Dataset) -> dict:
    b = _Builder(data, seed=2026)
    d0 = data.settings.as_of_date
    # RDC-1 setup, current method (all internal): approved standard 42 min
    rdc = [
        ("EL-RDC-01", "Fetch the next die from the rack", "walk", "waste", 210, "", "internal", "", "Die cart"),
        ("EL-RDC-02", "Fetch plates and inks", "walk", "waste", 180, "", "internal", "", "Plate trolley"),
        ("EL-RDC-03", "Unbolt and remove the old die", "manual", "NVA-required", 270, "", "internal", "Lock out the cylinder", "Impact driver"),
        ("EL-RDC-04", "Mount and bolt the new die", "manual", "NVA-required", 420, "", "internal", "Torque to spec", "Torque wrench"),
        ("EL-RDC-05", "Wash up the ink stations", "manual", "NVA-required", 390, "", "internal", "Gloves and goggles", "Wash-up kit"),
        ("EL-RDC-06", "Mount the print plates", "manual", "NVA-required", 360, "", "internal", "Check plate register marks", "Plate mounting tape"),
        ("EL-RDC-07", "Adjust feed, register and trim", "manual", "NVA-required", 330, "", "internal", "", "Setting sheet"),
        ("EL-RDC-08", "First-piece check and sign-off", "manual", "VA", 240, "", "internal", "Compare with the approved sample", "Ruler, colour guide"),
        ("EL-RDC-09", "Wait for quality to sign off", "wait", "waste", 120, "", "internal", "", ""),
    ]
    b.study("TS-B01", "", 0, "RDC-1", "setup", rdc, 42 * 60, d0 - timedelta(days=70), "OP-03", "Process engineer",
            notes="Current setup method: everything done with the machine stopped", abnormal={3: "Die bolt seized"})
    # RDC-1 setup after the SMED trial: staging done while the machine runs, quick clamps, pre-mounted plates: 26 min
    smed = [
        ("EL-RDC-11", "Remove the old die (quick-release clamps)", "manual", "NVA-required", 150, "", "internal", "Lock out the cylinder", "Quick-release clamps"),
        ("EL-RDC-12", "Mount the new die on locating pins", "manual", "NVA-required", 270, "", "internal", "Pins fully seated", "Locating pins"),
        ("EL-RDC-13", "Swap in the pre-washed ink set", "manual", "NVA-required", 300, "", "internal", "Gloves and goggles", "Second ink set"),
        ("EL-RDC-14", "Fit pre-mounted plate sleeves", "manual", "NVA-required", 240, "", "internal", "Check plate register marks", "Plate sleeves"),
        ("EL-RDC-15", "Set feed and register from the job's preset", "manual", "NVA-required", 330, "", "internal", "", "Preset card"),
        ("EL-RDC-16", "First-piece check, operator and quality together", "manual", "VA", 270, "", "internal", "Compare with the approved sample", "Ruler, colour guide"),
        ("EL-RDC-17", "Stage the next die, plates and inks (while running)", "walk", "NVA-required", 0, "", "external", "", "Setup cart"),
    ]
    b.study("TS-B02", "", 0, "RDC-1", "setup", smed, 26 * 60, d0 - timedelta(days=4), "OP-03", "Process engineer",
            status="Open", notes="SMED method: staging moved outside the setup, quick clamps, pre-mounted plates")
    # FFG-2 setup (4 colours): approved standard 45 min
    ffg = [
        ("EL-FF2-01", "Wash up 4 ink stations", "manual", "NVA-required", 900, "", "internal", "Gloves and goggles", "Wash-up kit"),
        ("EL-FF2-02", "Change print plates, 4 stations", "manual", "NVA-required", 720, "", "internal", "Check register marks", "Plate mounting tape"),
        ("EL-FF2-03", "Size change: feed, slotter, folder", "manual", "NVA-required", 420, "", "internal", "", "Setting sheet"),
        ("EL-FF2-04", "Register and first piece", "manual", "VA", 480, "", "internal", "Compare with the approved sample", "Colour guide"),
        ("EL-FF2-05", "Paperwork and wait for sheets", "wait", "waste", 180, "", "internal", "", ""),
    ]
    b.study("TS-B03", "", 0, "FFG-2", "setup", ffg, 45 * 60, d0 - timedelta(days=60), "OP-02", "Process engineer",
            notes="4-colour change with a size change", abnormal={0: "Ink pump fault"})
    # bundling line: a cycle is one unit load (10 bundles of 25 boxes, 250 boxes); 3 operator positions
    bnd = [
        ("E1", "Count and square the stacks from the machine", "manual", "NVA-required", 25, "", "", "10 bundles of 25", "Counter"),
        ("E2", "Insert tie sheets and check the count", "manual", "NVA-required", 13, "E1", "", "", "Tie sheets"),
        ("E3", "Strap the bundles", "machine", "NVA-required", 17, "E1", "", "Keep hands clear of the strapper", "Strapper"),
        ("E4", "Place the bundles on the pallet pattern", "manual", "NVA-required", 22, "E2, E3", "", "Lift with the legs", "Pallet pattern card"),
        ("E5", "Label the bundles", "manual", "NVA-required", 6, "E1", "", "Label faces out", "Label printer"),
        ("E6", "Fit corner boards", "manual", "NVA-required", 18, "E4", "", "", "Corner boards"),
        ("E7", "Strap and stretch-wrap the pallet", "machine", "NVA-required", 18, "E6", "", "", "Stretch wrapper"),
        ("E8", "Print the pallet ticket and scan it", "manual", "NVA-required", 10, "E5, E7", "", "Scan before moving", "Scanner"),
    ]
    fam = "RSC 1-2 colour"
    b.study("TS-B04", fam, 20, "BND-1", "run", bnd, float(sum(e[4] for e in bnd)), d0 - timedelta(days=20), "OP-12",
            "Process engineer", units=250.0, status="Open", notes="Bundling line study (a cycle is one unit load: 10 bundles of 25 boxes)",
            abnormal={6: "Wrapper film broke"})
    station = {"E1": 1, "E3": 1, "E2": 2, "E5": 2, "E4": 2, "E6": 2, "E7": 3, "E8": 3}
    lb = [dict(line_id="LN-BND", product_family=fam, seq=20, wc_id="BND-1", available_min_shift=450.0, demand_per_shift=450.0,
               element_id=e, station=s, overridden=False, version=1, approved_by="Shipping lead") for e, s in station.items()]
    ll = _labour_log(data, b.rng, 16, {"FFG-1": ("RSC 1-2 colour", 10), "FFG-2": ("RSC 3-4 colour", 10),
                                     "RDC-1": ("Die-cut tray", 10), "FDC-1": ("Display", 10), "SFG-1": ("Die-cut mailer", 20),
                                     "PRT-1": ("Partition set", 20)},
                     planted={("SFG-1", "Afternoon"): 0.82})
    rts = data.routings.copy()
    rts.loc[(rts["product_family"] == fam) & (rts["seq"] == 20), "crew_size"] = 3
    return dict(routings=rts, lines=lb, labour=ll, b=b)


def _sign_shop(data: Dataset) -> dict:
    b = _Builder(data, seed=11)
    d0 = data.settings.as_of_date

    def els(code: str, parts: list[tuple]) -> list[tuple]:
        return [(f"EL-{code}-{k + 1:02d}", *p) for k, p in enumerate(parts)]

    kit = els("KIT", [
        ("Pick frames and graphics for the store list", "walk", "NVA-required", 360, "", "", "", "Store pick list"),
        ("Visual QC of the graphics", "manual", "VA", 300, "EL-KIT-01", "", "No scratches or colour shift", "Light table"),
        ("Assemble the snap frames", "manual", "VA", 420, "EL-KIT-01", "", "Corners square", "Snap-frame jig"),
        ("Insert graphics into the frames", "manual", "VA", 330, "EL-KIT-02, EL-KIT-03", "", "", ""),
        ("Kit the hardware bag", "manual", "NVA-required", 180, "EL-KIT-01", "", "Count against the BOM", "Hardware bins"),
        ("Label and box the store kit", "manual", "NVA-required", 390, "EL-KIT-04, EL-KIT-05", "", "Store number on two faces", "Label printer"),
    ])
    studies = [
        ("TS-S01", "Channel Letters", 60, "WC-06", els("LED", [
            ("Lay out LED modules on the letter back", "manual", "VA", 3, "", "", "Spacing per layout", "Layout template"),
            ("Glue and press modules", "manual", "VA", 4, "", "", "", "Adhesive gun"),
            ("Solder and crimp module chains", "manual", "VA", 5, "", "", "Strain relief on every joint", "Crimper"),
            ("Mount and wire the power supply", "manual", "VA", 3, "", "", "UL label visible", "Driver"),
            ("Light test and record", "manual", "NVA-required", 1, "", "", "All modules lit", "Test bench"),
        ]), "OP-14", "Approved", 1.0, "", {2: "Wrong module batch at the bench"}),
        ("TS-S02", "Retail Rollout", 70, "WC-07", kit, "OP-20", "Approved", 1.0, "", {2: "Frame jig out of square"}),
        ("TS-S03", "Retail Rollout", 80, "WC-08", els("PCK", [
            ("Fetch cartons and dunnage", "walk", "waste", 2, "", "", "", "Carton rack"),
            ("Pack frames and graphics", "manual", "VA", 5, "", "", "Graphics face to face with slip sheet", ""),
            ("Print and apply store labels", "manual", "NVA-required", 2, "", "", "Store number matches the manifest", "Label printer"),
            ("Weigh, scan and stage", "manual", "NVA-required", 2, "", "", "", "Scale, scanner"),
        ]), "OP-26", "Approved", 1.0, "", None),
        ("TS-S04", "Wayfinding", 70, "WC-07", els("BLD", [
            ("Prepare blade and hardware", "manual", "NVA-required", 2, "", "", "", "Hardware kit"),
            ("Assemble the blade to the bracket", "manual", "VA", 5, "", "", "Torque to spec", "Torque driver"),
            ("Fit tactile and braille insert", "manual", "VA", 3, "", "", "Braille dots undamaged", ""),
            ("Hardware check and clean", "manual", "NVA-required", 2, "", "", "All fasteners present", "Checklist"),
        ]), "OP-21", "Open", 0.90, "New bracket fixture trial", None),
        ("TS-S05", "Channel Letters", 80, "WC-08", els("TPL", [
            ("Print and cut the install template", "machine", "NVA-required", 3, "", "", "", "Plotter"),
            ("Wrap letters in foam", "manual", "NVA-required", 5, "", "", "Faces protected", "Foam wrap"),
            ("Pack and palletize", "manual", "NVA-required", 4, "", "", "", "Pallet"),
        ]), "OP-27", "Open", 1.08, "Re-study after larger letters", {1: "Ran out of foam wrap"}),
        ("TS-S06", "Wayfinding", 50, "WC-05", els("UVW", [
            ("Load the substrate and register", "manual", "NVA-required", 2, "", "", "Register pins engaged", ""),
            ("UV print graphics and braille layer", "machine", "VA", 9, "", "", "Braille dome height", "UV flatbed"),
            ("Unload and inspect", "manual", "NVA-required", 2, "", "", "No banding", "Loupe"),
        ]), "OP-17", "Open", 0.94, "New print mode", None),
    ]
    for k, (sid, fam, seq, wc, el, op, status, factor, note, ab) in enumerate(studies):
        b.study(sid, fam, seq, wc, "run", el, b.run_sec(fam, seq) * factor, d0 - timedelta(days=60 - 9 * k), op, "Industrial engineer",
                status=status, notes=note, abnormal=ab)
    st = {"EL-KIT-01": 1, "EL-KIT-03": 1, "EL-KIT-05": 1, "EL-KIT-02": 2, "EL-KIT-04": 2, "EL-KIT-06": 2}
    lb = [dict(line_id="LN-KIT", product_family="Retail Rollout", seq=70, wc_id="WC-07", available_min_shift=450.0, demand_per_shift=24.0,
               element_id=e, station=s, overridden=False, version=1, approved_by="Assembly lead") for e, s in st.items()]
    step_of = {}
    for r in data.routings.itertuples():
        if r.product_family in ("Channel Letters", "Retail Rollout", "Wayfinding", "Pylon Sign", "Digital Totem"):
            step_of.setdefault(r.wc_id, (r.product_family, int(r.seq)))
    for r in data.routings.itertuples():
        step_of.setdefault(r.wc_id, (r.product_family, int(r.seq)))
    ll = _labour_log(data, b.rng, 16, step_of)
    return dict(routings=data.routings, lines=lb, labour=ll, b=b)


def add_kaizen(data: Dataset, plant: str) -> Dataset:
    """``plant``: "sheet" (Cedarline Box Co.) or "sign" (Northstar)."""
    out = _sheet_plant(data) if plant == "sheet" else _sign_shop(data)
    b = out["b"]
    ev = (sheet_events if plant == "sheet" else sign_events)(data, out["labour"])
    cm = data.countermeasures.copy()
    for cid, eid in ev["link_cm"].items():
        cm.loc[cm["cm_id"] == cid, "event_id"] = eid
    extra = [c for c in ev["cms"] if c["cm_id"] not in set(cm["cm_id"])]
    cm = normalize("countermeasures", pd.concat([cm, pd.DataFrame(extra)], ignore_index=True))
    docs = normalize("doc_revisions", None)
    for st in b.standards:   # first issue of the three documents for every approved standard
        docs = new_revision(docs, st["product_family"], st["seq"], st["wc_id"], st["kind"], DOC_TYPES, "Quality manager",
                            "First issue", st["effective_date"], st["standard_id"], st["study_id"])
    if plant == "sign":
        docs = new_revision(docs, "Retail Rollout", 70, "WC-07", "run", ["Work instruction"], "Quality manager",
                            "Store number checked on two faces of the kit box", data.settings.as_of_date - timedelta(days=12),
                            "STD-02", "TS-S02")
    return replace(
        data, routings=normalize("routings", out["routings"]),
        work_elements=normalize("work_elements", pd.DataFrame(b.elements)),
        time_studies=normalize("time_studies", pd.DataFrame(b.studies)),
        observations=normalize("observations", pd.DataFrame(b.obs)),
        standards=normalize("standards", pd.DataFrame(b.standards)),
        line_balance=normalize("line_balance", pd.DataFrame(out["lines"])),
        labour_log=ev["labour"], countermeasures=cm,
        kaizen_events=normalize("kaizen_events", pd.DataFrame(ev["events"])),
        a3=normalize("a3", pd.DataFrame(ev["a3"])), doc_revisions=docs,
    )
