"""Multi-level BOM explosion, sub-assembly work-order generation, stock netting, and PO pegging."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

from shopfloor.models import COMPLETED_STATUS, Dataset, Settings, find_bom_cycles


@dataclass
class SupplyLot:
    lot_id: str
    item_id: str
    kind: str                   # "Stock" | "PO"
    qty: float
    avail_date: date
    promised_date: date | None = None
    supplier_id: str = ""
    pegged_order_id: str = ""
    unit_price: float = 0.0
    po_number: str = ""
    po_line: int = 0
    past_due: bool = False
    expedited: bool = False
    expedite_cost: float = 0.0
    days_saved: int = 0
    remaining: float = field(init=False)

    def __post_init__(self) -> None:
        self.remaining = float(self.qty)


@dataclass
class MRPResult:
    order_readiness: pd.DataFrame
    requirements: pd.DataFrame
    sub_work_orders: pd.DataFrame       # Child Make sub-assemblies requiring shop-floor build
    step_material_gates: dict[tuple[str, int], date]  # (order_id, consume_at_seq) -> ready_date
    shortages: pd.DataFrame
    po_exceptions: pd.DataFrame
    long_lead_radar: pd.DataFrame
    supplier_summary: pd.DataFrame
    expedite_cost_used: float = 0.0
    expedited_po_count: int = 0


def _to_date(val, fallback: date | None = None) -> date | None:
    if val is None or pd.isna(val):
        return fallback
    return pd.Timestamp(val).date()


def rolled_material_cost(data: Dataset) -> dict[str, float]:
    """Roll up standard material cost per unit across multi-level BOMs; raises ValueError on BOM cycles."""
    cycles = find_bom_cycles(data.bom)
    if cycles:
        raise ValueError(f"Circular BOM loop detected: {' -> '.join(cycles[0])}")

    children: dict[str, list[tuple[str, float, float]]] = {}
    for r in data.bom.itertuples():
        children.setdefault(r.parent_item, []).append((r.component_item, float(r.qty_per), float(r.scrap_pct)))
    std = dict(zip(data.items["item_id"], data.items["std_cost"], strict=False))
    itype = dict(zip(data.items["item_id"], data.items["item_type"], strict=False))
    memo: dict[str, float] = {}
    visiting: list[str] = []

    def calc(item_id: str) -> float:
        if item_id in memo:
            return memo[item_id]
        if item_id in visiting:
            raise ValueError(f"Circular BOM loop detected: {' -> '.join([*visiting, item_id])}")
        visiting.append(item_id)
        if item_id in children and itype.get(item_id, "Buy") == "Make":
            val = sum(q * (1.0 + sc / 100.0) * calc(c) for c, q, sc in children[item_id])
        else:
            val = float(std.get(item_id, 0.0))
        visiting.pop()
        memo[item_id] = val
        return val

    for i in set(std) | set(children):
        calc(i)
    return memo


def build_supply_lots(
    data: Dataset,
    s: Settings,
    supplier_delay: dict[str, int] | None = None,
    expedite_pos: bool = False,
) -> dict[str, list[SupplyLot]]:
    supplier_delay = supplier_delay or {}
    lots: dict[str, list[SupplyLot]] = {}

    for it in data.items.itertuples():
        if float(it.on_hand) > 0:
            lots.setdefault(it.item_id, []).append(
                SupplyLot(
                    lot_id=f"STK-{it.item_id}",
                    item_id=it.item_id,
                    kind="Stock",
                    qty=float(it.on_hand),
                    avail_date=s.as_of_date,
                    unit_price=float(it.std_cost),
                )
            )

    for po in data.purchase_orders.itertuples():
        if float(po.qty_open) <= 0:
            continue
        prom = _to_date(po.promised_date, s.as_of_date) or s.as_of_date
        past_due = prom < s.as_of_date
        eff = s.as_of_date + timedelta(days=int(s.past_due_arrival_days)) if past_due else prom
        eff = eff + timedelta(days=int(supplier_delay.get(po.supplier_id, 0)))
        did_exp = False
        saved = 0
        exp_cost = 0.0
        if expedite_pos and bool(po.expeditable) and int(po.days_saved_if_expedited) > 0:
            new_eff = max(s.as_of_date + timedelta(days=1), eff - timedelta(days=int(po.days_saved_if_expedited)))
            if new_eff < eff:
                saved = (eff - new_eff).days
                eff = new_eff
                did_exp = True
                exp_cost = float(po.expedite_cost)
        eff = max(eff, s.as_of_date)
        lots.setdefault(po.item_id, []).append(
            SupplyLot(
                lot_id=f"{po.po_number}-{int(po.po_line)}",
                item_id=po.item_id,
                kind="PO",
                qty=float(po.qty_open),
                avail_date=eff,
                promised_date=prom,
                supplier_id=str(po.supplier_id),
                pegged_order_id=str(po.order_id or ""),
                unit_price=float(po.unit_price),
                po_number=str(po.po_number),
                po_line=int(po.po_line),
                past_due=past_due,
                expedited=did_exp,
                expedite_cost=exp_cost,
                days_saved=saved,
            )
        )

    for v in lots.values():
        v.sort(key=lambda x: (x.kind != "Stock", x.avail_date, x.lot_id))
    return lots


def run_mrp(
    data: Dataset,
    s: Settings,
    supplier_delay: dict[str, int] | None = None,
    expedite_pos: bool = False,
) -> MRPResult:
    items_idx = data.items.set_index("item_id")
    sup_names = data.supplier_names()
    mat_costs = rolled_material_cost(data)
    routed_families = set(data.routings["product_family"]) if not data.routings.empty else set()

    children: dict[str, list[tuple[str, float, float, int]]] = {}
    for r in data.bom.itertuples():
        c_seq = int(getattr(r, "consume_at_seq", 10) or 10)
        children.setdefault(r.parent_item, []).append((r.component_item, float(r.qty_per), float(r.scrap_pct), c_seq))

    lots = build_supply_lots(data, s, supplier_delay=supplier_delay, expedite_pos=expedite_pos)
    lot_first_need: dict[str, date] = {}
    used_expedite_lots: set[str] = set()

    ords = data.orders.copy()
    status_rank = {"In progress": 0, "Released": 1, "Open": 2, COMPLETED_STATUS: 9}
    ords["_srank"] = ords["status"].map(status_rank).fillna(3)
    ords["_rel"] = ords["planned_release_date"].fillna(ords["due_date"]).fillna(pd.Timestamp(s.as_of_date))
    ords["_due"] = ords["due_date"].fillna(pd.Timestamp(s.as_of_date + timedelta(days=60)))
    ords = ords.sort_values(["_srank", "priority", "_rel", "_due", "order_id"])

    req_rows: list[dict] = []
    sub_wo_rows: list[dict] = []
    step_gates: dict[tuple[str, int], date] = {}
    short_rows: list[dict] = []
    ord_rows: list[dict] = []

    def allocate_buy(item_id: str, order_id: str, qty_needed: float, need_dt: date) -> tuple[float, float, float, date, str]:
        rem = qty_needed
        cov_stk = 0.0
        cov_po = 0.0
        latest_dt = s.as_of_date
        gating_src = "In stock"
        item_lots = lots.get(item_id, [])

        for pegged_pass in (True, False):
            for lt in item_lots:
                if rem <= 1e-9:
                    break
                if lt.remaining <= 1e-9:
                    continue
                if pegged_pass and lt.pegged_order_id != order_id:
                    continue
                if not pegged_pass and lt.pegged_order_id not in ("", order_id):
                    continue
                take = min(rem, lt.remaining)
                lt.remaining -= take
                rem -= take
                if lt.kind == "Stock":
                    cov_stk += take
                else:
                    cov_po += take
                    if lt.lot_id not in lot_first_need or need_dt < lot_first_need[lt.lot_id]:
                        lot_first_need[lt.lot_id] = need_dt
                    if lt.expedited:
                        used_expedite_lots.add(lt.lot_id)
                if lt.avail_date >= latest_dt:
                    latest_dt = lt.avail_date
                    gating_src = "In stock" if lt.kind == "Stock" else f"PO {lt.po_number} ({lt.avail_date.isoformat()})"

        short_q = max(0.0, rem)
        if short_q > 1e-6:
            lt_days = int(items_idx.loc[item_id, "lead_time_days"]) if item_id in items_idx.index else 14
            if expedite_pos and item_id in items_idx.index:
                save_d = int(items_idx.loc[item_id, "expedite_save_days"])
                lt_days = max(2, lt_days - save_d)
            unplaced_dt = s.as_of_date + timedelta(days=lt_days)
            if unplaced_dt >= latest_dt:
                latest_dt = unplaced_dt
                gating_src = f"Unordered ({lt_days}d LT)"
        return cov_stk, cov_po, short_q, latest_dt, gating_src

    def explode(
        order_id: str,
        parent_item: str,
        item_id: str,
        gross_qty: float,
        need_dt: date,
        level: int,
        top_consume_seq: int,
    ) -> tuple[date, str, int]:
        if item_id not in items_idx.index:
            return s.as_of_date, "", 0
        it = items_idx.loc[item_id]
        itype = str(it["item_type"])
        desc = str(it["description"])
        lt_days = int(it["lead_time_days"])

        if itype == "Make":
            cov_stk = 0.0
            net_qty = gross_qty
            if level > 0:
                for lt in lots.get(item_id, []):
                    if lt.kind == "Stock" and lt.remaining > 1e-9 and net_qty > 1e-9:
                        take = min(net_qty, lt.remaining)
                        lt.remaining -= take
                        cov_stk += take
                        net_qty -= take

            child_need = need_dt - timedelta(days=max(1, lt_days)) if level > 0 else need_dt
            max_child_ready = s.as_of_date
            gating_lbl = "Sub-assembly stock" if net_qty <= 1e-9 else "Ready now"
            short_cnt = 0

            if net_qty > 1e-9 and item_id in children:
                for comp_id, qty_per, scrap_pct, c_seq in children[item_id]:
                    c_gross = round(net_qty * qty_per * (1.0 + scrap_pct / 100.0), 3)
                    eff_seq = c_seq if level == 0 else top_consume_seq
                    c_ready, c_gate, c_shorts = explode(order_id, item_id, comp_id, c_gross, child_need, level + 1, eff_seq)
                    short_cnt += c_shorts
                    if level == 0:
                        prev_g = step_gates.get((order_id, c_seq), s.as_of_date)
                        if c_ready > prev_g:
                            step_gates[(order_id, c_seq)] = c_ready
                    if c_ready > max_child_ready:
                        max_child_ready = c_ready
                        gating_lbl = c_gate

            has_rt = item_id in routed_families
            # If sub-assembly is routed on the shop floor, scheduler loads its exact capacity;
            # if unrouted, apply fixed lead_time_days offset explicitly!
            assy_ready = (
                max_child_ready
                if (level == 0 or net_qty <= 1e-9 or has_rt)
                else (max_child_ready + timedelta(days=lt_days))
            )
            if level > 0:
                if net_qty > 1e-9:
                    sub_wo_rows.append(
                        dict(
                            sub_wo_id=f"{order_id}:{item_id}",
                            order_id=order_id,
                            sub_item_id=item_id,
                            description=desc,
                            net_qty=round(net_qty, 3),
                            consume_at_seq=int(top_consume_seq),
                            has_routing=has_rt,
                            material_ready_date=pd.Timestamp(max_child_ready),
                            fixed_lt_days=lt_days,
                            scheduling_mode="Finite shop routing" if has_rt else f"Fixed {lt_days}d offset (unrouted)",
                        )
                    )
                req_rows.append(
                    dict(
                        order_id=order_id,
                        level=level,
                        parent_item=parent_item,
                        item_id=item_id,
                        description=desc,
                        item_type="Make",
                        gross_qty=round(gross_qty, 2),
                        covered_stock=round(cov_stk, 2),
                        covered_po=0.0,
                        short_qty=0.0,
                        need_date=pd.Timestamp(need_dt),
                        ready_date=pd.Timestamp(assy_ready),
                        status=(
                            "In stock"
                            if net_qty <= 1e-9
                            else ("Shop routed" if has_rt else f"Fixed {lt_days}d offset")
                        ),
                        gating_source=gating_lbl,
                    )
                )
            return assy_ready, gating_lbl, short_cnt

        # Buy leaf component
        cov_stk, cov_po, short_q, ready_dt, gating_src = allocate_buy(item_id, order_id, gross_qty, need_dt)
        is_late = ready_dt > need_dt
        is_short = short_q > 1e-6
        st_txt = "Shortage" if is_short else ("Late PO" if is_late else ("PO covered" if cov_po > 1e-6 else "In stock"))
        req_rows.append(
            dict(
                order_id=order_id,
                level=level,
                parent_item=parent_item,
                item_id=item_id,
                description=desc,
                item_type="Buy",
                gross_qty=round(gross_qty, 2),
                covered_stock=round(cov_stk, 2),
                covered_po=round(cov_po, 2),
                short_qty=round(short_q, 2),
                need_date=pd.Timestamp(need_dt),
                ready_date=pd.Timestamp(ready_dt),
                status=st_txt,
                gating_source=gating_src,
            )
        )
        short_cnt = 1 if (is_short or is_late) else 0
        if is_short or is_late:
            sup_id = str(it["primary_supplier_id"])
            short_rows.append(
                dict(
                    order_id=order_id,
                    item_id=item_id,
                    description=desc,
                    long_lead=bool(it["long_lead"]),
                    supplier_id=sup_id,
                    supplier_name=sup_names.get(sup_id, sup_id),
                    gross_qty=round(gross_qty, 2),
                    covered_stock=round(cov_stk, 2),
                    covered_po=round(cov_po, 2),
                    short_qty=round(short_q, 2),
                    need_date=pd.Timestamp(need_dt),
                    ready_date=pd.Timestamp(ready_dt),
                    days_late=max(0, (ready_dt - need_dt).days),
                    issue="Uncovered shortage — place PO" if is_short else "Open PO arrives after release date",
                    gating_source=gating_src,
                )
            )
        lbl = f"{item_id} ({gating_src})" if ready_dt > s.as_of_date else "In stock"
        return ready_dt, lbl, short_cnt

    for o in ords.itertuples():
        rel_dt = _to_date(o.planned_release_date, s.as_of_date) or s.as_of_date
        des_dt = _to_date(o.design_ready_date, s.as_of_date) or s.as_of_date
        due_dt = _to_date(o.due_date, s.as_of_date + timedelta(days=30)) or (s.as_of_date + timedelta(days=30))
        unit_mat = mat_costs.get(o.item_id, 0.0)

        if o.status in (COMPLETED_STATUS, "In progress"):
            ord_rows.append(
                dict(
                    order_id=o.order_id,
                    customer=o.customer,
                    project_name=o.project_name,
                    item_id=o.item_id,
                    product_family=o.product_family,
                    qty=float(o.qty),
                    status=o.status,
                    design_approved=True,
                    design_ready_date=pd.Timestamp(des_dt),
                    planned_release_date=pd.Timestamp(rel_dt),
                    material_ready_date=pd.Timestamp(s.as_of_date),
                    release_gate_date=pd.Timestamp(s.as_of_date),
                    due_date=pd.Timestamp(due_dt),
                    ctb_status="Completed" if o.status == COMPLETED_STATUS else "In progress",
                    gating_factor="Completed" if o.status == COMPLETED_STATUS else "On shop floor",
                    shortage_lines=0,
                    material_cost=round(unit_mat * float(o.qty), 2),
                )
            )
            continue

        mat_ready, gate_lbl, scnt = explode(o.order_id, "", o.item_id, float(o.qty), max(rel_dt, s.as_of_date), 0, 10)
        eff_des = max(s.as_of_date, des_dt) if not bool(o.design_approved) else s.as_of_date
        gate_dt = max(s.as_of_date, mat_ready, eff_des)

        if not bool(o.design_approved):
            ctb_st = "Design hold"
            gating = (
                f"Design sign-off ({eff_des.isoformat()}) + {gate_lbl}"
                if mat_ready > eff_des
                else f"Design/proof sign-off ({eff_des.isoformat()})"
            )
        elif mat_ready <= s.as_of_date:
            ctb_st = "Ready now"
            gating = "All materials & design ready"
        elif gate_dt <= max(rel_dt, s.as_of_date):
            ctb_st = "Ready by release"
            gating = gate_lbl
        else:
            ctb_st = "Material delay"
            gating = gate_lbl

        ord_rows.append(
            dict(
                order_id=o.order_id,
                customer=o.customer,
                project_name=o.project_name,
                item_id=o.item_id,
                product_family=o.product_family,
                qty=float(o.qty),
                status=o.status,
                design_approved=bool(o.design_approved),
                design_ready_date=pd.Timestamp(des_dt),
                planned_release_date=pd.Timestamp(rel_dt),
                material_ready_date=pd.Timestamp(mat_ready),
                release_gate_date=pd.Timestamp(gate_dt),
                due_date=pd.Timestamp(due_dt),
                ctb_status=ctb_st,
                gating_factor=gating,
                shortage_lines=int(scnt),
                material_cost=round(unit_mat * float(o.qty), 2),
            )
        )

    po_rows: list[dict] = []
    exp_cost_total = 0.0
    exp_cnt = 0
    for item_lots in lots.values():
        for lt in item_lots:
            if lt.kind != "PO":
                continue
            used_qty = lt.qty - lt.remaining
            line_val = lt.qty * lt.unit_price
            need_dt = lot_first_need.get(lt.lot_id)
            if lt.lot_id in used_expedite_lots:
                exp_cost_total += lt.expedite_cost
                exp_cnt += 1
            if used_qty <= 1e-6:
                action = "Excess / push out or cancel"
            elif lt.past_due:
                action = "Past due — expedite immediately"
            elif lt.expedited and lt.lot_id in used_expedite_lots:
                action = f"Expedited (-{lt.days_saved}d)"
            elif need_dt is not None and lt.avail_date > need_dt:
                action = f"Expedite to {need_dt.isoformat()}"
            elif need_dt is not None and (need_dt - lt.avail_date).days >= 10 and not lt.pegged_order_id:
                action = f"Push out (+{(need_dt - lt.avail_date).days}d)"
            else:
                action = "On track"

            po_rows.append(
                dict(
                    po_number=lt.po_number,
                    po_line=lt.po_line,
                    supplier_id=lt.supplier_id,
                    supplier_name=sup_names.get(lt.supplier_id, lt.supplier_id),
                    item_id=lt.item_id,
                    pegged_order_id=lt.pegged_order_id,
                    qty_open=round(lt.qty, 2),
                    qty_allocated=round(used_qty, 2),
                    qty_unneeded=round(lt.remaining, 2),
                    line_value=round(line_val, 2),
                    promised_date=pd.Timestamp(lt.promised_date) if lt.promised_date else pd.NaT,
                    expected_date=pd.Timestamp(lt.avail_date),
                    first_need_date=pd.Timestamp(need_dt) if need_dt else pd.NaT,
                    action=action,
                    expedite_cost=round(lt.expedite_cost, 2),
                )
            )

    req_df = pd.DataFrame(req_rows)
    ll_items = data.items[data.items["long_lead"]].copy()
    ll_rows: list[dict] = []
    for it in ll_items.itertuples():
        sub = req_df[req_df["item_id"] == it.item_id] if not req_df.empty else pd.DataFrame()
        tot_req = float(sub["gross_qty"].sum()) if len(sub) else 0.0
        tot_short = float(sub["short_qty"].sum()) if len(sub) else 0.0
        open_po = float(data.purchase_orders.loc[data.purchase_orders["item_id"] == it.item_id, "qty_open"].sum())
        earliest_need = sub["need_date"].min() if len(sub) else pd.NaT
        order_by = (
            earliest_need - pd.Timedelta(days=int(it.lead_time_days))
            if pd.notna(earliest_need)
            else pd.NaT
        )
        ll_rows.append(
            dict(
                item_id=it.item_id,
                description=it.description,
                supplier_id=it.primary_supplier_id,
                supplier_name=sup_names.get(it.primary_supplier_id, it.primary_supplier_id),
                lead_time_days=int(it.lead_time_days),
                on_hand=float(it.on_hand),
                open_po_qty=round(open_po, 2),
                total_demand=round(tot_req, 2),
                uncovered_qty=round(tot_short, 2),
                earliest_need=earliest_need,
                order_by_date=order_by,
                expedite_fee=float(it.expedite_fee),
                expedite_save_days=int(it.expedite_save_days),
                risk_status=(
                    "Order immediately"
                    if tot_short > 0 and pd.notna(order_by) and order_by.date() <= s.as_of_date
                    else ("Expedite open PO" if len(sub) and (sub["ready_date"] > sub["need_date"]).any() else "Covered")
                ),
            )
        )

    po_df = pd.DataFrame(po_rows)
    sup_rows: list[dict] = []
    short_df = pd.DataFrame(short_rows)
    for sup in data.suppliers.itertuples():
        sp = po_df[po_df["supplier_id"] == sup.supplier_id] if len(po_df) else pd.DataFrame()
        sh = short_df[short_df["supplier_id"] == sup.supplier_id] if len(short_df) else pd.DataFrame()
        open_spend = float(sp["line_value"].sum()) if len(sp) else 0.0
        late_lines = int(sp["action"].str.contains("Past due|Expedite", regex=True).sum()) if len(sp) else 0
        gated_orders = int(sh["order_id"].nunique()) if len(sh) else 0
        score = round(0.6 * float(sup.otd_pct) + 0.4 * max(0.0, 100.0 - float(sup.quality_ppm) / 30.0), 1)
        grade = "A" if score >= 92 else ("B" if score >= 84 else "C")
        sup_rows.append(
            dict(
                supplier_id=sup.supplier_id,
                name=sup.name,
                category=sup.category,
                country=sup.country,
                lead_time_days=int(sup.lead_time_days),
                otd_pct=float(sup.otd_pct),
                quality_ppm=float(sup.quality_ppm),
                open_po_value=round(open_spend, 2),
                late_or_expedite_lines=late_lines,
                orders_gated=gated_orders,
                score=score,
                grade=grade,
            )
        )

    order_readiness = pd.DataFrame(ord_rows)
    if not order_readiness.empty:
        order_readiness = data.orders[["order_id"]].merge(order_readiness, on="order_id", how="left")

    sub_wo_df = pd.DataFrame(
        sub_wo_rows,
        columns=[
            "sub_wo_id", "order_id", "sub_item_id", "description", "net_qty",
            "consume_at_seq", "has_routing", "material_ready_date", "fixed_lt_days", "scheduling_mode",
        ],
    )

    return MRPResult(
        order_readiness=order_readiness,
        requirements=req_df if not req_df.empty else pd.DataFrame(
            columns=["order_id", "level", "parent_item", "item_id", "description", "item_type", "gross_qty",
                     "covered_stock", "covered_po", "short_qty", "need_date", "ready_date", "status", "gating_source"]
        ),
        sub_work_orders=sub_wo_df,
        step_material_gates=step_gates,
        shortages=short_df if not short_df.empty else pd.DataFrame(
            columns=["order_id", "item_id", "description", "long_lead", "supplier_id", "supplier_name",
                     "gross_qty", "covered_stock", "covered_po", "short_qty", "need_date", "ready_date",
                     "days_late", "issue", "gating_source"]
        ),
        po_exceptions=po_df if not po_df.empty else pd.DataFrame(),
        long_lead_radar=pd.DataFrame(ll_rows),
        supplier_summary=pd.DataFrame(sup_rows),
        expedite_cost_used=round(exp_cost_total, 2),
        expedited_po_count=exp_cnt,
    )
