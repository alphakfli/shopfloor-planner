"""SQLite persistence for shop-floor state (actions, countermeasures, overrides) and published plan versions."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from shopfloor.models import COMPLETED_STATUS, empty_table, normalize
from shopfloor.scheduler import ScheduleResult

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "shopfloor_state.db"


def company_state_key(company: str | None) -> str:
    """Canonical SQLite key derived from Settings.company so daily ERP file renames retain history."""
    cleaned = " ".join(str(company or "").strip().lower().split())
    return cleaned or "default"


@dataclass
class PlanComparison:
    baseline_version: int
    baseline_label: str
    baseline_published_at: str
    stability_pct: float                 # % of active orders finishing within +/- 1 day of baseline plan
    mean_abs_shift_days: float           # Average |new_finish - baseline_finish| in days
    start_nervousness_days: float        # Average |new_start - baseline_start| in days
    newly_late_orders: int
    recovered_orders: int
    order_diffs: pd.DataFrame
    frozen_op_moves: pd.DataFrame = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.frozen_op_moves is None:
            self.frozen_op_moves = pd.DataFrame(
                columns=["order_id", "wc_id", "operation", "published_start", "new_start", "shift_days", "reason"]
            )


class PlanStore:
    """Lightweight SQLite store for multi-session persistence and plan-to-plan stability tracking."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS state_tables (
                    dataset_key TEXT NOT NULL,
                    table_name  TEXT NOT NULL,
                    updated_at  TEXT NOT NULL,
                    rows_json   TEXT NOT NULL,
                    PRIMARY KEY (dataset_key, table_name)
                );

                CREATE TABLE IF NOT EXISTS plan_drafts (
                    draft_id      INTEGER PRIMARY KEY AUTOINCREMENT,
                    dataset_key   TEXT NOT NULL,
                    name          TEXT NOT NULL,
                    actions_json  TEXT NOT NULL,
                    status        TEXT NOT NULL,
                    proposed_by   TEXT NOT NULL DEFAULT '',
                    proposed_at   TEXT NOT NULL DEFAULT '',
                    decided_by    TEXT NOT NULL DEFAULT '',
                    decided_at    TEXT NOT NULL DEFAULT '',
                    decision_note TEXT NOT NULL DEFAULT '',
                    version_id    INTEGER
                );

                CREATE TABLE IF NOT EXISTS plan_actions (
                    dataset_key  TEXT PRIMARY KEY,
                    updated_at   TEXT NOT NULL,
                    actions_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS plan_versions (
                    version_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                    dataset_key   TEXT NOT NULL,
                    label         TEXT NOT NULL,
                    published_at  TEXT NOT NULL,
                    scenario_name TEXT NOT NULL,
                    notes         TEXT NOT NULL,
                    summary_json  TEXT NOT NULL,
                    orders_json   TEXT NOT NULL,
                    ops_json      TEXT NOT NULL
                );
                """
            )

    # ---- Planning workbench: drafts (proposed by / approved by) and the approved actions in force ----
    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    def save_draft(self, dataset_key: str, name: str, actions: list[dict], draft_id: int | None = None) -> int:
        """Create or update a draft (status Draft). Proposed, approved or rejected drafts are not changed."""
        with self._conn() as conn:
            if draft_id is not None:
                row = conn.execute("SELECT status FROM plan_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
                if row and row[0] == "Draft":
                    conn.execute("UPDATE plan_drafts SET name = ?, actions_json = ? WHERE draft_id = ?",
                                 (name, json.dumps(actions), draft_id))
                    return int(draft_id)
            cur = conn.execute(
                "INSERT INTO plan_drafts (dataset_key, name, actions_json, status) VALUES (?, ?, ?, 'Draft')",
                (dataset_key, name, json.dumps(actions)),
            )
            return int(cur.lastrowid)

    def propose_draft(self, draft_id: int, proposed_by: str) -> None:
        if not proposed_by.strip():
            raise ValueError("Enter who proposes the draft.")
        with self._conn() as conn:
            conn.execute("UPDATE plan_drafts SET status = 'Proposed', proposed_by = ?, proposed_at = ? WHERE draft_id = ?",
                         (proposed_by.strip(), self._now(), draft_id))

    def decide_draft(self, draft_id: int, approve: bool, decided_by: str, note: str = "", version_id: int | None = None) -> None:
        """Approve or reject a proposed draft. The approver must be someone other than the proposer."""
        d = self.get_draft(draft_id)
        if d is None or d["status"] != "Proposed":
            raise ValueError("Only a proposed draft can be approved or rejected.")
        if not decided_by.strip():
            raise ValueError("Enter who approves or rejects the draft.")
        if approve and decided_by.strip().lower() == d["proposed_by"].strip().lower():
            raise ValueError("The approver must be someone other than the person who proposed it.")
        with self._conn() as conn:
            conn.execute(
                "UPDATE plan_drafts SET status = ?, decided_by = ?, decided_at = ?, decision_note = ?, version_id = ? WHERE draft_id = ?",
                ("Approved" if approve else "Rejected", decided_by.strip(), self._now(), note.strip(), version_id, draft_id),
            )

    def get_draft(self, draft_id: int) -> dict | None:
        with self._conn() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM plan_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["actions"] = json.loads(d.pop("actions_json"))
        return d

    def list_drafts(self, dataset_key: str) -> pd.DataFrame:
        with self._conn() as conn:
            df = pd.read_sql_query(
                "SELECT draft_id, name, status, proposed_by, proposed_at, decided_by, decided_at, decision_note, version_id, "
                "actions_json FROM plan_drafts WHERE dataset_key = ? ORDER BY draft_id DESC",
                conn, params=(dataset_key,),
            )
        df["actions"] = df.pop("actions_json").map(lambda s: len(json.loads(s)))
        return df

    def delete_draft(self, draft_id: int) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM plan_drafts WHERE draft_id = ? AND status IN ('Draft', 'Rejected')", (draft_id,))

    def load_plan_actions(self, dataset_key: str) -> list[dict]:
        with self._conn() as conn:
            row = conn.execute("SELECT actions_json FROM plan_actions WHERE dataset_key = ?", (dataset_key,)).fetchone()
        return json.loads(row[0]) if row else []

    def save_plan_actions(self, dataset_key: str, actions: list[dict]) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO plan_actions (dataset_key, updated_at, actions_json) VALUES (?, ?, ?) "
                "ON CONFLICT(dataset_key) DO UPDATE SET updated_at = excluded.updated_at, actions_json = excluded.actions_json",
                (dataset_key, self._now(), json.dumps(actions)),
            )

    # ---- Persistent Editable Tables (actions, countermeasures, overrides) ----
    def load_table(self, dataset_key: str, table_name: str, fallback: pd.DataFrame | None = None) -> pd.DataFrame:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT rows_json FROM state_tables WHERE dataset_key = ? AND table_name = ?",
                (dataset_key, table_name),
            ).fetchone()
        if row is None:
            if fallback is not None:
                self.save_table(dataset_key, table_name, fallback)
                return normalize(table_name, fallback)
            return empty_table(table_name)
        records = json.loads(row[0])
        return normalize(table_name, pd.DataFrame(records))

    def save_table(self, dataset_key: str, table_name: str, df: pd.DataFrame) -> None:
        norm = normalize(table_name, df)
        serial = norm.copy()
        for col in serial.columns:
            if pd.api.types.is_datetime64_any_dtype(serial[col].dtype):
                serial[col] = serial[col].dt.strftime("%Y-%m-%d").where(serial[col].notna(), None)
        payload = serial.to_dict(orient="records")
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO state_tables (dataset_key, table_name, updated_at, rows_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(dataset_key, table_name) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    rows_json  = excluded.rows_json
                """,
                (dataset_key, table_name, now_iso, json.dumps(payload)),
            )

    def reset_dataset_state(self, dataset_key: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM state_tables WHERE dataset_key = ?", (dataset_key,))

    # ---- Published Plan Versions & Frozen Horizon ----
    @staticmethod
    def _df_to_json(df: pd.DataFrame) -> str:
        cp = df.copy()
        for col in cp.columns:
            if pd.api.types.is_datetime64_any_dtype(cp[col].dtype):
                cp[col] = cp[col].dt.strftime("%Y-%m-%d").where(cp[col].notna(), None)
        return json.dumps(cp.to_dict(orient="records"))

    def publish_plan(
        self,
        dataset_key: str,
        scenario_name: str,
        summary: dict,
        sched: ScheduleResult,
        label: str = "",
        notes: str = "",
    ) -> int:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO plan_versions
                (dataset_key, label, published_at, scenario_name, notes, summary_json, orders_json, ops_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dataset_key,
                    label or scenario_name,
                    now_iso,
                    scenario_name,
                    notes,
                    json.dumps(summary),
                    self._df_to_json(sched.orders),
                    self._df_to_json(sched.operations),
                ),
            )
            vid = int(cur.lastrowid)
            if not label:
                conn.execute("UPDATE plan_versions SET label = ? WHERE version_id = ?", (f"v{vid} ({scenario_name})", vid))
        return vid

    def list_versions(self, dataset_key: str | None = None) -> pd.DataFrame:
        q = "SELECT version_id, dataset_key, label, published_at, scenario_name, notes, summary_json FROM plan_versions"
        params: tuple = ()
        if dataset_key is not None:
            q += " WHERE dataset_key = ?"
            params = (dataset_key,)
        q += " ORDER BY version_id DESC"
        with self._conn() as conn:
            rows = conn.execute(q, params).fetchall()
        out = []
        for vid, dkey, lbl, pub, scen, nts, sjson in rows:
            sm = json.loads(sjson)
            out.append(
                dict(
                    version_id=int(vid),
                    dataset_key=dkey,
                    version_tag=f"v{vid}",
                    label=lbl,
                    published_at=pub,
                    scenario_name=scen,
                    otd_pct=float(sm.get("otd_pct", 0.0)),
                    late_orders=int(sm.get("orders_late", 0)),
                    penalty_exposure=float(sm.get("penalty_exposure", 0.0)),
                    incremental_cost=float(sm.get("incremental_cost", 0.0)),
                    notes=nts,
                )
            )
        return pd.DataFrame(out)

    def get_version_tables(self, version_id: int) -> tuple[dict, pd.DataFrame, pd.DataFrame] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT version_id, label, published_at, scenario_name, notes, summary_json, orders_json, ops_json "
                "FROM plan_versions WHERE version_id = ?",
                (int(version_id),),
            ).fetchone()
        if row is None:
            return None
        vid, lbl, pub, scen, nts, sjson, ojson, opjson = row
        meta = dict(version_id=int(vid), label=lbl, published_at=pub, scenario_name=scen, notes=nts, summary=json.loads(sjson))
        ords = pd.DataFrame(json.loads(ojson))
        for c in ("release_gate_date", "planned_start", "scheduled_start", "scheduled_finish", "due_date"):
            if c in ords.columns:
                ords[c] = pd.to_datetime(ords[c], errors="coerce")
        ops = pd.DataFrame(json.loads(opjson))
        for c in ("start_date", "finish_date", "completed_date"):
            if c in ops.columns:
                ops[c] = pd.to_datetime(ops[c], errors="coerce")
        return meta, ords, ops

    def latest_version_id(self, dataset_key: str) -> int | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT MAX(version_id) FROM plan_versions WHERE dataset_key = ?",
                (dataset_key,),
            ).fetchone()
        return int(row[0]) if (row and row[0] is not None) else None

    def compare_schedule(self, cur_sched: ScheduleResult, version_id: int) -> PlanComparison | None:
        loaded = self.get_version_tables(version_id)
        if loaded is None:
            return None
        meta, base_ords, _ = loaded
        cur_act = cur_sched.orders[cur_sched.orders["status"] != COMPLETED_STATUS].copy()
        base_act = base_ords[base_ords["status"] != COMPLETED_STATUS].copy()
        if cur_act.empty or base_act.empty:
            return PlanComparison(int(version_id), meta["label"], meta["published_at"], 100.0, 0.0, 0.0, 0, 0, pd.DataFrame())

        merged = cur_act.merge(
            base_act[["order_id", "scheduled_start", "scheduled_finish", "schedule_status"]],
            on="order_id",
            how="inner",
            suffixes=("", "_prev"),
        )
        if merged.empty:
            return PlanComparison(int(version_id), meta["label"], meta["published_at"], 100.0, 0.0, 0.0, 0, 0, pd.DataFrame())

        merged["start_shift_days"] = (merged["scheduled_start"] - merged["scheduled_start_prev"]).dt.days
        merged["finish_shift_days"] = (merged["scheduled_finish"] - merged["scheduled_finish_prev"]).dt.days
        valid_fin = merged["finish_shift_days"].dropna()
        stable_cnt = int((valid_fin.abs() <= 1).sum())
        # Orders that changed from finite date to Beyond horizon (or vice versa) count as unstable
        na_changed = int((merged["scheduled_finish"].isna() != merged["scheduled_finish_prev"].isna()).sum())
        denom = max(1, len(valid_fin) + na_changed)
        stability = round(stable_cnt / denom * 100.0, 1)
        mean_fin_shift = round(float(valid_fin.abs().mean()), 2) if len(valid_fin) else 0.0
        valid_st = merged["start_shift_days"].dropna()
        nervousness = round(float(valid_st.abs().mean()), 2) if len(valid_st) else 0.0

        was_late = merged["schedule_status_prev"].isin(["Late", "Beyond horizon"])
        now_late = merged["schedule_status"].isin(["Late", "Beyond horizon"])
        newly_late = int((~was_late & now_late).sum())
        recovered = int((was_late & ~now_late).sum())

        diff_cols = pd.DataFrame(
            dict(
                order_id=merged["order_id"],
                customer=merged["customer"],
                due_date=merged["due_date"],
                prev_start=merged["scheduled_start_prev"],
                new_start=merged["scheduled_start"],
                start_shift_days=merged["start_shift_days"],
                prev_finish=merged["scheduled_finish_prev"],
                new_finish=merged["scheduled_finish"],
                finish_shift_days=merged["finish_shift_days"],
                prev_status=merged["schedule_status_prev"],
                new_status=merged["schedule_status"],
            )
        )
        # Track frozen operations that could not keep their published start date
        fm_rows: list[dict] = []
        if not cur_sched.operations.empty and "frozen_moved" in cur_sched.operations.columns:
            for op in cur_sched.operations[cur_sched.operations["frozen_moved"]].itertuples():
                pub_ts = pd.Timestamp(op.frozen_published_start) if pd.notna(op.frozen_published_start) else pd.NaT
                new_ts = pd.Timestamp(op.start_date) if pd.notna(op.start_date) else pd.NaT
                sh_d = int((new_ts - pub_ts).days) if (pd.notna(pub_ts) and pd.notna(new_ts)) else None
                fm_rows.append(
                    dict(
                        order_id=op.order_id,
                        wc_id=op.wc_id,
                        operation=op.operation,
                        published_start=pub_ts,
                        new_start=new_ts,
                        shift_days=sh_d,
                        reason=str(op.frozen_move_reason or f"no capacity on {op.wc_id}"),
                    )
                )
        frozen_moves_df = pd.DataFrame(
            fm_rows,
            columns=["order_id", "wc_id", "operation", "published_start", "new_start", "shift_days", "reason"],
        )

        return PlanComparison(
            baseline_version=int(version_id),
            baseline_label=str(meta["label"]),
            baseline_published_at=str(meta["published_at"]),
            stability_pct=stability,
            mean_abs_shift_days=mean_fin_shift,
            start_nervousness_days=nervousness,
            newly_late_orders=newly_late,
            recovered_orders=recovered,
            order_diffs=diff_cols,
            frozen_op_moves=frozen_moves_df,
        )
