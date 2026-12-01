"""Standard work documents per routing step, with revision history.

Three documents are generated from the data (never typed twice): the **standard work sheet** (element sequence,
standard time per element, takt, key quality and safety points, standard WIP), the **work instruction** (numbered steps
with a photo or sketch placeholder, tools and materials, inspection checkpoint, revision and approval) and the
**combination sheet** (manual, machine and walk time per element on a timeline against takt).

Every approved change adds a row to ``doc_revisions`` with its date and approver; the element times of a revision come
from the time study it names, so the document that was current on any date can be rebuilt for an auditor.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from shopfloor.models import Dataset, normalize

DOC_TYPES = ["Standard work sheet", "Work instruction", "Combination sheet"]
_PREFIX = {"Standard work sheet": "SWS", "Work instruction": "WI", "Combination sheet": "CS"}


def doc_id(doc_type: str, product_family: str, seq: int, wc_id: str) -> str:
    fam = "".join(w[0] for w in product_family.split()).upper() if product_family else "SU"
    return f"{_PREFIX[doc_type]}-{wc_id}-{fam}{int(seq) or ''}"


def doc_steps(data: Dataset) -> pd.DataFrame:
    """Routing steps (and work-centre setups) that have elements and a time study: the ones documents can be made for."""
    ts = data.time_studies
    keys = ts.drop_duplicates(["product_family", "seq", "wc_id", "kind"])[["product_family", "seq", "wc_id", "kind"]]
    el = data.work_elements
    have = set(zip(el["product_family"], el["seq"], el["wc_id"], el["kind"], strict=False))
    return keys[[tuple(k) in have for k in keys.itertuples(index=False)]].reset_index(drop=True)


def revisions(data: Dataset, product_family: str, seq: int, wc_id: str, kind: str) -> pd.DataFrame:
    dr = data.doc_revisions
    m = (dr["product_family"] == product_family) & (dr["seq"] == int(seq)) & (dr["wc_id"] == wc_id) & (dr["kind"] == kind)
    return dr[m].sort_values(["doc_type", "revision"]).reset_index(drop=True)


def revision_on(data: Dataset, doc_type: str, product_family: str, seq: int, wc_id: str, kind: str,
                on: date | None = None) -> pd.Series | None:
    """The revision of a document that was current on a date (default: the latest)."""
    r = revisions(data, product_family, seq, wc_id, kind)
    r = r[r["doc_type"] == doc_type]
    if on is not None:
        r = r[r["revision_date"] <= pd.Timestamp(on)]
    return None if r.empty else r.sort_values("revision").iloc[-1]


def _study_for(data: Dataset, product_family: str, seq: int, wc_id: str, kind: str, rev: pd.Series | None) -> str:
    if rev is not None and rev["study_id"]:
        return str(rev["study_id"])
    ts = data.time_studies
    m = (ts["product_family"] == product_family) & (ts["seq"] == int(seq)) & (ts["wc_id"] == wc_id) & (ts["kind"] == kind)
    cand = ts[m].sort_values("date")
    appr = cand[cand["status"] == "Approved"]
    return str((appr if len(appr) else cand).iloc[-1]["study_id"]) if len(cand) else ""


def content(data: Dataset, product_family: str, seq: int, wc_id: str, kind: str, doc_type: str = DOC_TYPES[0],
            on: date | None = None) -> dict:
    """What a document shows: header facts and the element table (with a timeline for the combination sheet)."""
    from shopfloor.standard_work import line_for_step, line_setup, step_label, study_result
    rev = revision_on(data, doc_type, product_family, seq, wc_id, kind, on)
    sid = _study_for(data, product_family, seq, wc_id, kind, rev)
    el = data.work_elements[(data.work_elements["product_family"] == product_family) & (data.work_elements["seq"] == int(seq))
                            & (data.work_elements["wc_id"] == wc_id) & (data.work_elements["kind"] == kind)].sort_values("element_no")
    secs = {}
    if sid:
        r = study_result(data, sid)
        secs = dict(zip(r["elements"]["element_id"], r["elements"]["standard_sec"], strict=False))
    t = el[el["element_id"].isin(secs) | (el["smed"] == "external")].copy()
    t["standard_sec"] = t["element_id"].map(secs).fillna(0.0).round(1)
    t["start_sec"] = t["standard_sec"].cumsum().shift(fill_value=0.0).round(1)
    t["end_sec"] = (t["start_sec"] + t["standard_sec"]).round(1)
    t.insert(0, "step_no", range(1, len(t) + 1))
    takt = None
    line = line_for_step(data, product_family, seq)
    if line:
        info = line_setup(data, line)
        takt = info["available_min"] * 60.0 / info["demand"] if info["demand"] else None
    rt = data.routings[(data.routings["product_family"] == product_family) & (data.routings["seq"] == int(seq))]
    operation = str(rt["operation"].iloc[0]) if len(rt) else ("Setup / changeover" if kind == "setup" else "")
    return dict(title=step_label(product_family, seq, wc_id, kind), operation=operation, wc_id=wc_id, kind=kind,
                doc_type=doc_type, doc_id=doc_id(doc_type, product_family, seq, wc_id), study_id=sid, takt_sec=takt,
                line_id=line, revision=int(rev["revision"]) if rev is not None else 0,
                revision_date=rev["revision_date"] if rev is not None else pd.NaT,
                approved_by=str(rev["approved_by"]) if rev is not None else "",
                change_note=str(rev["change_note"]) if rev is not None else "",
                elements=t[["step_no", "element_id", "description", "type", "value_add", "smed", "standard_sec", "start_sec",
                            "end_sec", "key_point", "tools", "std_wip"]].reset_index(drop=True),
                total_sec=round(float(t["standard_sec"].sum()), 1), company=data.settings.company)


def new_revision(doc_revisions: pd.DataFrame, product_family: str, seq: int, wc_id: str, kind: str, doc_types: list[str],
                 approved_by: str, change_note: str, when: date, standard_id: str = "", study_id: str = "") -> pd.DataFrame:
    """Add the next revision of each document type (date and approver recorded; earlier revisions are kept)."""
    if not approved_by.strip():
        raise ValueError("A revision needs an approver.")
    dr = doc_revisions
    rows = []
    for dt in doc_types:
        m = ((dr["product_family"] == product_family) & (dr["seq"] == int(seq)) & (dr["wc_id"] == wc_id)
             & (dr["kind"] == kind) & (dr["doc_type"] == dt))
        rows.append(dict(doc_id=doc_id(dt, product_family, seq, wc_id), doc_type=dt, product_family=product_family, seq=int(seq),
                         wc_id=wc_id, kind=kind, revision=int(dr.loc[m, "revision"].max()) + 1 if m.any() else 1,
                         revision_date=pd.Timestamp(when), approved_by=approved_by.strip(), change_note=change_note,
                         standard_id=standard_id, study_id=study_id))
    new = pd.DataFrame(rows)
    return normalize("doc_revisions", new if dr.empty else pd.concat([dr, new], ignore_index=True))
