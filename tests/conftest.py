"""Shared pytest fixtures for TankPilot.

Ensures all tests are strictly isolated from real %APPDATA% / %LOCALAPPDATA%
directories and provides a clean Qt QApplication fixture for widget tests.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator

import pytest


@pytest.fixture(autouse=True)
def isolated_tankpilot_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Redirect TankPilot config/data/identity directories into tmp_path."""
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    identity_dir = tmp_path / "identity"
    for directory in (config_dir, data_dir, identity_dir):
        directory.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("TANKPILOT_ENV", "dev")
    monkeypatch.setenv("TANKPILOT_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("TANKPILOT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("TANKPILOT_IDENTITY_DIR", str(identity_dir))
    monkeypatch.delenv("TANKPILOT_ALLOW_TEST_BYPASS", raising=False)

    return {
        "config_dir": config_dir,
        "data_dir": data_dir,
        "identity_dir": identity_dir,
    }


@pytest.fixture(scope="session")
def qapp() -> Iterator[object]:
    """Provide a single QApplication instance (offscreen by default if unset)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app
