"""Unit tests for SQLite 10-table migrations, transactions, aggregations, CSV & quota pruning."""

from __future__ import annotations

import csv
import sqlite3
import threading
from pathlib import Path

import pytest

from tankpilot.core.db import TankPilotDB
from tankpilot.core.models import LocalLicenseCache, TermsCache

EXPECTED_TABLES = {
    "schema_migrations",
    "consent_records",
    "run_sessions",
    "battle_records",
    "daily_mode_stats",
    "local_license_cache",
    "terms_cache",
    "diagnostic_records",
    "app_settings",
    "preset_configs",
}


def test_sqlite_10_tables_and_pragmas(isolated_tankpilot_env: dict[str, Path]) -> None:
    with TankPilotDB() as db:
        assert db.db_path == isolated_tankpilot_env["data_dir"] / "tankpilot.db"
        assert db.get_schema_version() == 1
        assert set(db.list_tables()) == EXPECTED_TABLES
        journal = db._conn.execute("PRAGMA journal_mode;").fetchone()[0]
        fk = db._conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert str(journal).lower() == "wal"
        assert int(fk) == 1


def test_consent_license_terms_settings_and_presets() -> None:
    with TankPilotDB() as db:
        consent = db.record_consent(
            terms_version="1.0.0",
            terms_sha256="a" * 64,
            source="embedded_default",
            app_version="0.1.0-alpha.1",
        )
        assert consent.id == 1
        latest = db.get_latest_consent()
        assert latest == consent

        lic = LocalLicenseCache(
            license_id="lic-1",
            device_id="dev-1",
            license_type="month",
            credential_json='{"payload":{},"signature_b64":"sig"}',
            last_verified_server_at="2026-12-24T10:00:00Z",
            last_seen_utc="2026-12-24T10:05:00Z",
            offline_grace_until="2026-12-25T10:00:00Z",
            expires_at="2027-01-23T10:00:00Z",
            license_version=1,
            updated_at="2026-12-24T10:05:00Z",
        )
        db.save_license_cache(lic)
        assert db.get_license_cache() == lic
        db.update_license_last_seen("2026-12-24T10:15:00Z")
        assert db.get_license_cache().last_seen_utc == "2026-12-24T10:15:00Z"

        terms = TermsCache(
            version="1.0.0",
            version_code=1,
            title="用户协议",
            content_text="正文",
            content_sha256="b" * 64,
            effective_at="2026-12-24T00:00:00Z",
            manifest_json="{}",
            verified_at="2026-12-24T10:00:00Z",
        )
        db.save_terms_cache(terms)
        assert db.get_terms_cache() == terms

        db.set_setting("ui.sidebar_collapsed", True)
        assert db.get_setting("ui.sidebar_collapsed") is True
        assert db.get_setting("missing", 42) == 42

        db.save_preset_record("gold-rush", "gold_target", {"target_gold_delta": 5000})
        assert db.get_preset_record("gold-rush")["config"]["target_gold_delta"] == 5000
        assert len(db.list_preset_records()) == 1
        assert db.delete_preset_record("gold-rush") is True
        assert db.get_preset_record("gold-rush") is None


def test_battles_aggregations_and_csv_export(tmp_path: Path) -> None:
    with TankPilotDB() as db:
        s_mock = db.create_run_session(
            mode="gold_target",
            source_mode="mock",
            preset_name="mock-preset",
            started_at="2026-12-24T10:00:00Z",
        )
        s_real = db.create_run_session(
            mode="comprehensive",
            source_mode="real",
            preset_name="real-preset",
            started_at="2026-12-24T11:00:00Z",
        )

        db.record_battle(
            s_mock.session_uuid,
            started_at="2026-12-24T10:00:00Z",
            ended_at="2026-12-24T10:30:00Z",
            duration_seconds=1800.0,
            result="win",
            gold_delta=1200,
            exp_delta=600,
            confidence=0.95,
            tasks_completed_delta=1,
        )
        db.record_battle(
            s_mock.session_uuid,
            started_at="2026-12-24T10:30:00Z",
            ended_at="2026-12-24T11:00:00Z",
            duration_seconds=1800.0,
            result="loss",
            gold_delta=400,
            exp_delta=200,
            confidence=0.91,
        )
        db.record_battle(
            s_real.session_uuid,
            started_at="2026-12-24T11:00:00Z",
            ended_at="2026-12-24T11:30:00Z",
            duration_seconds=1800.0,
            result="win",
            gold_delta=2000,
            exp_delta=1000,
            confidence=0.98,
        )
        db.update_run_session(
            s_mock.session_uuid, status="completed", ended_at="2026-12-24T11:00:00Z"
        )

        # Foreign key violation rejected
        with pytest.raises(KeyError):
            db.record_battle(
                "non-existent-session",
                started_at="2026-12-24T10:00:00Z",
                ended_at="2026-12-24T10:01:00Z",
                duration_seconds=60.0,
                result="win",
            )

        mock_summary = db.get_dashboard_summary(source_mode="mock")
        assert mock_summary.battles_total == 2
        assert mock_summary.battles_win == 1
        assert mock_summary.battles_loss == 1
        assert mock_summary.win_rate == pytest.approx(0.5)
        assert mock_summary.gold_delta == 1600
        assert mock_summary.exp_delta == 800
        assert mock_summary.tasks_completed == 1
        assert mock_summary.gold_per_hour == pytest.approx(1600.0)
        assert mock_summary.exp_per_hour == pytest.approx(800.0)

        real_summary = db.get_dashboard_summary(source_mode="real")
        assert real_summary.battles_total == 1
        assert real_summary.gold_per_hour == pytest.approx(4000.0)

        assert len(db.get_period_stats(granularity="daily")) == 2
        assert len(db.get_period_stats(granularity="weekly")) == 2
        assert len(db.get_period_stats(granularity="monthly")) == 2
        assert len(db.get_mode_breakdown(source_mode="mock")) == 1

        sessions_csv = tmp_path / "sessions.csv"
        battles_csv = tmp_path / "battles.csv"
        daily_csv = tmp_path / "daily.csv"
        assert db.export_sessions_csv(sessions_csv) == 2
        assert db.export_battles_csv(battles_csv) == 3
        assert db.export_daily_stats_csv(daily_csv) == 2

        with battles_csv.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        assert {r["source_label"] for r in rows} == {"MOCK", "REAL"}
        assert {r["source_mode"] for r in rows} == {"mock", "real"}


def test_thread_safety_and_diagnostic_quota_pruning(isolated_tankpilot_env: dict[str, Path]) -> None:
    diag_dir = isolated_tankpilot_env["data_dir"] / "diagnostics"
    diag_dir.mkdir(parents=True, exist_ok=True)

    with TankPilotDB() as db:
        sess = db.create_run_session(mode="comprehensive", source_mode="mock")
        errors: list[Exception] = []

        def worker(idx: int) -> None:
            try:
                for j in range(10):
                    db.record_battle(
                        sess.session_uuid,
                        started_at="2026-12-24T10:00:00Z",
                        ended_at="2026-12-24T10:01:00Z",
                        duration_seconds=60.0,
                        result="win" if (idx + j) % 2 == 0 else "loss",
                        gold_delta=100,
                        exp_delta=50,
                    )
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []
        updated = db.get_run_session(sess.session_uuid)
        assert updated is not None
        assert updated.battles_total == 40

        # Diagnostic quota pruning (5 files x 1000 bytes -> prune to 2500 bytes)
        for i in range(5):
            shot = diag_dir / f"err_{i}.png"
            shot.write_bytes(b"X" * 1000)
            db.add_diagnostic_record(
                error_code="UNKNOWN_POPUP",
                message=f"popup #{i}",
                session_uuid=sess.session_uuid,
                screenshot_path=shot,
            )

        deleted, freed = db.prune_diagnostics(quota_bytes=2500, diagnostics_dir=diag_dir)
        assert deleted == 3
        assert freed >= 3000
        remaining = db.list_diagnostic_records()
        assert len(remaining) == 2
        assert not (diag_dir / "err_0.png").exists()
        assert not (diag_dir / "err_2.png").exists()
        assert (diag_dir / "err_3.png").exists()
        assert (diag_dir / "err_4.png").exists()
