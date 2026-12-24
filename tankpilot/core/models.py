"""Data models for SQLite persistence and runtime statistics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ConsentSource = Literal["remote_verified", "cached_verified", "embedded_default"]
SessionStatus = Literal[
    "running",
    "paused",
    "completed",
    "stopped",
    "emergency_stopped",
    "faulted",
]
BattleResult = Literal["win", "loss", "draw", "aborted", "unknown"]
SourceMode = Literal["mock", "real"]


@dataclass(frozen=True)
class ConsentRecord:
    accepted_at: str
    terms_version: str
    terms_sha256: str
    source: ConsentSource
    app_version: str
    id: int | None = None


@dataclass(frozen=True)
class RunSession:
    session_uuid: str
    mode: str
    source_mode: SourceMode
    preset_name: str
    started_at: str
    ended_at: str | None
    status: SessionStatus
    stop_reason: str
    battles_total: int
    battles_win: int
    battles_loss: int
    gold_delta: int
    exp_delta: int
    tasks_completed: int
    duration_seconds: float
    id: int | None = None


@dataclass(frozen=True)
class BattleRecord:
    session_uuid: str
    started_at: str
    ended_at: str
    duration_seconds: float
    result: BattleResult
    gold_delta: int
    exp_delta: int
    source_mode: SourceMode
    confidence: float = 0.0
    id: int | None = None


@dataclass(frozen=True)
class DailyModeStat:
    stat_date: str
    mode: str
    source_mode: SourceMode
    total_duration_s: float
    battles_total: int
    battles_win: int
    battles_loss: int
    gold_delta: int
    exp_delta: int
    tasks_completed: int

    @property
    def gold_per_hour(self) -> float:
        return (self.gold_delta / (self.total_duration_s / 3600.0)) if self.total_duration_s > 0 else 0.0

    @property
    def exp_per_hour(self) -> float:
        return (self.exp_delta / (self.total_duration_s / 3600.0)) if self.total_duration_s > 0 else 0.0


@dataclass(frozen=True)
class LocalLicenseCache:
    license_id: str
    device_id: str
    license_type: str
    credential_json: str
    last_verified_server_at: str
    last_seen_utc: str
    offline_grace_until: str
    expires_at: str | None
    license_version: int
    updated_at: str
    id: int = 1


@dataclass(frozen=True)
class TermsCache:
    version: str
    version_code: int
    title: str
    content_text: str
    content_sha256: str
    effective_at: str
    manifest_json: str
    verified_at: str
    id: int = 1


@dataclass(frozen=True)
class DiagnosticRecord:
    created_at: str
    session_uuid: str | None
    error_code: str
    message: str
    screenshot_path: str | None
    size_bytes: int = 0
    id: int | None = None


@dataclass(frozen=True)
class StatsSummary:
    source_mode: str
    sessions_total: int
    battles_total: int
    battles_win: int
    battles_loss: int
    win_rate: float
    gold_delta: int
    exp_delta: int
    tasks_completed: int
    total_duration_s: float
    gold_per_hour: float
    exp_per_hour: float


@dataclass(frozen=True)
class PeriodStatsRow:
    period: str
    mode: str
    source_mode: SourceMode
    total_duration_s: float
    battles_total: int
    battles_win: int
    battles_loss: int
    win_rate: float
    gold_delta: int
    exp_delta: int
    tasks_completed: int
    gold_per_hour: float
    exp_per_hour: float


__all__ = [
    "BattleRecord",
    "BattleResult",
    "ConsentRecord",
    "ConsentSource",
    "DailyModeStat",
    "DiagnosticRecord",
    "LocalLicenseCache",
    "PeriodStatsRow",
    "RunSession",
    "SessionStatus",
    "SourceMode",
    "StatsSummary",
    "TermsCache",
]
