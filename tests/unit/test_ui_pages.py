"""Comprehensive unit & integration tests for M6B: all 8 PySide6 business pages."""

from __future__ import annotations

import json
import logging
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit

from tankpilot import VERSION_CODE, __version__
from tankpilot.capture.window_finder import WindowInfo
from tankpilot.core.config import (
    AppConfig,
    VALID_STOP_CONDITION_TYPES,
    VALID_TASK_MODES,
)
from tankpilot.core.crypto import (
    generate_ed25519_keypair,
    public_key_to_b64u,
    sha256_hex,
    sign_canonical_json,
)
from tankpilot.core.db import TankPilotDB
from tankpilot.core.license_gate import TestBypassGate, reset_license_gate, set_license_gate
from tankpilot.core.logging_setup import setup_logging, shutdown_logging
from tankpilot.core.paths import get_paths
from tankpilot.licensing.client import LicensingClient
from tankpilot.licensing.device_identity import DeviceIdentity
from tankpilot.licensing.updater import UpdateManager
from tankpilot.licensing.verifier import SignedLicenseGate
from tankpilot.ui.main_window import MainWindow, PAGE_SPECS, _PlaceholderPage
from tankpilot.ui.pages import (
    AboutUpdatePage,
    DashboardPage,
    LicensePage,
    LogsPage,
    RunControlPage,
    SettingsPage,
    StatsPage,
    TasksConfigPage,
)
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets.common import ConfirmDialog


def _pump(qapp: QApplication, duration_s: float = 0.04) -> None:
    deadline = time.monotonic() + duration_s
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)


def _wait_until(qapp: QApplication, pred, timeout_s: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        qapp.processEvents()
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


def _build_controller(
    *,
    app_config: AppConfig | None = None,
    licensing_client: LicensingClient | None = None,
    license_gate: SignedLicenseGate | None = None,
    update_manager: UpdateManager | None = None,
) -> TankPilotController:
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    cfg = app_config or AppConfig(theme="dark", source_mode="mock")
    return TankPilotController(
        paths=paths,
        db=db,
        app_config=cfg,
        licensing_client=licensing_client,
        license_gate=license_gate,
        update_manager=update_manager,
    )


def test_mainwindow_mounts_all_8_real_pages_zero_placeholders(qapp: QApplication, monkeypatch) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    ctrl = _build_controller()
    try:
        win = MainWindow(ctrl)
        win.show()
        _pump(qapp)

        win.capture_btn.click()
        tool = win.capture_window
        assert tool.isVisible() and tool.parent() is win
        win.capture_btn.click()
        assert win.capture_window is tool
        tool.close()
        win.capture_btn.click()
        assert win.capture_window.isVisible() and win.capture_window is not tool
        win.capture_window.close()

        expected_classes = {
            "dashboard": DashboardPage,
            "tasks_config": TasksConfigPage,
            "run_control": RunControlPage,
            "stats": StatsPage,
            "logs": LogsPage,
            "license": LicensePage,
            "settings": SettingsPage,
            "about_update": AboutUpdatePage,
        }
        assert len(PAGE_SPECS) == 8
        assert win.page_stack.count() == 8
        for idx, spec in enumerate(PAGE_SPECS):
            page = win.get_page(spec.key)
            assert page is not None
            assert not isinstance(page, _PlaceholderPage)
            assert isinstance(page, expected_classes[spec.key])
            win.select_page(idx)
            assert win.page_stack.currentWidget() is page

        # Theme toggle updates MainWindow and StatsPage chart theme
        ctrl.toggle_theme()
        _pump(qapp)
        stats_page = win.get_page("stats")
        assert isinstance(stats_page, StatsPage)
        assert stats_page.chart._theme_mode == "light"
        ctrl.toggle_theme()
        _pump(qapp)
        assert stats_page.chart._theme_mode == "dark"

        win.close()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_dashboard_and_stats_honest_empty_and_real_sqlite_data(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    ctrl = _build_controller()
    try:
        dash = DashboardPage(ctrl)
        stats = StatsPage(ctrl)

        # Empty SQLite MUST display "暂无数据" (never fake numbers) and disable start when unlicensed
        assert dash.duration_card.value_label.text() == "暂无数据"
        assert dash.battles_card.value_label.text() == "暂无数据"
        assert dash.yield_card.value_label.text() == "暂无数据"
        assert dash.sessions_empty.isVisible() or not dash.sessions_table.isVisibleTo(dash)
        assert not dash.start_pause_btn.isEnabled()
        assert "未激活" in dash.start_pause_btn.toolTip() or "授权" in dash.start_pause_btn.toolTip()

        assert stats.gold_hour_card.value_label.text() == "暂无数据"
        assert stats.exp_hour_card.value_label.text() == "暂无数据"
        assert stats.battles_card.value_label.text() == "暂无数据"
        assert stats.chart._series == []

        # Populate real SQLite sessions & battles (both mock and real)
        s1 = ctrl.db.create_run_session(mode="gold_target", source_mode="mock", preset_name="p1")
        ctrl.db.record_battle(
            s1.session_uuid,
            started_at="2026-12-24T09:00:00Z",
            ended_at="2026-12-24T09:05:00Z",
            duration_seconds=300.0,
            result="win",
            gold_delta=600,
            exp_delta=1200,
            source_mode="mock",
            confidence=0.95,
            stat_date="2026-12-24",
        )
        ctrl.db.update_run_session(s1.session_uuid, status="completed", ended_at="2026-12-24T09:05:00Z")

        s2 = ctrl.db.create_run_session(mode="comprehensive", source_mode="real", preset_name="p2")
        ctrl.db.record_battle(
            s2.session_uuid,
            started_at="2026-12-24T10:00:00Z",
            ended_at="2026-12-24T10:05:00Z",
            duration_seconds=300.0,
            result="loss",
            gold_delta=200,
            exp_delta=500,
            source_mode="real",
            confidence=0.91,
            stat_date="2026-12-24",
        )
        ctrl.db.update_run_session(s2.session_uuid, status="completed", ended_at="2026-12-24T10:05:00Z")

        dash.refresh()
        assert dash.battles_card.value_label.text() == "2 场"
        assert "+800 / +1700" in dash.yield_card.value_label.text()
        assert dash.sessions_table.rowCount() == 2
        src_col_vals = {dash.sessions_table.item(r, 2).text() for r in range(2)}
        assert src_col_vals == {"[MOCK]", "[REAL]"}

        stats.refresh()
        assert stats.battles_card.value_label.text() == "2 场"
        assert len(stats.chart._series) == 2
        assert stats.breakdown_table.rowCount() == 2
        assert stats.battles_table.rowCount() == 2

        # Filter by source_mode = real and granularity = monthly
        idx_src = stats.source_combo.findData("real")
        stats.source_combo.setCurrentIndex(idx_src)
        idx_gran = stats.granularity_combo.findData("monthly")
        stats.granularity_combo.setCurrentIndex(idx_gran)
        _pump(qapp)
        assert stats.battles_card.value_label.text() == "1 场"
        assert stats.battles_table.rowCount() == 1
        assert stats.battles_table.item(0, 1).text() == "[REAL]"

        # CSV export bindings via QFileDialog monkeypatch
        sess_csv = tmp_path / "sessions.csv"
        daily_csv = tmp_path / "daily.csv"
        monkeypatch.setattr(QFileDialogMock := __import__("PySide6.QtWidgets", fromlist=["QFileDialog"]).QFileDialog, "getSaveFileName", lambda *a, **kw: (str(sess_csv), "CSV"))
        stats.export_sessions_btn.click()
        assert sess_csv.is_file()
        assert "[REAL]" in sess_csv.read_text(encoding="utf-8-sig") or "real" in sess_csv.read_text(encoding="utf-8-sig")

        monkeypatch.setattr(QFileDialogMock, "getSaveFileName", lambda *a, **kw: (str(daily_csv), "CSV"))
        stats.export_daily_btn.click()
        assert daily_csv.is_file()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_tasks_config_all_5_modes_6_stop_conditions_custom_steps_presets_and_templates(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    ctrl = _build_controller()
    try:
        page = TasksConfigPage(ctrl)

        # Verify all 5 modes present
        mode_keys = [page.mode_combo.itemData(i) for i in range(page.mode_combo.count())]
        assert tuple(mode_keys) == VALID_TASK_MODES

        # Verify all 6 stop condition types present
        stop_keys = [page.stop_type_combo.itemData(i) for i in range(page.stop_type_combo.count())]
        assert tuple(stop_keys) == VALID_STOP_CONDITION_TYPES

        # Verify session-only & WM_CLOSE notices
        page_text = " ".join(lbl.text() for lbl in page.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel))
        assert "仅本次运行有效，不创建开机自启或后台服务" in page_text
        assert "WM_CLOSE" in page_text

        # Configure ALL 6 stop conditions with ALL operator
        op_idx = page.stop_operator_combo.findData("ALL")
        page.stop_operator_combo.setCurrentIndex(op_idx)
        test_vals = {
            "duration_seconds": "1800",
            "max_battles": "10",
            "gold_delta": "2500",
            "exp_delta": "6000",
            "tasks_completed": "3",
            "end_time_hhmm": "23:45",
        }
        for ctype, val in test_vals.items():
            page.stop_type_combo.setCurrentIndex(page.stop_type_combo.findData(ctype))
            page.stop_value_edit.setText(val)
            page.add_stop_cond_btn.click()
        assert page.stop_cond_list.count() == 6

        # Switch to custom mode and add all 4 step types + reorder/remove
        page.mode_combo.setCurrentIndex(page.mode_combo.findData("custom"))
        assert page.mode_stack.currentIndex() == page.mode_combo.findData("custom")

        page.step_action_combo.setCurrentIndex(page.step_action_combo.findData("wait_scene"))
        page.step_target_edit.setText("LOBBY")
        page.add_step_btn.click()

        page.step_action_combo.setCurrentIndex(page.step_action_combo.findData("click_roi"))
        for sp, v in zip(page.roi_spins, (0.4, 0.7, 0.6, 0.8)):
            sp.setValue(v)
        page.add_step_btn.click()

        page.step_action_combo.setCurrentIndex(page.step_action_combo.findData("press_key"))
        page.step_target_edit.setText("SPACE")
        page.add_step_btn.click()

        page.step_action_combo.setCurrentIndex(page.step_action_combo.findData("sleep_ms"))
        page.step_target_edit.setText("300")
        page.add_step_btn.click()

        assert page.steps_table.rowCount() == 4
        page.steps_table.selectRow(3)
        page.move_up_btn.click()
        assert page.steps_table.item(2, 1).text() == "sleep_ms"

        # Enable scheduled start & WM_CLOSE
        page.sched_enabled_chk.setChecked(True)
        page.sched_time_edit.setText("22:30")
        page.close_game_chk.setChecked(True)

        # Apply config & verify controller.task_config
        page.apply_config_btn.click()
        cfg = ctrl.get_task_config()
        assert cfg.mode == "custom"
        assert cfg.stop_conditions.operator == "ALL"
        assert len(cfg.stop_conditions.conditions) == 6
        assert len(cfg.steps) == 4
        assert cfg.scheduled_start.enabled is True
        assert cfg.scheduled_start.target_time_hhmm == "22:30"
        assert cfg.close_game_on_finish is True

        # Save, load & delete preset (ConfirmDialog.ask required for delete!)
        page.preset_name_edit.setText("custom_night")
        page.save_preset_btn.click()
        assert any(p.name == "custom_night" for p in ctrl.list_presets())

        # Cancel delete keeps preset
        monkeypatch.setattr(ConfirmDialog, "ask", classmethod(lambda cls, *a, **kw: False))
        page.delete_preset_btn.click()
        assert any(p.name == "custom_night" for p in ctrl.list_presets())

        # Confirm delete removes preset
        called_danger: list[bool] = []

        def _confirm_yes(cls, *args, **kwargs):
            called_danger.append(bool(kwargs.get("danger", False)))
            return True

        monkeypatch.setattr(ConfirmDialog, "ask", classmethod(_confirm_yes))
        page.delete_preset_btn.click()
        assert called_danger == [True]
        assert not any(p.name == "custom_night" for p in ctrl.list_presets())

        # Switch template source mode mock -> real (without real manifest.json shows clear notice & stays safe)
        page.source_mode_combo.setCurrentIndex(page.source_mode_combo.findData("real"))
        _pump(qapp)
        assert "CAPTURE_CHECKLIST.md" in page.template_notice_label.text()
        assert ctrl.get_source_mode() == "mock"
        page.reload_templates_btn.click()
        assert ctrl.get_source_mode() == "mock"
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_run_control_window_picker_controls_and_diagnostics(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    ctrl = _build_controller()
    try:
        page = RunControlPage(ctrl)
        assert not page.start_btn.isEnabled()
        assert "授权" in page.start_btn.toolTip()
        assert not page.pause_resume_btn.isEnabled()
        assert not page.stop_btn.isEnabled()
        assert page.emergency_stop_btn.isEnabled()
        assert "不可用" in page.telemetry_label.text()

        # Enable TestBypassGate -> start_btn becomes enabled
        monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
        set_license_gate(TestBypassGate())
        ctrl.license_changed.emit(ctrl.get_license_status())
        _pump(qapp)
        assert page.start_btn.isEnabled()

        # Auto-find window binding
        fake_win = WindowInfo(
            hwnd=123456,
            title="TankPilot Mock Game",
            class_name="QtWindow",
            process_id=9999,
            process_name="python.exe",
            exe_path="python.exe",
            exists=True,
            visible=True,
            minimized=False,
            is_foreground=True,
            client_width=1920,
            client_height=1080,
            client_left=0,
            client_top=0,
            window_rect=(0, 0, 1920, 1080),
            extended_bounds=(0, 0, 1920, 1080),
            is_borderless=False,
            dpi=120,
            scaling=1.25,
            uipi_accessible=True,
            uipi_error="",
        )
        monkeypatch.setattr(ctrl, "auto_find_game_window", lambda: fake_win)
        page.auto_find_btn.click()
        _pump(qapp)
        assert "123456" in page.hwnd_label.text()
        assert "1920x1080" in page.res_label.text()
        assert "125%" in page.dpi_label.text()

        # Low resource toggle
        page.low_resource_chk.setChecked(True)
        assert ctrl.app_config.low_resource_mode is True

        # Diagnostic records table updates
        ctrl.db.add_diagnostic_record(
            session_uuid=None,
            error_code="POPUP_UNKNOWN",
            message="未识别弹窗暂停",
            screenshot_path=None,
            size_bytes=0,
        )
        page.refresh()
        assert page.diag_table.rowCount() == 1
        assert page.diag_table.item(0, 1).text() == "POPUP_UNKNOWN"
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_logs_page_streaming_filtering_and_redacted_zip(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    paths = get_paths(ensure_dirs=True)
    setup_logging(level="INFO", log_dir=paths.logs_dir)
    ctrl = _build_controller()
    ctrl.start_runtime_services()
    try:
        page = LogsPage(ctrl)
        tp_logger = logging.getLogger("tankpilot.test_ui_logs")
        tp_logger.info("激活码 TP-SECRET1-23456 已脱敏测试")
        tp_logger.warning("警告事件: 网络重试中")
        tp_logger.error("错误事件: 匹配超时")

        assert _wait_until(
            qapp,
            lambda: "匹配超时" in page.log_viewer.toPlainText(),
        )
        txt = page.log_viewer.toPlainText()
        assert "TP-SECRET1-23456" not in txt
        assert "TP-****" in txt

        # Filter by ERROR level
        page.level_combo.setCurrentIndex(page.level_combo.findData("ERROR"))
        _pump(qapp)
        err_txt = page.log_viewer.toPlainText()
        assert "匹配超时" in err_txt
        assert "网络重试中" not in err_txt

        # Filter by keyword
        page.level_combo.setCurrentIndex(page.level_combo.findData("ALL"))
        page.search_edit.setText("网络重试")
        _pump(qapp)
        assert "网络重试" in page.log_viewer.toPlainText()
        assert "匹配超时" not in page.log_viewer.toPlainText()

        # Export diagnostics ZIP
        zip_path = tmp_path / "ui_diag.zip"
        from PySide6.QtWidgets import QFileDialog
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(zip_path), "ZIP"))
        page.export_zip_btn.click()
        assert zip_path.is_file()
        with zipfile.ZipFile(zip_path, "r") as zf:
            content = zf.read("logs/ring_buffer.log").decode("utf-8")
            assert "TP-SECRET1-23456" not in content

        # Clear display buffer
        page.clear_btn.click()
        assert page.log_viewer.toPlainText() == ""
    finally:
        ctrl.shutdown()
        shutdown_logging()
        reset_license_gate()


def test_license_page_activation_and_heartbeat_nonblocking(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    paths = get_paths(ensure_dirs=True)
    setup_logging(level="INFO", log_dir=paths.logs_dir)
    db = TankPilotDB(paths.db_path)
    identity = DeviceIdentity.load_or_create(paths.device_dpapi_file)
    lic_priv, lic_pub = generate_ed25519_keypair()
    lic_pub_b64 = public_key_to_b64u(lic_pub)
    gate = SignedLicenseGate(
        identity=identity,
        db=db,
        license_public_key_b64=lic_pub_b64,
        clock_state_path=paths.clock_state_dpapi_file,
        register=True,
    )

    now_dt = datetime.now(timezone.utc)
    payload = {
        "schema_version": 1,
        "env": "dev",
        "license_id": "lic-ui-001",
        "device_id": identity.device_id,
        "device_public_key_sha256": identity.public_key_sha256,
        "license_type": "month",
        "issued_at": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "server_time": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (now_dt + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "offline_grace_until": (now_dt + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "license_version": 1,
        "status": "active",
    }
    credential = {"payload": payload, "signature_b64": sign_canonical_json(lic_priv, payload)}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in ("/api/v1/client/activate", "/api/v1/client/heartbeat"):
            return httpx.Response(200, json={"credential": credential})
        return httpx.Response(404, json={"code": "NOT_FOUND"})

    client = LicensingClient(
        "https://lic.tankpilot.local",
        identity,
        verifier=gate,
        db=db,
        transport=httpx.MockTransport(handler),
    )
    ctrl = TankPilotController(
        paths=paths,
        db=db,
        identity=identity,
        license_gate=gate,
        licensing_client=client,
    )

    try:
        page = LicensePage(ctrl)
        assert "未激活" in page.status_badge.text()
        assert page.license_id_label.text() == "暂无数据"
        assert not page.refresh_btn.isEnabled()
        assert page.device_id_label.text() == identity.device_id

        secret_code = "TP-ABCDE-FGHIJ-KLMNO-PQRST-UVWXY-Z12"
        page.code_edit.setText(secret_code)
        page.activate_btn.click()

        assert _wait_until(qapp, lambda: "已授权" in page.status_badge.text())
        assert page.license_id_label.text() == "lic-ui-001"
        assert page.code_edit.text() == ""
        assert page.refresh_btn.isEnabled()

        # Heartbeat refresh works non-blockingly
        page.refresh_btn.click()
        assert _wait_until(qapp, lambda: "同步" in page.op_status_label.text())

        # Plaintext activation code must never appear in logs
        log_text = "\n".join(e.formatted for e in ctrl.get_log_entries())
        assert secret_code not in log_text
    finally:
        ctrl.shutdown()
        shutdown_logging()
        reset_license_gate()


def test_settings_and_about_update_pages(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    identity = DeviceIdentity.load_or_create(paths.device_dpapi_file)

    upd_priv, upd_pub = generate_ed25519_keypair()
    upd_pub_b64 = public_key_to_b64u(upd_pub)

    # Create a real zip package for update staging verification
    pkg_zip = tmp_path / "TankPilot-next.zip"
    with zipfile.ZipFile(pkg_zip, "w") as zf:
        zf.writestr("TankPilot/version.txt", "0.2.0")
    zip_bytes = pkg_zip.read_bytes()
    zip_sha = sha256_hex(zip_bytes)

    upd_payload = {
        "schema_version": 1,
        "channel": "stable",
        "version": "0.2.0",
        "version_code": VERSION_CODE + 10,
        "min_supported_version_code": 1,
        "download_url": "https://updates.tankpilot.local/TankPilot-next.zip",
        "sha256": zip_sha,
        "size_bytes": len(zip_bytes),
        "changelog_md": "- 安全更新测试\n<script>alert(1)</script>",
        "published_at": "2026-12-24T12:00:00Z",
    }
    upd_manifest = {
        "payload": upd_payload,
        "signature_b64": sign_canonical_json(upd_priv, upd_payload),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/client/updates/manifest":
            return httpx.Response(200, json=upd_manifest)
        if request.url.path == "/TankPilot-next.zip":
            return httpx.Response(200, content=zip_bytes)
        return httpx.Response(404, json={"code": "NOT_FOUND"})

    transport = httpx.MockTransport(handler)
    client = LicensingClient("https://updates.tankpilot.local", identity, db=db, transport=transport)
    upd_mgr = UpdateManager(
        update_public_key_b64=upd_pub_b64,
        current_version_code=VERSION_CODE,
        current_version=__version__,
        channel="stable",
        updates_dir=paths.updates_dir,
        transport=transport,
    )
    ctrl = TankPilotController(
        paths=paths,
        db=db,
        identity=identity,
        licensing_client=client,
        update_manager=upd_mgr,
    )

    try:
        # 1. SettingsPage save & reset
        settings_page = SettingsPage(ctrl)
        settings_page.theme_combo.setCurrentIndex(settings_page.theme_combo.findData("light"))
        settings_page.fps_active_spin.setValue(24.0)
        settings_page.diag_quota_spin.setValue(512)
        settings_page.save_btn.click()
        assert ctrl.app_config.theme == "light"
        assert ctrl.app_config.fps_active == 24.0
        assert ctrl.app_config.diagnostic_quota_mb == 512

        monkeypatch.setattr(ConfirmDialog, "ask", classmethod(lambda cls, *a, **kw: True))
        settings_page.reset_btn.click()
        assert ctrl.app_config.theme == "dark"
        assert ctrl.app_config.diagnostic_quota_mb == 256

        # 2. AboutUpdatePage info + SmartScreen + EULA modal + update flow
        about_page = AboutUpdatePage(ctrl)
        assert __version__ in about_page.version_label.text()
        assert "SmartScreen" in about_page.smartscreen_label.text()
        assert "CAPTURE_CHECKLIST.md" in about_page.checklist_label.text()
        assert not about_page.download_update_btn.isEnabled()
        assert not about_page.install_update_btn.isEnabled()

        # Check updates
        about_page.check_update_btn.click()
        assert _wait_until(qapp, lambda: about_page.download_update_btn.isEnabled())
        assert "0.2.0" in about_page.update_detail_label.text()
        assert "<script>alert(1)</script>" in about_page.changelog_edit.toPlainText()

        # Download & stage update
        about_page.download_update_btn.click()
        assert _wait_until(qapp, lambda: about_page.install_update_btn.isEnabled())

        # Install requires ConfirmDialog(danger=True) and runs real ctrl.apply_staged_update -> quit_requested
        mgr_calls: list[bool] = []
        quit_signals: list[bool] = []
        ctrl.quit_requested.connect(lambda: quit_signals.append(True))

        def _fake_mgr_apply(staged, *, install_dir, target_exe, user_confirmed=False, **kwargs):
            mgr_calls.append(bool(user_confirmed))
            return None

        monkeypatch.setattr(upd_mgr, "apply_staged_update", _fake_mgr_apply)

        # Cancel dialog -> must NOT install or emit quit_requested
        monkeypatch.setattr(ConfirmDialog, "ask", classmethod(lambda cls, *a, **kw: False))
        about_page.install_update_btn.click()
        _pump(qapp)
        assert mgr_calls == []
        assert quit_signals == []
        assert about_page.install_update_btn.isEnabled()

        # Full terms modal uses read-only QPlainTextEdit (check BEFORE quit_requested shutdown)
        seen_plain_text: list[str] = []

        def _fake_exec(self_dlg: QDialog) -> int:
            edits = self_dlg.findChildren(QPlainTextEdit)
            assert len(edits) == 1
            assert edits[0].isReadOnly()
            seen_plain_text.append(edits[0].toPlainText())
            return int(QDialog.DialogCode.Accepted)

        monkeypatch.setattr(QDialog, "exec", _fake_exec)
        about_page.view_terms_btn.click()
        assert len(seen_plain_text) == 1 and "免责" in seen_plain_text[0]

        # Confirm dialog -> runs real ctrl.apply_staged_update -> UpdateManager.apply_staged_update(..., user_confirmed=True) -> quit_requested
        danger_flags: list[bool] = []

        def _confirm_install(cls, *a, **kw):
            danger_flags.append(bool(kw.get("danger", False)))
            return True

        monkeypatch.setattr(ConfirmDialog, "ask", classmethod(_confirm_install))
        about_page.install_update_btn.click()
        assert danger_flags == [True]
        assert mgr_calls == [True]
        assert not about_page.install_update_btn.isEnabled()
        assert _wait_until(qapp, lambda: len(quit_signals) == 1)
        assert ctrl._is_shutting_down is True
    finally:
        ctrl.shutdown()
        reset_license_gate()
