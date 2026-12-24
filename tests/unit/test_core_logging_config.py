"""Unit tests for paths, typed config, and secret-redacting rotating logging."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from tankpilot.core.config import (
    AppConfig,
    CustomStep,
    PresetConfig,
    ScheduledStartConfig,
    StopCondition,
    StopConditionsConfig,
    TaskConfig,
    delete_preset,
    list_presets,
    load_app_config,
    load_preset,
    save_app_config,
    save_preset,
)
from tankpilot.core.crypto import generate_activation_code
from tankpilot.core.logging_setup import (
    get_active_log_file,
    get_ring_buffer,
    redact_text,
    setup_logging,
    shutdown_logging,
)
from tankpilot.core.paths import get_paths


def test_paths_env_override_and_defaults(
    isolated_tankpilot_env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = get_paths()
    assert paths.config_dir == isolated_tankpilot_env["config_dir"]
    assert paths.data_dir == isolated_tankpilot_env["data_dir"]
    assert paths.identity_dir == isolated_tankpilot_env["identity_dir"]
    assert paths.db_path == isolated_tankpilot_env["data_dir"] / "tankpilot.db"
    assert paths.logs_dir == isolated_tankpilot_env["data_dir"] / "logs"

    monkeypatch.delenv("TANKPILOT_CONFIG_DIR", raising=False)
    monkeypatch.delenv("TANKPILOT_DATA_DIR", raising=False)
    monkeypatch.delenv("TANKPILOT_IDENTITY_DIR", raising=False)
    monkeypatch.setenv("APPDATA", r"C:\Users\TestUser\AppData\Roaming")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\TestUser\AppData\Local")

    default_paths = get_paths(ensure_dirs=False)
    assert str(default_paths.config_dir).endswith(r"AppData\Roaming\TankPilot")
    assert str(default_paths.db_path).endswith(r"AppData\Local\TankPilot\data\tankpilot.db")
    assert str(default_paths.device_dpapi_file).endswith(r"AppData\Local\TankPilot\identity\device.dpapi")


def test_app_config_task_config_and_presets_roundtrip() -> None:
    cfg = AppConfig(
        theme="light",
        capture_backend="wgc",
        fps_idle=1.5,
        fps_active=20.0,
        fps_low_resource=4.0,
        low_resource_mode=True,
        diagnostic_screenshot_enabled=False,
        diagnostic_quota_mb=128,
        update_channel="beta",
        source_mode="real",
    )
    saved = save_app_config(cfg)
    assert saved.exists()
    loaded = load_app_config()
    assert loaded == cfg

    task = TaskConfig(
        mode="custom",
        source_mode="mock",
        stop_conditions=StopConditionsConfig(
            operator="ALL",
            conditions=[
                StopCondition(type="duration_seconds", value=600),
                StopCondition(type="max_battles", value=5),
                StopCondition(type="end_time_hhmm", value="23:30"),
            ],
        ),
        scheduled_start=ScheduledStartConfig(enabled=True, target_time_hhmm="09:15"),
        close_game_on_finish=True,
        steps=[
            CustomStep(action="wait_scene", target="LOBBY", timeout_ms=3000),
            CustomStep(action="click_roi", target=[0.4, 0.5, 0.6, 0.7], timeout_ms=1000),
            CustomStep(action="press_key", target="SPACE", timeout_ms=500),
            CustomStep(action="sleep_ms", target="250", timeout_ms=500),
        ],
    )
    preset = PresetConfig(name="日常刷金币", description="夜间挂机", task=task)
    save_preset(preset)
    loaded_preset = load_preset("日常刷金币")
    assert loaded_preset.name == "日常刷金币"
    assert loaded_preset.task == task
    assert len(list_presets()) == 1
    assert delete_preset("日常刷金币") is True
    assert list_presets() == []

    with pytest.raises(ValueError):
        AppConfig(theme="neon").validate()  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ScheduledStartConfig(enabled=True, target_time_hhmm="25:99").validate()
    with pytest.raises(ValueError):
        CustomStep(action="click_roi", target=[0.1, 0.2]).validate()


def test_logging_redaction_ring_buffer_and_rotation(isolated_tankpilot_env: dict[str, Path]) -> None:
    logger = setup_logging(level="DEBUG", max_bytes=65536, backup_count=2, ring_capacity=50)
    try:
        code = generate_activation_code()
        pem = "-----BEGIN PRIVATE KEY-----\nMC4CAQAwBQYDK2VwBCIEIHFakeKeyMaterial\n-----END PRIVATE KEY-----"
        logger.info("Activating with code=%s and bearer Bearer super_secret_bearer_token_12345", code)
        logger.warning('Admin login password="MyPassword!99" totp_code=654321 csrf_token=csrf_abc123')
        logger.error("Leaked key %s and cookie tp_admin_session=sess_xyz987; private_pkcs8_b64u=MIIEvQIBADAN", pem)

        child = logging.getLogger("tankpilot.licensing")
        try:
            raise RuntimeError(f"boom code={code}")
        except RuntimeError:
            child.exception("Child failure with token Bearer child_bearer_secret_999")

        ring = get_ring_buffer()
        lines = ring.lines()
        joined = "\n".join(lines)
        assert code not in joined
        assert "TP-****" in joined
        assert "super_secret_bearer_token_12345" not in joined
        assert "child_bearer_secret_999" not in joined
        assert "MyPassword!99" not in joined
        assert "654321" not in joined
        assert "csrf_abc123" not in joined
        assert "sess_xyz987" not in joined
        assert "IHFakeKeyMaterial" not in joined
        assert "MIIEvQIBADAN" not in joined

        # Write enough logs to trigger RotatingFileHandler rotation
        for i in range(900):
            logger.info("Rotating filler line %04d padding=%s", i, "A" * 100)

        log_file = get_active_log_file()
        assert log_file is not None and log_file.exists()
        rotated_1 = log_file.with_name("tankpilot.log.1")
        assert rotated_1.exists()

        file_text = log_file.read_text(encoding="utf-8") + rotated_1.read_text(encoding="utf-8")
        assert code not in file_text
        assert "MyPassword!99" not in file_text
        assert "sess_xyz987" not in file_text

        # Direct redact_text smoke check
        assert "TP-****" in redact_text(f"code {code}")
    finally:
        shutdown_logging()
