"""Versioned SQLite schema migrations for TankPilot."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

MIGRATION_1_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS consent_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    accepted_at TEXT NOT NULL,
    terms_version TEXT NOT NULL,
    terms_sha256 TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('remote_verified','cached_verified','embedded_default')),
    app_version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_uuid TEXT NOT NULL UNIQUE,
    mode TEXT NOT NULL CHECK(mode IN ('comprehensive','gold_target','exp_target','daily_tasks','custom')),
    source_mode TEXT NOT NULL CHECK(source_mode IN ('mock','real')),
    preset_name TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL CHECK(status IN ('running','paused','completed','stopped','emergency_stopped','faulted')),
    stop_reason TEXT NOT NULL DEFAULT '',
    battles_total INTEGER NOT NULL DEFAULT 0,
    battles_win INTEGER NOT NULL DEFAULT 0,
    battles_loss INTEGER NOT NULL DEFAULT 0,
    gold_delta INTEGER NOT NULL DEFAULT 0,
    exp_delta INTEGER NOT NULL DEFAULT 0,
    tasks_completed INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS battle_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_uuid TEXT NOT NULL REFERENCES run_sessions(session_uuid) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    duration_seconds REAL NOT NULL,
    result TEXT NOT NULL CHECK(result IN ('win','loss','draw','aborted','unknown')),
    gold_delta INTEGER NOT NULL DEFAULT 0,
    exp_delta INTEGER NOT NULL DEFAULT 0,
    source_mode TEXT NOT NULL CHECK(source_mode IN ('mock','real')),
    confidence REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS daily_mode_stats (
    stat_date TEXT NOT NULL,
    mode TEXT NOT NULL,
    source_mode TEXT NOT NULL CHECK(source_mode IN ('mock','real')),
    total_duration_s REAL NOT NULL DEFAULT 0.0,
    battles_total INTEGER NOT NULL DEFAULT 0,
    battles_win INTEGER NOT NULL DEFAULT 0,
    battles_loss INTEGER NOT NULL DEFAULT 0,
    gold_delta INTEGER NOT NULL DEFAULT 0,
    exp_delta INTEGER NOT NULL DEFAULT 0,
    tasks_completed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (stat_date, mode, source_mode)
);

CREATE TABLE IF NOT EXISTS local_license_cache (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    license_id TEXT NOT NULL,
    device_id TEXT NOT NULL,
    license_type TEXT NOT NULL,
    credential_json TEXT NOT NULL,
    last_verified_server_at TEXT NOT NULL,
    last_seen_utc TEXT NOT NULL,
    offline_grace_until TEXT NOT NULL,
    expires_at TEXT,
    license_version INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS terms_cache (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    version TEXT NOT NULL,
    version_code INTEGER NOT NULL,
    title TEXT NOT NULL,
    content_text TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    verified_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS diagnostic_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    session_uuid TEXT,
    error_code TEXT NOT NULL,
    message TEXT NOT NULL,
    screenshot_path TEXT,
    size_bytes INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS preset_configs (
    name TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    config_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_run_sessions_started_at ON run_sessions(started_at);
CREATE INDEX IF NOT EXISTS idx_run_sessions_mode_source ON run_sessions(mode, source_mode);
CREATE INDEX IF NOT EXISTS idx_battle_records_session_uuid ON battle_records(session_uuid);
CREATE INDEX IF NOT EXISTS idx_battle_records_ended_at ON battle_records(ended_at);
CREATE INDEX IF NOT EXISTS idx_diagnostic_records_created_at ON diagnostic_records(created_at);
"""

MIGRATIONS: list[tuple[int, str]] = [
    (1, MIGRATION_1_SQL),
]


def configure_connection(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")


def apply_migrations(conn: sqlite3.Connection) -> list[int]:
    """Apply any pending schema migrations inside transactions."""
    configure_connection(conn)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        """
    )
    existing_rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
    applied_versions = {int(row["version"]) for row in existing_rows}

    newly_applied: list[int] = []
    for version, sql_script in MIGRATIONS:
        if version in applied_versions:
            continue
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.executescript(sql_script)
        with conn:
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, now_iso),
            )
        newly_applied.append(version)
    return newly_applied


__all__ = ["MIGRATIONS", "apply_migrations", "configure_connection"]
