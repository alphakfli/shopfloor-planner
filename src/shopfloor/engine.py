"""Master APS planning scenario orchestrator."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from shopfloor.alerts import build_alerts
from shopfloor.bom_mrp import MRPResult, run_mrp
from shopfloor.dispatch import build_dispatch_list
from shopfloor.exchange import apply_material_status
from shopfloor.levelling import LevellingResult, analyze_levelling_and_tradeoffs
from shopfloor.models import Dataset, Settings
from shopfloor.scheduler import ScheduleConfig, ScheduleResult, run_schedule
from shopfloor.shopfloor_ops import ShopOpsResult, run_shop_ops
from shopfloor.workbench import Action, apply_actions


@dataclass
class Scenario:
    name: str = "Base case"
    dispatch_rule: str = "Priority then Due Date"
    level_load: bool = False
    batch_setups: bool = False
    rebalance_operators: bool = False
    overtime_cap_pct: float = 0.0
    overtime_trigger: str | None = None
    subcontract_overflow: bool = False
    expedite_pos: bool = False
    respect_frozen_zone: bool = True
    frozen_plan_ops: pd.DataFrame | None = None
    supplier_delay: dict[str, int] = field(default_factory=dict)
    past_due_arrival_days: int | None = None
    dispatch_horizon_days: int = 10
    plan_actions: list = field(default_factory=list)   # approved workbench decisions in force (Action or dict)


@dataclass
class PlanResult:
    settings: Settings
    scenario: Scenario
    mrp: MRPResult
    schedule: ScheduleResult
    dispatch_list: pd.DataFrame
    levelling: LevellingResult
    shop_ops: ShopOpsResult
    alerts: pd.DataFrame
    material_link: dict = field(default_factory=dict)   # what FlowLine's material_status changed
    plan_action_warnings: list = field(default_factory=list)   # approved decisions that no longer apply

    def summary(self) -> dict:
        sk = self.schedule.kpis
        ok = self.shop_ops.kpis
        ready_cnt = int(
            self.mrp.order_readiness["ctb_status"].isin(["Ready now", "Ready by release", "In progress"]).sum()
        ) if not self.mrp.order_readiness.empty else 0
        inc_cost = (
            float(sk.get("overtime_cost", 0.0))
            + float(sk.get("subcontract_cost", 0.0))
            + float(self.mrp.expedite_cost_used)
        )
        crit_alerts = int((self.alerts["severity"] == "Critical").sum()) if not self.alerts.empty else 0
        return dict(
            active_orders=int(sk.get("active_orders", 0)),
            orders_ready=ready_cnt,
            orders_on_time=int(sk.get("orders_on_time", 0)),
            orders_late=int(sk.get("orders_late", 0)),
            orders_beyond_horizon=int(sk.get("orders_beyond_horizon", 0)),
            unscheduled_hours=float(sk.get("unscheduled_hours", 0.0)),
            otd_pct=float(sk.get("otd_pct", 100.0)),
            total_late_days=int(sk.get("total_late_days", 0)),
            revenue_at_risk=float(sk.get("revenue_at_risk", 0.0)),
            penalty_exposure=float(sk.get("penalty_exposure", 0.0)),
            peak_util_pct=float(sk.get("peak_util_pct", 0.0)),
            peak_bottleneck=str(sk.get("peak_bottleneck", "")),
            total_setup_hours=float(sk.get("total_setup_hours", 0.0)),
            total_overtime_hours=float(sk.get("total_overtime_hours", 0.0)),
            incremental_cost=round(inc_cost, 2),
            balance_efficiency_pct=float(self.levelling.balance_efficiency_pct),
            attainment_today_pct=float(ok.get("attainment_today_pct", 100.0)),
            fpy_today_pct=float(ok.get("fpy_today_pct", 100.0)),
            alerts_critical=crit_alerts,
            alerts_total=len(self.alerts),
        )


def fmt_money(val: float | None, cur: str = "$") -> str:
    if val is None or pd.isna(val):
        return "–"
    sign = "-" if val < 0 else ""
    v = abs(float(val))
    if v >= 1_000_000:
        return f"{sign}{cur}{v / 1_000_000:.2f}M"
    return f"{sign}{cur}{v:,.0f}"


def run(data: Dataset, scenario: Scenario | None = None) -> PlanResult:
    scen = scenario or Scenario()
    s = Settings(**vars(data.settings))
    if scen.past_due_arrival_days is not None:
        s.past_due_arrival_days = int(scen.past_due_arrival_days)
    if scen.overtime_trigger is not None:
        s.overtime_trigger = scen.overtime_trigger

    # Approved workbench decisions (holds, authorised overtime, subcontracting, ranks, urgent orders) are part of the plan
    cfg_extra: dict = {}
    pa_warn: list = []
    if scen.plan_actions:
        data, cfg_extra, pa_warn = apply_actions(
            data, [a if isinstance(a, Action) else Action.from_dict(a) for a in scen.plan_actions]
        )

    base_mrp, link = apply_material_status(run_mrp(data, s, supplier_delay=scen.supplier_delay, expedite_pos=False), data, s)
    base_sched = run_schedule(
        data,
        base_mrp,
        s,
        ScheduleConfig(
            dispatch_rule="Priority then Due Date",
            respect_frozen_zone=scen.respect_frozen_zone,
            frozen_plan_ops=scen.frozen_plan_ops,
            **cfg_extra,
        ),
    )

    mrp = (
        apply_material_status(run_mrp(data, s, supplier_delay=scen.supplier_delay, expedite_pos=True), data, s)[0]
        if scen.expedite_pos
        else base_mrp
    )
    scfg = ScheduleConfig(
        dispatch_rule=scen.dispatch_rule,
        level_load=scen.level_load,
        batch_setups=scen.batch_setups,
        rebalance_operators=scen.rebalance_operators,
        overtime_cap_pct=scen.overtime_cap_pct,
        overtime_trigger=s.overtime_trigger,
        subcontract_overflow=scen.subcontract_overflow,
        respect_frozen_zone=scen.respect_frozen_zone,
        frozen_plan_ops=scen.frozen_plan_ops,
        **cfg_extra,
    )
    sched = run_schedule(data, mrp, s, scfg)
    dispatch_df = build_dispatch_list(data, mrp, sched, s, horizon_days=scen.dispatch_horizon_days)
    lev = analyze_levelling_and_tradeoffs(
        data,
        base_mrp,
        base_sched,
        sched,
        s,
        supplier_delay=scen.supplier_delay,
        respect_frozen_zone=scen.respect_frozen_zone,
        frozen_plan_ops=scen.frozen_plan_ops,
    )
    ops = run_shop_ops(data, s)
    alerts = build_alerts(data, mrp, sched, lev, ops, s)
    alerts = _material_link_alerts(alerts, link, s)

    return PlanResult(
        settings=s,
        scenario=scen,
        mrp=mrp,
        schedule=sched,
        dispatch_list=dispatch_df,
        levelling=lev,
        shop_ops=ops,
        alerts=alerts,
        material_link=link,
        plan_action_warnings=pa_warn,
    )


def _material_link_alerts(alerts: pd.DataFrame, link: dict, s: Settings) -> pd.DataFrame:
    """Warn when FlowLine's material_status is stale or lists job numbers this plan does not have."""
    rows = []
    fa = link.get("flowline_as_of")
    if fa is not None and (s.as_of_date - fa).days > 7:
        rows.append(dict(severity="Warning", area="FlowLine material", reference="material_status",
                         message=f"FlowLine material status is from {fa:%d %b %Y}, {(s.as_of_date - fa).days} days before this plan.",
                         suggested_action="Export a fresh material_status.csv from FlowLine and reload.", owner="Planner",
                         due_date=pd.Timestamp(s.as_of_date), financial_impact=0.0))
    if link.get("unknown"):
        u = link["unknown"]
        rows.append(dict(severity="Warning", area="FlowLine material", reference="IDs",
                         message=f"{len(u)} FlowLine projects are not orders here: {', '.join(u[:8])}.",
                         suggested_action="Use the same job number in both apps (order_id = project_id).", owner="Planner",
                         due_date=pd.Timestamp(s.as_of_date), financial_impact=0.0))
    if not rows:
        return alerts
    return pd.concat([alerts, pd.DataFrame(rows)], ignore_index=True) if len(alerts) else pd.DataFrame(rows)
