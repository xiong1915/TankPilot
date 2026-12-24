"""Application directory resolution for TankPilot.

All user-writable data lives under %APPDATA%\\TankPilot (config/presets) and
%LOCALAPPDATA%\\TankPilot (data/logs/diagnostics/identity/updates).
Environment variables TANKPILOT_CONFIG_DIR, TANKPILOT_DATA_DIR, and
TANKPILOT_IDENTITY_DIR override those locations for tests and portable isolation.
User data is never written to the installation directory.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_DIR_NAME = "TankPilot"


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return Path(value).expanduser().resolve()


def _default_roaming_root() -> Path:
    appdata = os.environ.get("APPDATA", "").strip()
    base = Path(appdata).expanduser() if appdata else (Path.home() / "AppData" / "Roaming")
    return base / APP_DIR_NAME


def _default_local_root() -> Path:
    localappdata = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(localappdata).expanduser() if localappdata else (Path.home() / "AppData" / "Local")
    return base / APP_DIR_NAME


def get_bundle_root() -> Path:
    """Return read-only application/repo root for bundled assets."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass).resolve()
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class TankPilotPaths:
    config_dir: Path
    presets_dir: Path
    config_file: Path
    data_dir: Path
    db_path: Path
    logs_dir: Path
    diagnostics_dir: Path
    updates_dir: Path
    updates_staging_dir: Path
    identity_dir: Path
    device_dpapi_file: Path
    clock_state_dpapi_file: Path

    def ensure_dirs(self) -> TankPilotPaths:
        for directory in (
            self.config_dir,
            self.presets_dir,
            self.data_dir,
            self.logs_dir,
            self.diagnostics_dir,
            self.updates_dir,
            self.updates_staging_dir,
            self.identity_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        return self


def get_paths(ensure_dirs: bool = True) -> TankPilotPaths:
    """Resolve current TankPilot runtime paths dynamically from environment."""
    config_override = _env_path("TANKPILOT_CONFIG_DIR")
    config_dir = config_override if config_override is not None else _default_roaming_root()

    local_root = _default_local_root()
    data_override = _env_path("TANKPILOT_DATA_DIR")
    if data_override is not None:
        data_dir = data_override
        logs_dir = _env_path("TANKPILOT_LOGS_DIR") or (data_dir / "logs")
        diagnostics_dir = _env_path("TANKPILOT_DIAGNOSTICS_DIR") or (data_dir / "diagnostics")
        updates_dir = _env_path("TANKPILOT_UPDATES_DIR") or (data_dir / "updates")
    else:
        data_dir = local_root / "data"
        logs_dir = _env_path("TANKPILOT_LOGS_DIR") or (local_root / "logs")
        diagnostics_dir = _env_path("TANKPILOT_DIAGNOSTICS_DIR") or (local_root / "diagnostics")
        updates_dir = _env_path("TANKPILOT_UPDATES_DIR") or (local_root / "updates")

    identity_override = _env_path("TANKPILOT_IDENTITY_DIR")
    identity_dir = identity_override if identity_override is not None else (local_root / "identity")

    paths = TankPilotPaths(
        config_dir=config_dir,
        presets_dir=config_dir / "presets",
        config_file=config_dir / "config.json",
        data_dir=data_dir,
        db_path=data_dir / "tankpilot.db",
        logs_dir=logs_dir,
        diagnostics_dir=diagnostics_dir,
        updates_dir=updates_dir,
        updates_staging_dir=updates_dir / "staging",
        identity_dir=identity_dir,
        device_dpapi_file=identity_dir / "device.dpapi",
        clock_state_dpapi_file=identity_dir / "clock_state.dpapi",
    )
    if ensure_dirs:
        paths.ensure_dirs()
    return paths


def get_config_dir(ensure: bool = True) -> Path:
    return get_paths(ensure_dirs=ensure).config_dir


def get_data_dir(ensure: bool = True) -> Path:
    return get_paths(ensure_dirs=ensure).data_dir


def get_identity_dir(ensure: bool = True) -> Path:
    return get_paths(ensure_dirs=ensure).identity_dir


def get_logs_dir(ensure: bool = True) -> Path:
    return get_paths(ensure_dirs=ensure).logs_dir


def get_diagnostics_dir(ensure: bool = True) -> Path:
    return get_paths(ensure_dirs=ensure).diagnostics_dir


def get_updates_dir(ensure: bool = True) -> Path:
    return get_paths(ensure_dirs=ensure).updates_dir


def get_db_path(ensure: bool = True) -> Path:
    return get_paths(ensure_dirs=ensure).db_path


__all__ = [
    "APP_DIR_NAME",
    "TankPilotPaths",
    "get_bundle_root",
    "get_paths",
    "get_config_dir",
    "get_data_dir",
    "get_identity_dir",
    "get_logs_dir",
    "get_diagnostics_dir",
    "get_updates_dir",
    "get_db_path",
]
