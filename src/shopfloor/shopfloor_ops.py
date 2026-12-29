"""Daily shop-floor execution: SQDCC Tier 1/2 board, intra-shift attainment, downtime Pareto,
quality FPY & CAPA, competency matrix & cross-training advisor, and ERP variance hygiene."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from shopfloor.models import Dataset, Settings
from shopfloor.scheduler import compute_staffing_and_rebalance

SKILL_LABELS = {
    0: "0 - Untrained",
    1: "1 - In training",
    2: "2 - Assisted",
    3: "3 - Independent",
    4: "4 - Lead / Trainer",
}


@dataclass
class ShopOpsResult:
    today: pd.Timestamp
    sqdcc_board: pd.DataFrame
    today_wc: pd.DataFrame
    hourly_cum: pd.DataFrame
    daily_history: pd.DataFrame
    downtime_pareto: pd.DataFrame
    quality_summary: pd.DataFrame
    open_capas: pd.DataFrame
    skills_matrix: pd.DataFrame
    shift_coverage: pd.DataFrame
    training_plan: pd.DataFrame
    erp_open: pd.DataFrame
    countermeasures: pd.DataFrame
    kpis: dict = field(default_factory=dict)


def _rag(val: float | None, target: float, higher_better: bool = True, amber_band: float = 4.0) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "Amber"
    diff = (val - target) if higher_better else (target - val)
    return "Green" if diff >= 0 else ("Amber" if diff >= -amber_band else "Red")


def run_shop_ops(data: Dataset, s: Settings) -> ShopOpsResult:
    wc_names = data.wc_names()
    today = pd.Timestamp(s.as_of_date)
    slog = data.shift_log.copy()
    if not slog.empty and not (slog["date"] == today).any():
        today = slog["date"].max()

    # 1. Today's intra-shift plan by work centre
    tlog = slog[slog["date"] == today].copy() if not slog.empty else pd.DataFrame()
    if not tlog.empty:
        twc = (
            tlog.groupby("wc_id", as_index=False)
            .agg(
                shift=("shift", "first"),
                orders_active=("order_id", lambda x: ", ".join(sorted({str(v) for v in x if v}))),
                planned_hours=("planned_hours", "sum"),
                earned_hours=("earned_hours", "sum"),
                actual_hours=("actual_hours", "sum"),
                overtime_hours=("overtime_hours", "sum"),
                people_needed=("people_needed", "sum"),
                people_assigned=("people_assigned", "sum"),
                downtime_min=("downtime_min", "sum"),
                downtime_reason=("downtime_reason", lambda x: "; ".join([str(v) for v in x if v])),
            )
        )
        twc.insert(1, "work_center", twc["wc_id"].map(wc_names))
        twc["attainment_pct"] = np.where(
            twc["planned_hours"] > 0, (twc["earned_hours"] / twc["planned_hours"] * 100.0).round(1), 100.0
        )
        twc["productivity_pct"] = np.where(
            twc["actual_hours"] > 0, (twc["earned_hours"] / twc["actual_hours"] * 100.0).round(1), 100.0
        )
        twc["staff_gap"] = (twc["people_needed"] - twc["people_assigned"]).clip(lower=0)
        twc["status"] = [_rag(v, s.target_attainment_pct) for v in twc["attainment_pct"]]
        wc_ord = {w: i for i, w in enumerate(data.work_centers["wc_id"])}
        twc = twc.assign(_o=twc["wc_id"].map(wc_ord).fillna(99)).sort_values("_o").drop(columns="_o").reset_index(drop=True)
    else:
        twc = pd.DataFrame()

    # 2. Today's cumulative hourly attainment
    hr = data.hourly_output
    hr_t = hr[hr["date"] == today].copy() if not hr.empty else pd.DataFrame()
    if not hr_t.empty:
        hr_t = hr_t.sort_values(["wc_id", "hour"])
        hr_t["work_center"] = hr_t["wc_id"].map(wc_names)
        hr_t["cum_planned"] = hr_t.groupby("wc_id")["planned_hours"].cumsum().round(2)
        hr_t["cum_earned"] = hr_t.groupby("wc_id")["earned_hours"].cumsum().round(2)
    else:
        hr_t = pd.DataFrame(columns=["date", "hour", "wc_id", "work_center", "planned_hours", "earned_hours", "cum_planned", "cum_earned"])

    # 3. 10-day plant trend
    if not slog.empty:
        hist = (
            slog.groupby("date", as_index=False)
            .agg(
                planned_hours=("planned_hours", "sum"),
                earned_hours=("earned_hours", "sum"),
                actual_hours=("actual_hours", "sum"),
                overtime_hours=("overtime_hours", "sum"),
                downtime_min=("downtime_min", "sum"),
            )
            .sort_values("date")
        )
        hist["attainment_pct"] = (hist["earned_hours"] / hist["planned_hours"].replace(0, np.nan) * 100.0).round(1)
        hist["productivity_pct"] = (hist["earned_hours"] / hist["actual_hours"].replace(0, np.nan) * 100.0).round(1)
        hist["overtime_pct"] = (hist["overtime_hours"] / hist["actual_hours"].replace(0, np.nan) * 100.0).round(1)
    else:
        hist = pd.DataFrame()

    # 4. Downtime Pareto (all 10 days)
    if not slog.empty and (slog["downtime_min"] > 0).any():
        dt_sub = slog[slog["downtime_min"] > 0].copy()
        dt_sub["reason_clean"] = np.where(dt_sub["downtime_reason"] != "", dt_sub["downtime_reason"], "Unspecified stop")
        pareto = (
            dt_sub.groupby(["wc_id", "reason_clean"], as_index=False)
            .agg(minutes=("downtime_min", "sum"), events=("downtime_min", "count"))
            .sort_values("minutes", ascending=False)
            .reset_index(drop=True)
        )
        pareto.insert(1, "work_center", pareto["wc_id"].map(wc_names))
        tot_m = float(pareto["minutes"].sum())
        pareto["share_pct"] = (pareto["minutes"] / max(tot_m, 1.0) * 100.0).round(1)
        pareto["cum_pct"] = pareto["share_pct"].cumsum().round(1)
    else:
        pareto = pd.DataFrame(columns=["wc_id", "work_center", "reason_clean", "minutes", "events", "share_pct", "cum_pct"])

    # 5. Quality FPY & CAPAs
    qe = data.quality_events.copy()
    if not qe.empty:
        qe["work_center"] = qe["wc_id"].map(wc_names)
        q_sum = (
            qe.groupby(["wc_id", "work_center"], as_index=False)
            .agg(
                inspected=("inspected", "sum"),
                passed=("passed", "sum"),
                rework_hours=("rework_hours", "sum"),
                scrap_cost=("scrap_cost", "sum"),
            )
        )
        q_sum["fpy_pct"] = (q_sum["passed"] / q_sum["inspected"].replace(0, np.nan) * 100.0).round(1)
        open_capas = qe[qe["capa_status"] != "Closed"].sort_values("date", ascending=False).reset_index(drop=True)
        fpy_10d = float(qe["passed"].sum() / max(1, qe["inspected"].sum()) * 100.0)
        qt = qe[qe["date"] == today]
        fpy_today = float(qt["passed"].sum() / qt["inspected"].sum() * 100.0) if len(qt) and qt["inspected"].sum() > 0 else fpy_10d
    else:
        q_sum = pd.DataFrame()
        open_capas = qe.copy()   # keep the columns: the Downtime & scrap page picks them by name
        fpy_10d = 100.0
        fpy_today = 100.0

    # 6. Competency Matrix & Cross-Training Priority Recommendations
    ops = data.operators[data.operators["active"]].copy()
    sk = data.skills.copy()
    if not ops.empty and not sk.empty:
        piv = sk.pivot_table(index="operator_id", columns="wc_id", values="skill_level", aggfunc="max").fillna(0).astype(int)
        for w in data.work_centers["wc_id"]:
            if w not in piv.columns:
                piv[w] = 0
        piv = piv[list(data.work_centers["wc_id"])]
        smat = ops[["operator_id", "name", "shift", "home_wc_id"]].merge(piv, on="operator_id", how="left")
        smat["versatility_count"] = (smat[list(data.work_centers["wc_id"])] >= 3).sum(axis=1)
    else:
        smat = pd.DataFrame()

    cov_df, _ = compute_staffing_and_rebalance(data)

    # Recommend finishing training for operators at Level 1 or 2 on work centres with shortfall or heavy backlog
    train_rows: list[dict] = []
    if not sk.empty and not ops.empty and not cov_df.empty:
        op_map = ops.set_index("operator_id")
        cov_map = {(r.wc_id, r.shift): r for r in cov_df.itertuples()}
        cands = sk[sk["skill_level"].isin([1, 2])].copy()
        for c in cands.itertuples():
            if c.operator_id not in op_map.index:
                continue
            op_r = op_map.loc[c.operator_id]
            cv = cov_map.get((c.wc_id, op_r["shift"]))
            if cv is None:
                continue
            priority_score = (10 if cv.shortfall > 0 else 0) + float(cv.weeks_of_backlog) * 2.0 + int(c.skill_level)
            hrs_to_cert = 12 if int(c.skill_level) == 2 else 28
            train_rows.append(
                dict(
                    operator_id=c.operator_id,
                    operator_name=str(op_r["name"]),
                    shift=str(op_r["shift"]),
                    home_wc=str(op_r["home_wc_id"]),
                    target_wc=c.wc_id,
                    target_wc_name=wc_names.get(c.wc_id, c.wc_id),
                    current_level=SKILL_LABELS.get(int(c.skill_level), str(c.skill_level)),
                    target_level="3 - Independent",
                    est_training_hours=hrs_to_cert,
                    impact="Eliminates shift coverage shortfall" if cv.shortfall > 0 else "Builds bottleneck relief bench",
                    _score=priority_score,
                )
            )
    train_df = pd.DataFrame(train_rows)
    if not train_df.empty:
        train_df = train_df.sort_values("_score", ascending=False).drop(columns="_score").reset_index(drop=True)

    # 7. ERP Variances & Unposted Transactions
    erp = data.erp_variances[data.erp_variances["status"] != "Cleared"].copy()
    if not erp.empty:
        erp["work_center"] = erp["wc_id"].map(wc_names)
        erp["age_days"] = (today - erp["created_date"]).dt.days.fillna(0).astype(int)
        erp["overdue"] = erp["age_days"] > int(s.erp_max_age_days)
        erp = erp.sort_values(["overdue", "cost_var", "age_days"], ascending=[False, False, False]).reset_index(drop=True)

    unposted_val = float(erp.loc[erp["kind"].str.contains("Unposted", case=False, na=False), "cost_var"].sum()) if not erp.empty else 0.0
    tot_var_cost = float(erp["cost_var"].sum()) if not erp.empty else 0.0

    # 8. SQDCC Tier 1 / Tier 2 Board
    se = data.safety_events
    rec = se[se["severity"] == "Recordable"] if not se.empty else pd.DataFrame()
    days_safe = int((today - rec["date"].max()).days) if not rec.empty else 365
    open_haz = int((se["status"] == "Open").sum()) if not se.empty else 0
    att_today = float(twc["earned_hours"].sum() / max(1.0, twc["planned_hours"].sum()) * 100.0) if not twc.empty else 100.0
    prod_today = float(twc["earned_hours"].sum() / max(1.0, twc["actual_hours"].sum()) * 100.0) if not twc.empty else 100.0
    worst_wc = twc.sort_values("attainment_pct").iloc[0] if not twc.empty else None

    sqdcc = pd.DataFrame(
        [
            dict(
                pillar="S - Safety",
                metric="Days Incident-Free / Open Hazards",
                actual=f"{days_safe}d safe · {open_haz} open",
                target="0 recordables · 0 open hazards",
                status="Amber" if open_haz > 0 else "Green",
                highlight=(
                    f"{days_safe} days since last recordable; {open_haz} open tag-out item today"
                    if open_haz > 0
                    else f"{days_safe} days recordable-free"
                ),
            ),
            dict(
                pillar="Q - Quality",
                metric="First-Pass Yield (Today / 10d)",
                actual=f"{fpy_today:.1f}% ({fpy_10d:.1f}% 10d)",
                target=f">= {s.target_fpy_pct:.1f}%",
                status=_rag(fpy_today, s.target_fpy_pct, amber_band=2.5),
                highlight=f"{len(open_capas)} open CAPAs; latest: {open_capas.iloc[0]['defect_type']}" if not open_capas.empty else "Zero open CAPAs",
            ),
            dict(
                pillar="D - Delivery",
                metric="Intra-Shift Schedule Attainment",
                actual=f"{att_today:.1f}%",
                target=f">= {s.target_attainment_pct:.1f}%",
                status=_rag(att_today, s.target_attainment_pct),
                highlight=(
                    f"Lowest: {worst_wc.wc_id} {worst_wc.work_center} at {worst_wc.attainment_pct:.0f}% ({worst_wc.downtime_min:.0f}m downtime)"
                    if worst_wc is not None
                    else "All work centres on plan"
                ),
            ),
            dict(
                pillar="C - Cost",
                metric="Direct Labour Productivity",
                actual=f"{prod_today:.1f}%",
                target=f">= {s.target_productivity_pct:.1f}%",
                status=_rag(prod_today, s.target_productivity_pct),
                highlight=f"Open ERP labour/scrap variances: {s.currency}{tot_var_cost - unposted_val:,.0f}",
            ),
            dict(
                pillar="C - Cash",
                metric="Unposted Shipments / Aged ERP WIP",
                actual=f"{s.currency}{unposted_val:,.0f}",
                target=f"{s.currency}0 overdue (>{s.erp_max_age_days}d)",
                status="Red" if (not erp.empty and erp["overdue"].any() and unposted_val > 0) else ("Amber" if len(erp) else "Green"),
                highlight=f"{int(erp['overdue'].sum()) if not erp.empty else 0} ERP transactions overdue > {s.erp_max_age_days} days",
            ),
        ]
    )

    kpis = dict(
        days_since_recordable=days_safe,
        open_safety_items=open_haz,
        fpy_today_pct=round(fpy_today, 1),
        fpy_10d_pct=round(fpy_10d, 1),
        open_capas=len(open_capas),
        attainment_today_pct=round(att_today, 1),
        productivity_today_pct=round(prod_today, 1),
        downtime_today_min=round(float(twc["downtime_min"].sum()) if not twc.empty else 0.0, 0),
        staffing_shortfalls=int(cov_df["shortfall"].sum()) if not cov_df.empty else 0,
        erp_overdue_count=int(erp["overdue"].sum()) if not erp.empty else 0,
        erp_unposted_value=round(unposted_val, 2),
        erp_total_variance=round(tot_var_cost, 2),
    )

    return ShopOpsResult(
        today=today,
        sqdcc_board=sqdcc,
        today_wc=twc,
        hourly_cum=hr_t,
        daily_history=hist,
        downtime_pareto=pareto,
        quality_summary=q_sum,
        open_capas=open_capas,
        skills_matrix=smat,
        shift_coverage=cov_df,
        training_plan=train_df,
        erp_open=erp,
        countermeasures=data.countermeasures.copy(),
        kpis=kpis,
    )
