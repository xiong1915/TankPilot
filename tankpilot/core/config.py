"""Typed configuration models and atomic JSON persistence for TankPilot."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from tankpilot.core.paths import get_paths

ThemeMode = Literal["dark", "light"]
CaptureBackendMode = Literal["auto", "wgc", "bitblt"]
UpdateChannel = Literal["stable", "beta"]
SourceMode = Literal["mock", "real"]
TaskMode = Literal["comprehensive", "gold_target", "exp_target", "daily_tasks", "custom"]
StopOperator = Literal["ANY", "ALL"]
StopConditionType = Literal[
    "duration_seconds",
    "max_battles",
    "gold_delta",
    "exp_delta",
    "tasks_completed",
    "end_time_hhmm",
]
CustomStepAction = Literal["wait_scene", "click_roi", "press_key", "sleep_ms"]

VALID_THEMES = ("dark", "light")
VALID_CAPTURE_BACKENDS = ("auto", "wgc", "bitblt")
VALID_UPDATE_CHANNELS = ("stable", "beta")
VALID_SOURCE_MODES = ("mock", "real")
VALID_TASK_MODES = ("comprehensive", "gold_target", "exp_target", "daily_tasks", "custom")
VALID_STOP_OPERATORS = ("ANY", "ALL")
VALID_STOP_CONDITION_TYPES = (
    "duration_seconds",
    "max_battles",
    "gold_delta",
    "exp_delta",
    "tasks_completed",
    "end_time_hhmm",
)
VALID_CUSTOM_STEP_ACTIONS = ("wait_scene", "click_roi", "press_key", "sleep_ms")
_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_SAFE_PRESET_NAME_RE = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fff ]{1,64}$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_hhmm(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not _HHMM_RE.match(value.strip()):
        raise ValueError(f"{field_name} must be HH:MM (00:00-23:59), got {value!r}")
    return value.strip()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


@dataclass
class AppConfig:
    schema_version: int = 1
    theme: ThemeMode = "dark"
    capture_backend: CaptureBackendMode = "auto"
    fps_idle: float = 2.0
    fps_active: float = 15.0
    fps_low_resource: float = 5.0
    low_resource_mode: bool = False
    diagnostic_screenshot_enabled: bool = True
    diagnostic_quota_mb: int = 256
    log_max_bytes: int = 5 * 1024 * 1024
    log_backup_count: int = 5
    log_retention_days: int = 14
    log_level: str = "INFO"
    server_url: str = field(
        default_factory=lambda: os.environ.get("TANKPILOT_API_BASE_URL", "http://127.0.0.1:8787")
    )
    update_channel: UpdateChannel = "stable"
    source_mode: SourceMode = "mock"
    active_preset: str = "default"
    window_title_hint: str = ""
    end_notification_enabled: bool = True
    end_sound_enabled: bool = False

    def validate(self) -> AppConfig:
        if self.theme not in VALID_THEMES:
            raise ValueError(f"Unsupported theme: {self.theme!r}")
        if self.capture_backend not in VALID_CAPTURE_BACKENDS:
            raise ValueError(f"Unsupported capture_backend: {self.capture_backend!r}")
        if self.update_channel not in VALID_UPDATE_CHANNELS:
            raise ValueError(f"Unsupported update_channel: {self.update_channel!r}")
        if self.source_mode not in VALID_SOURCE_MODES:
            raise ValueError(f"Unsupported source_mode: {self.source_mode!r}")
        if self.fps_idle <= 0 or self.fps_active <= 0 or self.fps_low_resource <= 0:
            raise ValueError("FPS values must be positive")
        if self.diagnostic_quota_mb < 1:
            raise ValueError("diagnostic_quota_mb must be >= 1")
        if self.log_max_bytes < 65536:
            raise ValueError("log_max_bytes must be >= 65536")
        if self.log_backup_count < 1:
            raise ValueError("log_backup_count must be >= 1")
        if self.log_retention_days < 1:
            raise ValueError("log_retention_days must be >= 1")
        if not self.server_url or not isinstance(self.server_url, str):
            raise ValueError("server_url must be a non-empty string")
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppConfig:
        defaults = cls()
        kwargs: dict[str, Any] = {}
        for field_name in defaults.__dataclass_fields__:
            if field_name in data and data[field_name] is not None:
                kwargs[field_name] = data[field_name]
        cfg = cls(**kwargs)
        return cfg.validate()


@dataclass
class StopCondition:
    type: StopConditionType
    value: int | float | str

    def validate(self) -> StopCondition:
        if self.type not in VALID_STOP_CONDITION_TYPES:
            raise ValueError(f"Unsupported stop condition type: {self.type!r}")
        if self.type == "end_time_hhmm":
            self.value = _validate_hhmm(str(self.value), "end_time_hhmm")
        else:
            if isinstance(self.value, bool):
                raise ValueError(f"Stop condition {self.type} value cannot be bool")
            num = float(self.value)
            if num <= 0:
                raise ValueError(f"Stop condition {self.type} value must be > 0, got {self.value!r}")
            self.value = int(num) if isinstance(self.value, int) else num
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {"type": self.type, "value": self.value}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StopCondition:
        return cls(type=data["type"], value=data["value"]).validate()


@dataclass
class StopConditionsConfig:
    operator: StopOperator = "ANY"
    conditions: list[StopCondition] = field(default_factory=list)

    def validate(self) -> StopConditionsConfig:
        if self.operator not in VALID_STOP_OPERATORS:
            raise ValueError(f"Unsupported stop condition operator: {self.operator!r}")
        self.conditions = [c.validate() for c in self.conditions]
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "operator": self.operator,
            "conditions": [c.to_dict() for c in self.conditions],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StopConditionsConfig:
        raw_conditions = data.get("conditions", [])
        conditions = [
            c if isinstance(c, StopCondition) else StopCondition.from_dict(c)
            for c in raw_conditions
        ]
        return cls(
            operator=data.get("operator", "ANY"),
            conditions=conditions,
        ).validate()


@dataclass
class ScheduledStartConfig:
    enabled: bool = False
    target_time_hhmm: str = "08:00"

    def validate(self) -> ScheduledStartConfig:
        self.target_time_hhmm = _validate_hhmm(self.target_time_hhmm, "target_time_hhmm")
        self.enabled = bool(self.enabled)
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {"enabled": self.enabled, "target_time_hhmm": self.target_time_hhmm}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScheduledStartConfig:
        return cls(
            enabled=bool(data.get("enabled", False)),
            target_time_hhmm=str(data.get("target_time_hhmm", "08:00")),
        ).validate()


@dataclass
class EndNotificationConfig:
    desktop_toast: bool = True
    in_app_banner: bool = True
    sound_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "desktop_toast": bool(self.desktop_toast),
            "in_app_banner": bool(self.in_app_banner),
            "sound_enabled": bool(self.sound_enabled),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EndNotificationConfig:
        return cls(
            desktop_toast=bool(data.get("desktop_toast", True)),
            in_app_banner=bool(data.get("in_app_banner", True)),
            sound_enabled=bool(data.get("sound_enabled", False)),
        )


@dataclass
class CustomStep:
    action: CustomStepAction
    target: str | list[float]
    timeout_ms: int = 5000

    def validate(self) -> CustomStep:
        if self.action not in VALID_CUSTOM_STEP_ACTIONS:
            raise ValueError(f"Unsupported custom step action: {self.action!r}")
        if self.timeout_ms < 50:
            raise ValueError("custom step timeout_ms must be >= 50")
        if self.action == "click_roi":
            if not isinstance(self.target, list) or len(self.target) != 4:
                raise ValueError("click_roi target must be a 4-float normalized ROI [x1,y1,x2,y2]")
            coords = [float(x) for x in self.target]
            if any(c < 0.0 or c > 1.0 for c in coords):
                raise ValueError("click_roi coordinates must be within [0.0, 1.0]")
            self.target = coords
        elif self.action == "sleep_ms":
            ms = int(self.target) if not isinstance(self.target, list) else -1
            if ms < 0:
                raise ValueError("sleep_ms target must be a non-negative integer string or number")
            self.target = str(ms)
        else:
            if not isinstance(self.target, str) or not self.target.strip():
                raise ValueError(f"custom step {self.action} requires non-empty string target")
            self.target = self.target.strip()
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "action": self.action,
            "target": self.target,
            "timeout_ms": int(self.timeout_ms),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CustomStep:
        return cls(
            action=data["action"],
            target=data["target"],
            timeout_ms=int(data.get("timeout_ms", 5000)),
        ).validate()


@dataclass
class TaskConfig:
    mode: TaskMode = "comprehensive"
    source_mode: SourceMode = "mock"
    stop_conditions: StopConditionsConfig = field(default_factory=StopConditionsConfig)
    scheduled_start: ScheduledStartConfig = field(default_factory=ScheduledStartConfig)
    close_game_on_finish: bool = False
    end_notification: EndNotificationConfig = field(default_factory=EndNotificationConfig)
    steps: list[CustomStep] = field(default_factory=list)
    target_gold_delta: int = 0
    target_exp_delta: int = 0
    max_retries_per_fault: int = 3
    consecutive_failure_limit: int = 3
    no_progress_timeout_seconds: float = 90.0
    action_delay_ms: int = 250

    def validate(self) -> TaskConfig:
        if self.mode not in VALID_TASK_MODES:
            raise ValueError(f"Unsupported task mode: {self.mode!r}")
        if self.source_mode not in VALID_SOURCE_MODES:
            raise ValueError(f"Unsupported source_mode: {self.source_mode!r}")
        self.stop_conditions.validate()
        self.scheduled_start.validate()
        self.steps = [s.validate() for s in self.steps]
        if self.target_gold_delta < 0 or self.target_exp_delta < 0:
            raise ValueError("target_gold_delta and target_exp_delta must be >= 0")
        if self.max_retries_per_fault < 0 or self.consecutive_failure_limit < 1:
            raise ValueError("Invalid retry/failure limits")
        if self.no_progress_timeout_seconds <= 0:
            raise ValueError("no_progress_timeout_seconds must be > 0")
        if self.action_delay_ms < 0:
            raise ValueError("action_delay_ms must be >= 0")
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "mode": self.mode,
            "source_mode": self.source_mode,
            "stop_conditions": self.stop_conditions.to_dict(),
            "scheduled_start": self.scheduled_start.to_dict(),
            "close_game_on_finish": bool(self.close_game_on_finish),
            "end_notification": self.end_notification.to_dict(),
            "steps": [s.to_dict() for s in self.steps],
            "target_gold_delta": int(self.target_gold_delta),
            "target_exp_delta": int(self.target_exp_delta),
            "max_retries_per_fault": int(self.max_retries_per_fault),
            "consecutive_failure_limit": int(self.consecutive_failure_limit),
            "no_progress_timeout_seconds": float(self.no_progress_timeout_seconds),
            "action_delay_ms": int(self.action_delay_ms),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TaskConfig:
        raw_steps = data.get("steps", data.get("custom_steps", []))
        steps = [s if isinstance(s, CustomStep) else CustomStep.from_dict(s) for s in raw_steps]
        stop_raw = data.get("stop_conditions") or {}
        sched_raw = data.get("scheduled_start") or {}
        notif_raw = data.get("end_notification") or {}
        return cls(
            mode=data.get("mode", "comprehensive"),
            source_mode=data.get("source_mode", "mock"),
            stop_conditions=(
                stop_raw
                if isinstance(stop_raw, StopConditionsConfig)
                else StopConditionsConfig.from_dict(stop_raw)
            ),
            scheduled_start=(
                sched_raw
                if isinstance(sched_raw, ScheduledStartConfig)
                else ScheduledStartConfig.from_dict(sched_raw)
            ),
            close_game_on_finish=bool(data.get("close_game_on_finish", False)),
            end_notification=(
                notif_raw
                if isinstance(notif_raw, EndNotificationConfig)
                else EndNotificationConfig.from_dict(notif_raw)
            ),
            steps=steps,
            target_gold_delta=int(data.get("target_gold_delta", 0)),
            target_exp_delta=int(data.get("target_exp_delta", 0)),
            max_retries_per_fault=int(data.get("max_retries_per_fault", 3)),
            consecutive_failure_limit=int(data.get("consecutive_failure_limit", 3)),
            no_progress_timeout_seconds=float(data.get("no_progress_timeout_seconds", 90.0)),
            action_delay_ms=int(data.get("action_delay_ms", 250)),
        ).validate()


@dataclass
class PresetConfig:
    name: str
    task: TaskConfig = field(default_factory=TaskConfig)
    description: str = ""
    updated_at: str = field(default_factory=_utc_now_iso)

    def validate(self) -> PresetConfig:
        cleaned = self.name.strip()
        if not cleaned or not _SAFE_PRESET_NAME_RE.match(cleaned):
            raise ValueError(f"Invalid preset name: {self.name!r}")
        self.name = cleaned
        self.task.validate()
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "schema_version": 1,
            "name": self.name,
            "description": self.description,
            "updated_at": self.updated_at or _utc_now_iso(),
            "task": self.task.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PresetConfig:
        task_raw = data.get("task") if "task" in data else data
        return cls(
            name=str(data.get("name", "default")),
            description=str(data.get("description", "")),
            updated_at=str(data.get("updated_at", _utc_now_iso())),
            task=task_raw if isinstance(task_raw, TaskConfig) else TaskConfig.from_dict(task_raw),
        ).validate()


def load_app_config(path: Path | None = None) -> AppConfig:
    target = path or get_paths().config_file
    if not target.exists():
        return AppConfig()
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid config JSON object in {target}")
    return AppConfig.from_dict(data)


def save_app_config(config: AppConfig, path: Path | None = None) -> Path:
    target = path or get_paths().config_file
    _atomic_write_json(target, config.to_dict())
    return target


def _preset_file(name: str, presets_dir: Path | None = None) -> Path:
    cleaned = name.strip()
    if not cleaned or not _SAFE_PRESET_NAME_RE.match(cleaned):
        raise ValueError(f"Invalid preset name: {name!r}")
    base = presets_dir or get_paths().presets_dir
    return base / f"{cleaned}.json"


def save_preset(preset: PresetConfig, presets_dir: Path | None = None) -> Path:
    preset.updated_at = _utc_now_iso()
    target = _preset_file(preset.name, presets_dir=presets_dir)
    _atomic_write_json(target, preset.to_dict())
    return target


def load_preset(name: str, presets_dir: Path | None = None) -> PresetConfig:
    target = _preset_file(name, presets_dir=presets_dir)
    if not target.exists():
        raise FileNotFoundError(f"Preset not found: {name}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid preset JSON in {target}")
    return PresetConfig.from_dict(data)


def list_presets(presets_dir: Path | None = None) -> list[PresetConfig]:
    base = presets_dir or get_paths().presets_dir
    if not base.exists():
        return []
    items: list[PresetConfig] = []
    for file_path in sorted(base.glob("*.json")):
        try:
            data = json.loads(file_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                items.append(PresetConfig.from_dict(data))
        except (ValueError, KeyError, json.JSONDecodeError):
            continue
    return items


def delete_preset(name: str, presets_dir: Path | None = None) -> bool:
    target = _preset_file(name, presets_dir=presets_dir)
    if target.exists():
        target.unlink()
        return True
    return False


__all__ = [
    "AppConfig",
    "CustomStep",
    "EndNotificationConfig",
    "PresetConfig",
    "ScheduledStartConfig",
    "StopCondition",
    "StopConditionsConfig",
    "TaskConfig",
    "VALID_CAPTURE_BACKENDS",
    "VALID_CUSTOM_STEP_ACTIONS",
    "VALID_SOURCE_MODES",
    "VALID_STOP_CONDITION_TYPES",
    "VALID_STOP_OPERATORS",
    "VALID_TASK_MODES",
    "VALID_THEMES",
    "VALID_UPDATE_CHANNELS",
    "delete_preset",
    "list_presets",
    "load_app_config",
    "load_preset",
    "save_app_config",
    "save_preset",
]
