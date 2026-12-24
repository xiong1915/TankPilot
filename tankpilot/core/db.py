"""Thread-safe SQLite repository for TankPilot (WAL mode, 10-table schema)."""

from __future__ import annotations

import csv
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from tankpilot.core.migrations import apply_migrations, configure_connection
from tankpilot.core.models import (
    BattleRecord,
    BattleResult,
    ConsentRecord,
    ConsentSource,
    DailyModeStat,
    DiagnosticRecord,
    LocalLicenseCache,
    PeriodStatsRow,
    RunSession,
    SessionStatus,
    SourceMode,
    StatsSummary,
    TermsCache,
)
from tankpilot.core.paths import get_paths


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _date_part(ts: str) -> str:
    if len(ts) >= 10 and ts[4] == "-" and ts[7] == "-":
        return ts[:10]
    return _local_today_str()


class TankPilotDB:
    """Thread-safe SQLite repository implementing all 10 TankPilot tables."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else get_paths().db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            isolation_level="DEFERRED",
        )
        configure_connection(self._conn)
        apply_migrations(self._conn)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None  # type: ignore[assignment]

    def __enter__(self) -> TankPilotDB:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def list_tables(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            return [str(r["name"]) for r in rows]

    def get_schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations"
            ).fetchone()
            return int(row["v"]) if row else 0

    # ------------------------------------------------------------------
    # Consent records (local only)
    # ------------------------------------------------------------------
    def record_consent(
        self,
        *,
        terms_version: str,
        terms_sha256: str,
        source: ConsentSource,
        app_version: str,
        accepted_at: str | None = None,
    ) -> ConsentRecord:
        ts = accepted_at or _utc_now_iso()
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    """
                    INSERT INTO consent_records (accepted_at, terms_version, terms_sha256, source, app_version)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (ts, terms_version, terms_sha256, source, app_version),
                )
                row_id = int(cur.lastrowid)
        return ConsentRecord(
            id=row_id,
            accepted_at=ts,
            terms_version=terms_version,
            terms_sha256=terms_sha256,
            source=source,
            app_version=app_version,
        )

    def get_latest_consent(self) -> ConsentRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM consent_records ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return ConsentRecord(
            id=int(row["id"]),
            accepted_at=str(row["accepted_at"]),
            terms_version=str(row["terms_version"]),
            terms_sha256=str(row["terms_sha256"]),
            source=row["source"],
            app_version=str(row["app_version"]),
        )

    def list_consents(self, limit: int = 50) -> list[ConsentRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM consent_records ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [
            ConsentRecord(
                id=int(r["id"]),
                accepted_at=str(r["accepted_at"]),
                terms_version=str(r["terms_version"]),
                terms_sha256=str(r["terms_sha256"]),
                source=r["source"],
                app_version=str(r["app_version"]),
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Run sessions & Battle records + Daily mode stats
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> RunSession:
        return RunSession(
            id=int(row["id"]),
            session_uuid=str(row["session_uuid"]),
            mode=str(row["mode"]),
            source_mode=row["source_mode"],
            preset_name=str(row["preset_name"]),
            started_at=str(row["started_at"]),
            ended_at=str(row["ended_at"]) if row["ended_at"] is not None else None,
            status=row["status"],
            stop_reason=str(row["stop_reason"]),
            battles_total=int(row["battles_total"]),
            battles_win=int(row["battles_win"]),
            battles_loss=int(row["battles_loss"]),
            gold_delta=int(row["gold_delta"]),
            exp_delta=int(row["exp_delta"]),
            tasks_completed=int(row["tasks_completed"]),
            duration_seconds=float(row["duration_seconds"]),
        )

    @staticmethod
    def _row_to_battle(row: sqlite3.Row) -> BattleRecord:
        return BattleRecord(
            id=int(row["id"]),
            session_uuid=str(row["session_uuid"]),
            started_at=str(row["started_at"]),
            ended_at=str(row["ended_at"]),
            duration_seconds=float(row["duration_seconds"]),
            result=row["result"],
            gold_delta=int(row["gold_delta"]),
            exp_delta=int(row["exp_delta"]),
            source_mode=row["source_mode"],
            confidence=float(row["confidence"]),
        )

    def create_run_session(
        self,
        *,
        mode: str,
        source_mode: SourceMode,
        preset_name: str = "",
        started_at: str | None = None,
        session_uuid: str | None = None,
        status: SessionStatus = "running",
    ) -> RunSession:
        sid = session_uuid or str(uuid.uuid4())
        ts = started_at or _utc_now_iso()
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO run_sessions (
                        session_uuid, mode, source_mode, preset_name, started_at, status
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (sid, mode, source_mode, preset_name, ts, status),
                )
            row = self._conn.execute(
                "SELECT * FROM run_sessions WHERE session_uuid = ?",
                (sid,),
            ).fetchone()
            assert row is not None
            return self._row_to_session(row)

    def update_run_session(
        self,
        session_uuid: str,
        *,
        status: SessionStatus | None = None,
        stop_reason: str | None = None,
        ended_at: str | None = None,
        battles_total: int | None = None,
        battles_win: int | None = None,
        battles_loss: int | None = None,
        gold_delta: int | None = None,
        exp_delta: int | None = None,
        tasks_completed: int | None = None,
        duration_seconds: float | None = None,
    ) -> RunSession:
        updates: list[str] = []
        params: list[Any] = []
        mapping = {
            "status": status,
            "stop_reason": stop_reason,
            "ended_at": ended_at,
            "battles_total": battles_total,
            "battles_win": battles_win,
            "battles_loss": battles_loss,
            "gold_delta": gold_delta,
            "exp_delta": exp_delta,
            "tasks_completed": tasks_completed,
            "duration_seconds": duration_seconds,
        }
        for col, val in mapping.items():
            if val is not None:
                updates.append(f"{col} = ?")
                params.append(val)

        with self._lock:
            if updates:
                params.append(session_uuid)
                with self._conn:
                    cur = self._conn.execute(
                        f"UPDATE run_sessions SET {', '.join(updates)} WHERE session_uuid = ?",
                        params,
                    )
                    if cur.rowcount == 0:
                        raise KeyError(f"Unknown session_uuid: {session_uuid}")
            row = self._conn.execute(
                "SELECT * FROM run_sessions WHERE session_uuid = ?",
                (session_uuid,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown session_uuid: {session_uuid}")
            return self._row_to_session(row)

    def increment_session_tasks(
        self,
        session_uuid: str,
        delta: int = 1,
        stat_date: str | None = None,
    ) -> RunSession:
        if delta < 0:
            raise ValueError("delta must be >= 0")
        date_key = stat_date or _local_today_str()
        with self._lock:
            with self._conn:
                row = self._conn.execute(
                    "SELECT mode, source_mode FROM run_sessions WHERE session_uuid = ?",
                    (session_uuid,),
                ).fetchone()
                if row is None:
                    raise KeyError(f"Unknown session_uuid: {session_uuid}")
                self._conn.execute(
                    """
                    UPDATE run_sessions
                    SET tasks_completed = tasks_completed + ?
                    WHERE session_uuid = ?
                    """,
                    (int(delta), session_uuid),
                )
                self._conn.execute(
                    """
                    INSERT INTO daily_mode_stats (
                        stat_date, mode, source_mode, tasks_completed
                    ) VALUES (?, ?, ?, ?)
                    ON CONFLICT(stat_date, mode, source_mode) DO UPDATE SET
                        tasks_completed = tasks_completed + excluded.tasks_completed
                    """,
                    (date_key, str(row["mode"]), str(row["source_mode"]), int(delta)),
                )
            updated = self._conn.execute(
                "SELECT * FROM run_sessions WHERE session_uuid = ?",
                (session_uuid,),
            ).fetchone()
            assert updated is not None
            return self._row_to_session(updated)

    def get_run_session(self, session_uuid: str) -> RunSession | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM run_sessions WHERE session_uuid = ?",
                (session_uuid,),
            ).fetchone()
        return self._row_to_session(row) if row is not None else None

    def list_run_sessions(
        self,
        *,
        limit: int = 100,
        mode: str | None = None,
        source_mode: SourceMode | None = None,
        status: SessionStatus | None = None,
    ) -> list[RunSession]:
        clauses: list[str] = []
        params: list[Any] = []
        if mode:
            clauses.append("mode = ?")
            params.append(mode)
        if source_mode:
            clauses.append("source_mode = ?")
            params.append(source_mode)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM run_sessions {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_session(r) for r in rows]

    def record_battle(
        self,
        session_uuid: str,
        *,
        started_at: str,
        ended_at: str,
        duration_seconds: float,
        result: BattleResult,
        gold_delta: int = 0,
        exp_delta: int = 0,
        source_mode: SourceMode | None = None,
        confidence: float = 0.0,
        tasks_completed_delta: int = 0,
        stat_date: str | None = None,
    ) -> BattleRecord:
        win_inc = 1 if result == "win" else 0
        loss_inc = 1 if result == "loss" else 0
        dur = max(0.0, float(duration_seconds))
        date_key = stat_date or _date_part(ended_at)

        with self._lock:
            with self._conn:
                sess = self._conn.execute(
                    "SELECT mode, source_mode FROM run_sessions WHERE session_uuid = ?",
                    (session_uuid,),
                ).fetchone()
                if sess is None:
                    raise KeyError(f"Unknown session_uuid: {session_uuid}")

                effective_source: SourceMode = source_mode or sess["source_mode"]
                cur = self._conn.execute(
                    """
                    INSERT INTO battle_records (
                        session_uuid, started_at, ended_at, duration_seconds,
                        result, gold_delta, exp_delta, source_mode, confidence
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_uuid,
                        started_at,
                        ended_at,
                        dur,
                        result,
                        int(gold_delta),
                        int(exp_delta),
                        effective_source,
                        float(confidence),
                    ),
                )
                battle_id = int(cur.lastrowid)

                self._conn.execute(
                    """
                    UPDATE run_sessions
                    SET battles_total = battles_total + 1,
                        battles_win = battles_win + ?,
                        battles_loss = battles_loss + ?,
                        gold_delta = gold_delta + ?,
                        exp_delta = exp_delta + ?,
                        tasks_completed = tasks_completed + ?,
                        duration_seconds = duration_seconds + ?
                    WHERE session_uuid = ?
                    """,
                    (
                        win_inc,
                        loss_inc,
                        int(gold_delta),
                        int(exp_delta),
                        int(tasks_completed_delta),
                        dur,
                        session_uuid,
                    ),
                )

                self._conn.execute(
                    """
                    INSERT INTO daily_mode_stats (
                        stat_date, mode, source_mode, total_duration_s,
                        battles_total, battles_win, battles_loss,
                        gold_delta, exp_delta, tasks_completed
                    ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
                    ON CONFLICT(stat_date, mode, source_mode) DO UPDATE SET
                        total_duration_s = total_duration_s + excluded.total_duration_s,
                        battles_total = battles_total + 1,
                        battles_win = battles_win + excluded.battles_win,
                        battles_loss = battles_loss + excluded.battles_loss,
                        gold_delta = gold_delta + excluded.gold_delta,
                        exp_delta = exp_delta + excluded.exp_delta,
                        tasks_completed = tasks_completed + excluded.tasks_completed
                    """,
                    (
                        date_key,
                        str(sess["mode"]),
                        effective_source,
                        dur,
                        win_inc,
                        loss_inc,
                        int(gold_delta),
                        int(exp_delta),
                        int(tasks_completed_delta),
                    ),
                )

        return BattleRecord(
            id=battle_id,
            session_uuid=session_uuid,
            started_at=started_at,
            ended_at=ended_at,
            duration_seconds=dur,
            result=result,
            gold_delta=int(gold_delta),
            exp_delta=int(exp_delta),
            source_mode=effective_source,
            confidence=float(confidence),
        )

    def list_battles(
        self,
        *,
        session_uuid: str | None = None,
        source_mode: SourceMode | None = None,
        limit: int = 200,
    ) -> list[BattleRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_uuid:
            clauses.append("session_uuid = ?")
            params.append(session_uuid)
        if source_mode:
            clauses.append("source_mode = ?")
            params.append(source_mode)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM battle_records {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_battle(r) for r in rows]

    # ------------------------------------------------------------------
    # Aggregations & CSV export
    # ------------------------------------------------------------------
    def get_dashboard_summary(
        self,
        *,
        source_mode: SourceMode | None = None,
        since_date: str | None = None,
    ) -> StatsSummary:
        sess_clauses: list[str] = []
        sess_params: list[Any] = []
        stat_clauses: list[str] = []
        stat_params: list[Any] = []

        if source_mode:
            sess_clauses.append("source_mode = ?")
            sess_params.append(source_mode)
            stat_clauses.append("source_mode = ?")
            stat_params.append(source_mode)
        if since_date:
            sess_clauses.append("substr(started_at, 1, 10) >= ?")
            sess_params.append(since_date)
            stat_clauses.append("stat_date >= ?")
            stat_params.append(since_date)

        sess_where = f"WHERE {' AND '.join(sess_clauses)}" if sess_clauses else ""
        stat_where = f"WHERE {' AND '.join(stat_clauses)}" if stat_clauses else ""

        with self._lock:
            sess_cnt_row = self._conn.execute(
                f"SELECT COUNT(*) AS cnt FROM run_sessions {sess_where}",
                sess_params,
            ).fetchone()
            agg_row = self._conn.execute(
                f"""
                SELECT
                    COALESCE(SUM(total_duration_s), 0.0) AS total_duration_s,
                    COALESCE(SUM(battles_total), 0) AS battles_total,
                    COALESCE(SUM(battles_win), 0) AS battles_win,
                    COALESCE(SUM(battles_loss), 0) AS battles_loss,
                    COALESCE(SUM(gold_delta), 0) AS gold_delta,
                    COALESCE(SUM(exp_delta), 0) AS exp_delta,
                    COALESCE(SUM(tasks_completed), 0) AS tasks_completed
                FROM daily_mode_stats {stat_where}
                """,
                stat_params,
            ).fetchone()

        total_dur = float(agg_row["total_duration_s"]) if agg_row else 0.0
        battles_total = int(agg_row["battles_total"]) if agg_row else 0
        battles_win = int(agg_row["battles_win"]) if agg_row else 0
        battles_loss = int(agg_row["battles_loss"]) if agg_row else 0
        gold_delta = int(agg_row["gold_delta"]) if agg_row else 0
        exp_delta = int(agg_row["exp_delta"]) if agg_row else 0
        tasks_completed = int(agg_row["tasks_completed"]) if agg_row else 0

        hours = total_dur / 3600.0
        return StatsSummary(
            source_mode=source_mode or "all",
            sessions_total=int(sess_cnt_row["cnt"]) if sess_cnt_row else 0,
            battles_total=battles_total,
            battles_win=battles_win,
            battles_loss=battles_loss,
            win_rate=(battles_win / battles_total) if battles_total > 0 else 0.0,
            gold_delta=gold_delta,
            exp_delta=exp_delta,
            tasks_completed=tasks_completed,
            total_duration_s=total_dur,
            gold_per_hour=(gold_delta / hours) if hours > 0 else 0.0,
            exp_per_hour=(exp_delta / hours) if hours > 0 else 0.0,
        )

    def get_hourly_yield(
        self, *, source_mode: SourceMode | None = None
    ) -> tuple[float, float]:
        summary = self.get_dashboard_summary(source_mode=source_mode)
        return summary.gold_per_hour, summary.exp_per_hour

    def get_daily_stats(
        self,
        *,
        days: int = 30,
        mode: str | None = None,
        source_mode: SourceMode | None = None,
    ) -> list[DailyModeStat]:
        clauses: list[str] = []
        params: list[Any] = []
        if mode:
            clauses.append("mode = ?")
            params.append(mode)
        if source_mode:
            clauses.append("source_mode = ?")
            params.append(source_mode)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(days)))
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT * FROM daily_mode_stats
                {where}
                ORDER BY stat_date DESC, mode ASC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [
            DailyModeStat(
                stat_date=str(r["stat_date"]),
                mode=str(r["mode"]),
                source_mode=r["source_mode"],
                total_duration_s=float(r["total_duration_s"]),
                battles_total=int(r["battles_total"]),
                battles_win=int(r["battles_win"]),
                battles_loss=int(r["battles_loss"]),
                gold_delta=int(r["gold_delta"]),
                exp_delta=int(r["exp_delta"]),
                tasks_completed=int(r["tasks_completed"]),
            )
            for r in rows
        ]

    def get_period_stats(
        self,
        *,
        granularity: Literal["daily", "weekly", "monthly"] = "daily",
        mode: str | None = None,
        source_mode: SourceMode | None = None,
        limit: int = 90,
    ) -> list[PeriodStatsRow]:
        if granularity == "daily":
            bucket_expr = "stat_date"
        elif granularity == "weekly":
            bucket_expr = "strftime('%Y-W%W', stat_date)"
        elif granularity == "monthly":
            bucket_expr = "substr(stat_date, 1, 7)"
        else:
            raise ValueError(f"Unsupported granularity: {granularity!r}")

        clauses: list[str] = []
        params: list[Any] = []
        if mode:
            clauses.append("mode = ?")
            params.append(mode)
        if source_mode:
            clauses.append("source_mode = ?")
            params.append(source_mode)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))

        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT
                    {bucket_expr} AS period,
                    mode,
                    source_mode,
                    SUM(total_duration_s) AS total_duration_s,
                    SUM(battles_total) AS battles_total,
                    SUM(battles_win) AS battles_win,
                    SUM(battles_loss) AS battles_loss,
                    SUM(gold_delta) AS gold_delta,
                    SUM(exp_delta) AS exp_delta,
                    SUM(tasks_completed) AS tasks_completed
                FROM daily_mode_stats
                {where}
                GROUP BY period, mode, source_mode
                ORDER BY period DESC, mode ASC
                LIMIT ?
                """,
                params,
            ).fetchall()

        result: list[PeriodStatsRow] = []
        for r in rows:
            dur = float(r["total_duration_s"])
            bt = int(r["battles_total"])
            bw = int(r["battles_win"])
            bl = int(r["battles_loss"])
            gd = int(r["gold_delta"])
            ed = int(r["exp_delta"])
            hours = dur / 3600.0
            result.append(
                PeriodStatsRow(
                    period=str(r["period"]),
                    mode=str(r["mode"]),
                    source_mode=r["source_mode"],
                    total_duration_s=dur,
                    battles_total=bt,
                    battles_win=bw,
                    battles_loss=bl,
                    win_rate=(bw / bt) if bt > 0 else 0.0,
                    gold_delta=gd,
                    exp_delta=ed,
                    tasks_completed=int(r["tasks_completed"]),
                    gold_per_hour=(gd / hours) if hours > 0 else 0.0,
                    exp_per_hour=(ed / hours) if hours > 0 else 0.0,
                )
            )
        return result

    def get_mode_breakdown(
        self, *, source_mode: SourceMode | None = None
    ) -> list[PeriodStatsRow]:
        clauses: list[str] = []
        params: list[Any] = []
        if source_mode:
            clauses.append("source_mode = ?")
            params.append(source_mode)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT
                    mode,
                    source_mode,
                    SUM(total_duration_s) AS total_duration_s,
                    SUM(battles_total) AS battles_total,
                    SUM(battles_win) AS battles_win,
                    SUM(battles_loss) AS battles_loss,
                    SUM(gold_delta) AS gold_delta,
                    SUM(exp_delta) AS exp_delta,
                    SUM(tasks_completed) AS tasks_completed
                FROM daily_mode_stats
                {where}
                GROUP BY mode, source_mode
                ORDER BY mode ASC, source_mode ASC
                """,
                params,
            ).fetchall()

        result: list[PeriodStatsRow] = []
        for r in rows:
            dur = float(r["total_duration_s"])
            bt = int(r["battles_total"])
            bw = int(r["battles_win"])
            gd = int(r["gold_delta"])
            ed = int(r["exp_delta"])
            hours = dur / 3600.0
            result.append(
                PeriodStatsRow(
                    period="all",
                    mode=str(r["mode"]),
                    source_mode=r["source_mode"],
                    total_duration_s=dur,
                    battles_total=bt,
                    battles_win=bw,
                    battles_loss=int(r["battles_loss"]),
                    win_rate=(bw / bt) if bt > 0 else 0.0,
                    gold_delta=gd,
                    exp_delta=ed,
                    tasks_completed=int(r["tasks_completed"]),
                    gold_per_hour=(gd / hours) if hours > 0 else 0.0,
                    exp_per_hour=(ed / hours) if hours > 0 else 0.0,
                )
            )
        return result

    def export_sessions_csv(
        self,
        output_path: Path,
        *,
        mode: str | None = None,
        source_mode: SourceMode | None = None,
    ) -> int:
        rows = self.list_run_sessions(limit=100_000, mode=mode, source_mode=source_mode)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "session_uuid",
                    "mode",
                    "source_mode",
                    "source_label",
                    "preset_name",
                    "started_at",
                    "ended_at",
                    "status",
                    "stop_reason",
                    "battles_total",
                    "battles_win",
                    "battles_loss",
                    "gold_delta",
                    "exp_delta",
                    "tasks_completed",
                    "duration_seconds",
                ]
            )
            for s in rows:
                writer.writerow(
                    [
                        s.session_uuid,
                        s.mode,
                        s.source_mode,
                        "MOCK" if s.source_mode == "mock" else "REAL",
                        s.preset_name,
                        s.started_at,
                        s.ended_at or "",
                        s.status,
                        s.stop_reason,
                        s.battles_total,
                        s.battles_win,
                        s.battles_loss,
                        s.gold_delta,
                        s.exp_delta,
                        s.tasks_completed,
                        f"{s.duration_seconds:.2f}",
                    ]
                )
        return len(rows)

    def export_battles_csv(
        self,
        output_path: Path,
        *,
        session_uuid: str | None = None,
        source_mode: SourceMode | None = None,
    ) -> int:
        rows = self.list_battles(
            session_uuid=session_uuid,
            source_mode=source_mode,
            limit=200_000,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "id",
                    "session_uuid",
                    "source_mode",
                    "source_label",
                    "started_at",
                    "ended_at",
                    "duration_seconds",
                    "result",
                    "gold_delta",
                    "exp_delta",
                    "confidence",
                ]
            )
            for b in rows:
                writer.writerow(
                    [
                        b.id,
                        b.session_uuid,
                        b.source_mode,
                        "MOCK" if b.source_mode == "mock" else "REAL",
                        b.started_at,
                        b.ended_at,
                        f"{b.duration_seconds:.2f}",
                        b.result,
                        b.gold_delta,
                        b.exp_delta,
                        f"{b.confidence:.4f}",
                    ]
                )
        return len(rows)

    def export_daily_stats_csv(
        self,
        output_path: Path,
        *,
        mode: str | None = None,
        source_mode: SourceMode | None = None,
    ) -> int:
        rows = self.get_daily_stats(days=3650, mode=mode, source_mode=source_mode)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "stat_date",
                    "mode",
                    "source_mode",
                    "source_label",
                    "total_duration_s",
                    "battles_total",
                    "battles_win",
                    "battles_loss",
                    "gold_delta",
                    "exp_delta",
                    "tasks_completed",
                    "gold_per_hour",
                    "exp_per_hour",
                ]
            )
            for d in rows:
                writer.writerow(
                    [
                        d.stat_date,
                        d.mode,
                        d.source_mode,
                        "MOCK" if d.source_mode == "mock" else "REAL",
                        f"{d.total_duration_s:.2f}",
                        d.battles_total,
                        d.battles_win,
                        d.battles_loss,
                        d.gold_delta,
                        d.exp_delta,
                        d.tasks_completed,
                        f"{d.gold_per_hour:.2f}",
                        f"{d.exp_per_hour:.2f}",
                    ]
                )
        return len(rows)

    # ------------------------------------------------------------------
    # Local license cache (singleton id = 1)
    # ------------------------------------------------------------------
    def save_license_cache(self, cache: LocalLicenseCache) -> LocalLicenseCache:
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO local_license_cache (
                        id, license_id, device_id, license_type, credential_json,
                        last_verified_server_at, last_seen_utc, offline_grace_until,
                        expires_at, license_version, updated_at
                    ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        license_id = excluded.license_id,
                        device_id = excluded.device_id,
                        license_type = excluded.license_type,
                        credential_json = excluded.credential_json,
                        last_verified_server_at = excluded.last_verified_server_at,
                        last_seen_utc = excluded.last_seen_utc,
                        offline_grace_until = excluded.offline_grace_until,
                        expires_at = excluded.expires_at,
                        license_version = excluded.license_version,
                        updated_at = excluded.updated_at
                    """,
                    (
                        cache.license_id,
                        cache.device_id,
                        cache.license_type,
                        cache.credential_json,
                        cache.last_verified_server_at,
                        cache.last_seen_utc,
                        cache.offline_grace_until,
                        cache.expires_at,
                        int(cache.license_version),
                        cache.updated_at,
                    ),
                )
        return cache

    def get_license_cache(self) -> LocalLicenseCache | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM local_license_cache WHERE id = 1"
            ).fetchone()
        if row is None:
            return None
        return LocalLicenseCache(
            id=int(row["id"]),
            license_id=str(row["license_id"]),
            device_id=str(row["device_id"]),
            license_type=str(row["license_type"]),
            credential_json=str(row["credential_json"]),
            last_verified_server_at=str(row["last_verified_server_at"]),
            last_seen_utc=str(row["last_seen_utc"]),
            offline_grace_until=str(row["offline_grace_until"]),
            expires_at=str(row["expires_at"]) if row["expires_at"] is not None else None,
            license_version=int(row["license_version"]),
            updated_at=str(row["updated_at"]),
        )

    def update_license_last_seen(self, last_seen_utc: str) -> None:
        now_iso = _utc_now_iso()
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    UPDATE local_license_cache
                    SET last_seen_utc = ?, updated_at = ?
                    WHERE id = 1
                    """,
                    (last_seen_utc, now_iso),
                )

    def clear_license_cache(self) -> None:
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM local_license_cache")

    # ------------------------------------------------------------------
    # Terms cache (singleton id = 1)
    # ------------------------------------------------------------------
    def save_terms_cache(self, cache: TermsCache) -> TermsCache:
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO terms_cache (
                        id, version, version_code, title, content_text,
                        content_sha256, effective_at, manifest_json, verified_at
                    ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        version = excluded.version,
                        version_code = excluded.version_code,
                        title = excluded.title,
                        content_text = excluded.content_text,
                        content_sha256 = excluded.content_sha256,
                        effective_at = excluded.effective_at,
                        manifest_json = excluded.manifest_json,
                        verified_at = excluded.verified_at
                    """,
                    (
                        cache.version,
                        int(cache.version_code),
                        cache.title,
                        cache.content_text,
                        cache.content_sha256,
                        cache.effective_at,
                        cache.manifest_json,
                        cache.verified_at,
                    ),
                )
        return cache

    def get_terms_cache(self) -> TermsCache | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM terms_cache WHERE id = 1").fetchone()
        if row is None:
            return None
        return TermsCache(
            id=int(row["id"]),
            version=str(row["version"]),
            version_code=int(row["version_code"]),
            title=str(row["title"]),
            content_text=str(row["content_text"]),
            content_sha256=str(row["content_sha256"]),
            effective_at=str(row["effective_at"]),
            manifest_json=str(row["manifest_json"]),
            verified_at=str(row["verified_at"]),
        )

    # ------------------------------------------------------------------
    # Diagnostic records & disk quota pruning
    # ------------------------------------------------------------------
    def add_diagnostic_record(
        self,
        *,
        error_code: str,
        message: str,
        session_uuid: str | None = None,
        screenshot_path: str | Path | None = None,
        size_bytes: int | None = None,
        created_at: str | None = None,
    ) -> DiagnosticRecord:
        ts = created_at or _utc_now_iso()
        path_str = str(screenshot_path) if screenshot_path is not None else None
        computed_size = 0
        if size_bytes is not None:
            computed_size = max(0, int(size_bytes))
        elif path_str:
            p = Path(path_str)
            if p.exists() and p.is_file():
                computed_size = p.stat().st_size

        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    """
                    INSERT INTO diagnostic_records (
                        created_at, session_uuid, error_code, message, screenshot_path, size_bytes
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (ts, session_uuid, error_code, message, path_str, computed_size),
                )
                row_id = int(cur.lastrowid)
        return DiagnosticRecord(
            id=row_id,
            created_at=ts,
            session_uuid=session_uuid,
            error_code=error_code,
            message=message,
            screenshot_path=path_str,
            size_bytes=computed_size,
        )

    def list_diagnostic_records(
        self, *, limit: int = 100, session_uuid: str | None = None
    ) -> list[DiagnosticRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_uuid:
            clauses.append("session_uuid = ?")
            params.append(session_uuid)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM diagnostic_records {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [
            DiagnosticRecord(
                id=int(r["id"]),
                created_at=str(r["created_at"]),
                session_uuid=str(r["session_uuid"]) if r["session_uuid"] is not None else None,
                error_code=str(r["error_code"]),
                message=str(r["message"]),
                screenshot_path=(
                    str(r["screenshot_path"]) if r["screenshot_path"] is not None else None
                ),
                size_bytes=int(r["size_bytes"]),
            )
            for r in rows
        ]

    def prune_diagnostics(
        self,
        quota_mb: float = 256.0,
        *,
        quota_bytes: int | None = None,
        diagnostics_dir: Path | None = None,
    ) -> tuple[int, int]:
        """Delete oldest diagnostic records & files until total size <= quota."""
        limit_bytes = (
            max(0, int(quota_bytes))
            if quota_bytes is not None
            else max(0, int(quota_mb * 1024 * 1024))
        )
        deleted_count = 0
        freed_bytes = 0

        with self._lock:
            rows = self._conn.execute(
                "SELECT id, screenshot_path, size_bytes FROM diagnostic_records ORDER BY id ASC"
            ).fetchall()
            total_bytes = sum(int(r["size_bytes"]) for r in rows)

            ids_to_delete: list[int] = []
            for r in rows:
                if total_bytes <= limit_bytes:
                    break
                row_size = int(r["size_bytes"])
                shot = r["screenshot_path"]
                if shot:
                    p = Path(str(shot))
                    if p.exists() and p.is_file():
                        try:
                            actual = p.stat().st_size
                            p.unlink()
                            row_size = max(row_size, actual)
                        except OSError:
                            pass
                ids_to_delete.append(int(r["id"]))
                total_bytes -= int(r["size_bytes"])
                freed_bytes += row_size
                deleted_count += 1

            if ids_to_delete:
                with self._conn:
                    placeholders = ",".join("?" for _ in ids_to_delete)
                    self._conn.execute(
                        f"DELETE FROM diagnostic_records WHERE id IN ({placeholders})",
                        ids_to_delete,
                    )

        target_dir = diagnostics_dir or get_paths().diagnostics_dir
        if target_dir.exists():
            files = sorted(
                (p for p in target_dir.rglob("*") if p.is_file()),
                key=lambda p: p.stat().st_mtime,
            )
            dir_bytes = sum(p.stat().st_size for p in files)
            for p in files:
                if dir_bytes <= limit_bytes:
                    break
                try:
                    sz = p.stat().st_size
                    p.unlink()
                    dir_bytes -= sz
                    freed_bytes += sz
                except OSError:
                    pass

        return deleted_count, freed_bytes

    # ------------------------------------------------------------------
    # App settings & preset configs
    # ------------------------------------------------------------------
    def set_setting(self, key: str, value: Any) -> None:
        now_iso = _utc_now_iso()
        value_json = json.dumps(value, ensure_ascii=False)
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO app_settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (key, value_json, now_iso),
                )

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return default
        return json.loads(str(row["value_json"]))

    def save_preset_record(self, name: str, mode: str, config: dict[str, Any]) -> None:
        now_iso = _utc_now_iso()
        cfg_json = json.dumps(config, ensure_ascii=False)
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO preset_configs (name, mode, config_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        mode = excluded.mode,
                        config_json = excluded.config_json,
                        updated_at = excluded.updated_at
                    """,
                    (name, mode, cfg_json, now_iso),
                )

    def get_preset_record(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT name, mode, config_json, updated_at FROM preset_configs WHERE name = ?",
                (name,),
            ).fetchone()
        if row is None:
            return None
        return {
            "name": str(row["name"]),
            "mode": str(row["mode"]),
            "config": json.loads(str(row["config_json"])),
            "updated_at": str(row["updated_at"]),
        }

    def list_preset_records(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, mode, config_json, updated_at FROM preset_configs ORDER BY name ASC"
            ).fetchall()
        return [
            {
                "name": str(r["name"]),
                "mode": str(r["mode"]),
                "config": json.loads(str(r["config_json"])),
                "updated_at": str(r["updated_at"]),
            }
            for r in rows
        ]

    def delete_preset_record(self, name: str) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "DELETE FROM preset_configs WHERE name = ?",
                    (name,),
                )
                return cur.rowcount > 0


__all__ = ["TankPilotDB"]
