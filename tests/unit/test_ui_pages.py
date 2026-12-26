"""Comprehensive unit & integration tests for M6B: all 8 PySide6 business pages."""

from __future__ import annotations

import json
import logging
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPlainTextEdit, QTabWidget

from tankpilot import VERSION_CODE, __version__
from tankpilot.capture.window_finder import WindowInfo
from tankpilot.core.config import (
    AppConfig,
    TaskConfig,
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
from tankpilot.core.license_gate import (
    LicenseCheckError,
    TestBypassGate,
    reset_license_gate,
    set_license_gate,
)
from tankpilot.core.logging_setup import setup_logging, shutdown_logging
from tankpilot.core.paths import get_bundle_root, get_paths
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


def _make_window_info(hwnd: int = 778899, *, exists: bool = True, uipi: bool = True) -> WindowInfo:
    return WindowInfo(
        hwnd=hwnd,
        title="TankPilot Mock Game",
        class_name="QtWindow",
        process_id=4321,
        process_name="python.exe",
        exe_path="python.exe",
        exists=exists,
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
        dpi=96,
        scaling=1.0,
        uipi_accessible=uipi,
        uipi_error="" if uipi else "UIPI blocked",
    )


def test_dashboard_inline_quick_activation_double_submit_and_secret_redaction(
    qapp: QApplication, monkeypatch, caplog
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
        "license_id": "lic-dash-001",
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

    request_entered = threading.Event()
    release_request = threading.Event()
    activate_calls: list[str] = []
    next_mode = {"fail": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/client/activate":
            activate_calls.append(request.url.path)
            request_entered.set()
            release_request.wait(timeout=2.0)
            if next_mode["fail"]:
                return httpx.Response(
                    400,
                    json={"code": "INVALID_CODE", "message": "无效激活码"},
                )
            return httpx.Response(200, json={"credential": credential})
        return httpx.Response(404, json={"code": "NOT_FOUND"})

    client = LicensingClient(
        "https://dash.tankpilot.local",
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
        dash = DashboardPage(ctrl)
        dash.show()
        _pump(qapp)

        # Telemetry section collapsed by default while 4 core KPIs remain visible
        assert dash.telemetry_section.is_expanded() is False
        assert dash.telemetry_section.content_widget.isVisibleTo(dash) is False
        for kpi in (dash.state_card, dash.duration_card, dash.battles_card, dash.yield_card):
            assert kpi.isVisibleTo(dash) is True

        # Unlicensed: quick_activate_bar visible in password mode, start disabled
        assert dash.quick_activate_bar.isVisibleTo(dash) is True
        assert dash.quick_code_edit.echoMode() == QLineEdit.EchoMode.Password
        assert dash.start_pause_btn.isEnabled() is False

        dash.toggle_code_vis_btn.click()
        assert dash.quick_code_edit.echoMode() == QLineEdit.EchoMode.Normal
        dash.toggle_code_vis_btn.click()
        assert dash.quick_code_edit.echoMode() == QLineEdit.EchoMode.Password

        toast_messages: list[str] = []
        ctrl.toast_requested.connect(lambda m, _lvl: toast_messages.append(m))

        # 1. Submit failing code: prevents double-submit while in-flight, preserves input on failure
        bad_code = "TP-BAD12-34567-89012-34567-89012-345"
        dash.quick_code_edit.setText(bad_code)
        dash.quick_activate_btn.click()

        assert request_entered.wait(timeout=2.0)
        assert dash.quick_activate_btn.isEnabled() is False
        assert dash._activating_in_flight is True
        # Second click while in-flight must be ignored
        dash.quick_activate_btn.click()
        assert len(activate_calls) == 1

        release_request.set()
        assert _wait_until(qapp, lambda: not dash._activating_in_flight)
        assert dash.quick_activate_btn.isEnabled() is True
        assert dash.quick_code_edit.text() == bad_code
        assert dash.quick_activate_bar.isVisibleTo(dash) is True
        assert dash.start_pause_btn.isEnabled() is False

        # 2. Submit valid code: clears input ONLY on success, hides bar, enables start, zero plaintext leak
        next_mode["fail"] = False
        request_entered.clear()
        secret_code = "TP-VALID-99887-76655-44332-21100-XYZ"
        caplog.clear()
        dash.quick_code_edit.setText(secret_code)
        dash.quick_activate_btn.click()

        assert _wait_until(qapp, lambda: dash.start_pause_btn.isEnabled())
        assert dash.quick_code_edit.text() == ""
        assert dash.quick_activate_bar.isVisibleTo(dash) is False

        log_text = "\n".join(e.formatted for e in ctrl.get_log_entries())
        assert secret_code not in log_text
        assert bad_code not in log_text
        assert secret_code not in caplog.text
        assert all(secret_code not in m for m in toast_messages)
        assert all(bad_code not in m for m in toast_messages)

        dash.close()
    finally:
        ctrl.shutdown()
        shutdown_logging()
        reset_license_gate()


def test_dashboard_window_autofind_sync_stale_cleanup_and_soft_guidance(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    reset_license_gate()
    ctrl = _build_controller()
    set_license_gate(TestBypassGate())

    try:
        win = MainWindow(ctrl)
        win.show()
        _pump(qapp)

        dash = win.get_page("dashboard")
        run_ctrl = win.get_page("run_control")
        assert isinstance(dash, DashboardPage)
        assert isinstance(run_ctrl, RunControlPage)

        # Soft guidance when hwnd == 0: window_ok is False, can_start stays True
        readiness0 = ctrl.get_readiness_summary()
        assert readiness0["window_ok"] is False
        assert readiness0["can_start"] is True
        assert dash.start_pause_btn.isEnabled() is True

        # Auto-find binds window and syncs RunControlPage combo
        fake_win = _make_window_info(778899, exists=True, uipi=True)
        monkeypatch.setattr("tankpilot.ui.viewmodels.find_game_window", lambda **kw: fake_win)
        monkeypatch.setattr(ctrl, "_inspect_window", lambda hwnd: fake_win if hwnd == 778899 else None)

        dash.auto_find_window_btn.click()
        _pump(qapp)
        assert ctrl.get_selected_hwnd() == 778899
        assert dash.win_step_badge.text() == "已绑定"
        assert run_ctrl.window_combo.currentData() == 778899

        # Stale/closed HWND is cleaned up by get_readiness_summary while keeping can_start True
        monkeypatch.setattr(ctrl, "_inspect_window", lambda hwnd: None)
        readiness1 = ctrl.get_readiness_summary()
        assert readiness1["window_ok"] is False
        assert readiness1["can_start"] is True
        assert ctrl.get_selected_hwnd() == 0
        assert 778899 not in {w.hwnd for w in ctrl.get_cached_windows()}

        win.close()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_dashboard_quick_mode_stop_persistence_running_guard_custom_and_real_capture(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    reset_license_gate()
    ctrl = _build_controller()
    set_license_gate(TestBypassGate())

    try:
        win = MainWindow(ctrl)
        win.show()
        _pump(qapp)

        dash = win.get_page("dashboard")
        assert isinstance(dash, DashboardPage)

        # Quick mode & stop target switching updates task_config and persists to disk
        dash.quick_mode_combo.setCurrentIndex(dash.quick_mode_combo.findData("gold_target"))
        dash.quick_stop_combo.setCurrentIndex(dash.quick_stop_combo.findData("bat_10"))
        _pump(qapp)

        cfg = ctrl.get_task_config()
        assert cfg.mode == "gold_target"
        assert any(c.type == "max_battles" and c.value == 10 for c in cfg.stop_conditions.conditions)

        # Freshly reconstructed TankPilotController restores persisted preset
        fresh_paths = get_paths(ensure_dirs=True)
        fresh_ctrl = TankPilotController(paths=fresh_paths, db=TankPilotDB(fresh_paths.db_path))
        try:
            restored = fresh_ctrl.get_task_config()
            assert restored.mode == "gold_target"
            assert any(c.type == "max_battles" and c.value == 10 for c in restored.stop_conditions.conditions)
        finally:
            fresh_ctrl.shutdown()
            set_license_gate(TestBypassGate())

        # Rejects switching while is_running() is True
        with monkeypatch.context() as mp:
            mp.setattr(ctrl, "is_running", lambda: True)
            ok_running, msg_running = ctrl.quick_apply_mode_and_stop("exp_target", max_battles=5)
            assert ok_running is False
            assert "运行中" in msg_running
            assert ctrl.get_task_config().mode == "gold_target"

        # Switching to custom mode with 0 steps blocks start & guides to tasks_config
        dash.quick_mode_combo.setCurrentIndex(dash.quick_mode_combo.findData("custom"))
        _pump(qapp)
        assert ctrl.get_task_config().mode == "custom"
        assert dash.start_pause_btn.isEnabled() is False
        assert dash.goto_custom_steps_btn.isVisibleTo(win) is True

        dash.goto_custom_steps_btn.click()
        _pump(qapp)
        assert win.page_stack.currentWidget() is win.get_page("tasks_config")

        # Return to dashboard with non-custom mode, then test [REAL] template not ready -> open_capture
        win.select_page(0)
        dash.quick_mode_combo.setCurrentIndex(dash.quick_mode_combo.findData("comprehensive"))
        _pump(qapp)
        assert dash.start_pause_btn.isEnabled() is True

        ctrl.app_config.source_mode = "real"
        monkeypatch.setattr(
            ctrl,
            "get_template_status",
            lambda: {
                "source_mode": "real",
                "is_ready": False,
                "status": "placeholder_needs_real_captures",
                "scenes_count": 0,
                "templates_count": 0,
                "missing_files": [],
                "manifest_path": str(get_bundle_root() / "assets" / "templates" / "real" / "manifest.json"),
            },
        )
        ctrl.source_mode_changed.emit("real")
        _pump(qapp)

        assert dash.start_pause_btn.isEnabled() is False
        assert dash.open_capture_btn.isVisibleTo(win) is True

        capture_emitted: list[bool] = []
        dash.open_capture_requested.connect(lambda: capture_emitted.append(True))
        dash.open_capture_btn.click()
        _pump(qapp)
        assert capture_emitted == [True]
        assert win.capture_window is not None
        assert win.capture_window.isVisible() is True
        win.capture_window.close()

        win.close()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_dashboard_one_click_start_and_emergency_stop_e2e(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    reset_license_gate()
    set_license_gate(TestBypassGate())

    from tankpilot.engine import InputController, MockWindowInputAdapter, TaskRunner
    from tankpilot.mock_game.state import MockGameConfig, MockGameStateMachine
    from tankpilot.mock_game.window import MockGameWindow, ensure_fonts_loaded
    from tankpilot.vision.recognizer import SceneRecognizer

    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    app_cfg = AppConfig(theme="dark", source_mode="mock", fps_idle=20.0, fps_active=30.0)
    task_cfg = TaskConfig(mode="comprehensive", source_mode="mock", action_delay_ms=40)

    ensure_fonts_loaded()
    sm = MockGameStateMachine(
        MockGameConfig(fast_mode=True, fast_matchmaking_duration_s=0.3, fast_battle_duration_s=0.8)
    )
    mock_win = MockGameWindow(state_machine=sm, resolution=(1920, 1080), borderless=True, tick_interval_ms=30)
    mock_win.show()

    rec = SceneRecognizer(source_mode="mock")
    input_ctrl = InputController(
        hwnd=1,
        safety_guard=rec.safety_guard,
        scaler=rec.scaler,
        adapter=MockWindowInputAdapter(mock_win),
        click_hold_seconds=0.005,
        key_hold_seconds=0.005,
    )
    frame_lock = threading.Lock()
    shared = {"frame": mock_win.grab_bgr()}

    def _frame_provider():
        with frame_lock:
            return shared["frame"].copy()

    runner = TaskRunner(
        db=db,
        app_config=app_cfg,
        task_config=task_cfg,
        recognizer=rec,
        input_ctrl=input_ctrl,
        frame_provider=_frame_provider,
    )
    ctrl = TankPilotController(
        paths=paths,
        db=db,
        app_config=app_cfg,
        task_config=task_cfg,
        recognizer=rec,
        runner=runner,
    )
    set_license_gate(TestBypassGate())

    try:
        win = MainWindow(ctrl)
        win.show()
        _pump(qapp)

        dash = win.get_page("dashboard")
        assert isinstance(dash, DashboardPage)
        assert dash.start_pause_btn.isEnabled() is True

        dash.start_pause_btn.click()
        assert _wait_until(qapp, lambda: ctrl.is_running())
        assert dash.stop_btn.isEnabled() is True
        assert dash.start_pause_btn.text() == "暂停任务"

        dash.emergency_stop_btn.click()
        assert _wait_until(qapp, lambda: not ctrl.is_running())
        assert ctrl.get_runner_snapshot().state == "EMERGENCY_STOPPED"

        win.close()
    finally:
        ctrl.shutdown()
        mock_win.close()
        reset_license_gate()


def test_progressive_disclosure_bidirectional_sync_and_dirty_protection(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    ctrl = _build_controller()

    try:
        # 1. TasksConfigPage: 4 collapsed sections, custom auto-expand, bidirectional AST sync, dirty protection
        tasks_page = TasksConfigPage(ctrl)
        tasks_page.show()
        _pump(qapp)

        assert tasks_page.custom_section.is_expanded() is False
        assert tasks_page.advanced_stop_section.is_expanded() is False
        assert tasks_page.reliability_section.is_expanded() is False
        assert tasks_page.template_section.is_expanded() is False

        # Switching to custom auto-expands custom_section; switching away collapses it
        tasks_page.mode_combo.setCurrentIndex(tasks_page.mode_combo.findData("custom"))
        assert tasks_page.custom_section.is_expanded() is True
        tasks_page.mode_combo.setCurrentIndex(tasks_page.mode_combo.findData("comprehensive"))
        assert tasks_page.custom_section.is_expanded() is False

        # Bidirectional sync while preserving ALL operator & other conditions
        tasks_page.advanced_stop_section.set_expanded(True)
        tasks_page.stop_operator_combo.setCurrentIndex(tasks_page.stop_operator_combo.findData("ALL"))
        tasks_page.stop_type_combo.setCurrentIndex(tasks_page.stop_type_combo.findData("end_time_hhmm"))
        tasks_page.stop_value_edit.setText("23:30")
        tasks_page.add_stop_cond_btn.click()

        tasks_page.quick_duration_spin.setValue(45)
        tasks_page.quick_battles_spin.setValue(15)
        assert tasks_page._stop_operator == "ALL"
        assert tasks_page.stop_cond_list.count() == 3
        list_texts = [tasks_page.stop_cond_list.item(i).text() for i in range(tasks_page.stop_cond_list.count())]
        assert any("end_time_hhmm" in t and "23:30" in t for t in list_texts)
        assert any("duration_seconds" in t and "2700" in t for t in list_texts)
        assert any("max_battles" in t and "15" in t for t in list_texts)

        # Removing max_battles from AST list syncs quick_battles_spin back to 0
        battle_row = next(i for i, t in enumerate(list_texts) if "max_battles" in t)
        tasks_page.stop_cond_list.setCurrentRow(battle_row)
        tasks_page.remove_stop_cond_btn.click()
        assert tasks_page.quick_battles_spin.value() == 0
        assert tasks_page.quick_duration_spin.value() == 45
        assert tasks_page._stop_operator == "ALL"

        # Dirty protection blocks pages_refresh_requested from overwriting unsaved edits
        tasks_page.action_delay_spin.setValue(777)
        assert tasks_page._dirty is True
        assert tasks_page.dirty_badge.isVisibleTo(tasks_page) is True
        ctrl.pages_refresh_requested.emit()
        _pump(qapp)
        assert tasks_page.action_delay_spin.value() == 777
        assert tasks_page._dirty is True

        tasks_page.reset_form_btn.click()
        assert tasks_page._dirty is False
        assert tasks_page.action_delay_spin.value() == ctrl.get_task_config().action_delay_ms
        tasks_page.close()

        # 2. LicensePage: action-first + collapsed tech_section reveals device/DPAPI when expanded
        lic_page = LicensePage(ctrl)
        lic_page.show()
        _pump(qapp)
        assert lic_page.tech_section.is_expanded() is False
        assert lic_page.tech_section.content_widget.isVisibleTo(lic_page) is False
        assert lic_page.code_edit.isVisibleTo(lic_page) is True
        assert lic_page.activate_btn.isVisibleTo(lic_page) is True
        assert lic_page.license_type_label.isVisibleTo(lic_page) is True
        assert lic_page.code_edit.y() < lic_page.tech_section.y()

        lic_page.tech_section.toggle_btn.click()
        _pump(qapp)
        assert lic_page.tech_section.is_expanded() is True
        assert lic_page.device_id_label.isVisibleTo(lic_page) is True
        assert len(lic_page.device_id_label.text()) > 10
        assert lic_page.dpapi_status_label.isVisibleTo(lic_page) is True
        lic_page.close()

        # 3. SettingsPage: common visible, advanced_section collapsed by default, dirty protection
        settings_page = SettingsPage(ctrl)
        settings_page.show()
        _pump(qapp)
        assert settings_page.theme_combo.isVisibleTo(settings_page) is True
        assert settings_page.window_hint_edit.isVisibleTo(settings_page) is True
        assert settings_page.low_resource_chk.isVisibleTo(settings_page) is True
        assert settings_page.advanced_section.is_expanded() is False
        assert settings_page.advanced_section.content_widget.isVisibleTo(settings_page) is False

        settings_page.advanced_section.toggle_btn.click()
        _pump(qapp)
        assert settings_page.advanced_section.is_expanded() is True
        assert settings_page.server_url_edit.isVisibleTo(settings_page) is True

        settings_page.window_hint_edit.setText("Unsaved Tank Window")
        settings_page.window_hint_edit.textEdited.emit("Unsaved Tank Window")
        assert settings_page._dirty is True
        ctrl.pages_refresh_requested.emit()
        _pump(qapp)
        assert settings_page.window_hint_edit.text() == "Unsaved Tank Window"
        settings_page.close()

        # 4. StatsPage: QTabWidget contains breakdown & recent battles tables
        stats_page = StatsPage(ctrl)
        assert isinstance(stats_page.detail_tabs, QTabWidget)
        assert stats_page.detail_tabs.count() == 2
        assert stats_page.detail_tabs.tabText(0) == "模式收益拆解"
        assert stats_page.detail_tabs.tabText(1) == "近期对局明细"
        assert stats_page.breakdown_table.parentWidget().parentWidget().parentWidget() is stats_page.detail_tabs
        assert stats_page.battles_table.parentWidget().parentWidget().parentWidget() is stats_page.detail_tabs

        # 5. AboutUpdatePage & LogsPage: secondary guidance collapsible while preserving labels
        about_page = AboutUpdatePage(ctrl)
        about_page.show()
        _pump(qapp)
        assert about_page.guidance_section.is_expanded() is False
        assert about_page.guidance_section.content_widget.isVisibleTo(about_page) is False
        about_page.guidance_section.toggle_btn.click()
        _pump(qapp)
        assert about_page.guidance_section.is_expanded() is True
        assert "SmartScreen" in about_page.smartscreen_label.text()
        assert "CAPTURE_CHECKLIST.md" in about_page.checklist_label.text()
        about_page.close()

        logs_page = LogsPage(ctrl)
        assert "脱敏诊断包" in logs_page.diag_hint_label.text()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_safety_red_lines_unlicensed_real_templates_and_mode_select(
    qapp: QApplication, monkeypatch, caplog
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    ctrl = _build_controller()

    try:
        # 1. Fail-closed unlicensed gate across UI & TaskRunner
        dash = DashboardPage(ctrl)
        run_ctrl = RunControlPage(ctrl)
        assert dash.start_pause_btn.isEnabled() is False
        assert run_ctrl.start_btn.isEnabled() is False
        ok, _ = ctrl.start_task()
        assert ok is False

        try:
            ctrl.runner.start(task_config=ctrl.task_config)
            raise AssertionError("Expected LicenseCheckError when starting TaskRunner unlicensed")
        except LicenseCheckError:
            pass

        # 2. assets/templates/real/ remains non-ready placeholder
        real_dir = get_bundle_root() / "assets" / "templates" / "real"
        real_manifest = real_dir / "manifest.json"
        assert not real_manifest.exists(), "Real manifest.json must not be marked ready before real capture"
        example_data = json.loads((real_dir / "manifest.example.json").read_text(encoding="utf-8"))
        assert example_data["status"] == "placeholder_needs_real_captures"

        # 3. MODE_SELECT under real source_mode stays manual confirmation (zero automated clicks)
        import numpy as np
        from tankpilot.engine.fsm import TaskFSM
        from tankpilot.engine.modes import ComprehensiveMode, ModeContext
        from tankpilot.vision.recognizer import SceneRecognitionResult
        from tankpilot.vision.scaler import ResolutionCheckResult

        class _NoClickInputCtrl:
            def __init__(self) -> None:
                self.clicks: list[object] = []

            def click_roi(self, *args, **kwargs):
                self.clicks.append((args, kwargs))
                raise AssertionError("MODE_SELECT in real mode must not auto-click")

            def press_key(self, *args, **kwargs):
                raise AssertionError("MODE_SELECT in real mode must not auto-press keys")

            def interruptible_sleep(self, _s: float) -> None:
                pass

        monkeypatch.setattr("tankpilot.vision.regular.regular_entry", lambda _frame: (0.1, 0.2, 0.3, 0.4))
        mode = ComprehensiveMode(TaskConfig(mode="comprehensive", source_mode="real"))
        rec = ctrl.recognizer
        fake_input = _NoClickInputCtrl()
        ctx = ModeContext(
            task_config=TaskConfig(mode="comprehensive", source_mode="real"),
            recognizer=rec,
            input_ctrl=fake_input,  # type: ignore[arg-type]
            fsm=TaskFSM(),
            frame_bgr=np.zeros((1080, 1920, 3), dtype=np.uint8),
            recognition=SceneRecognitionResult(
                scene="MODE_SELECT",
                confidence=0.95,
                source_mode="real",
                is_popup=False,
                is_unknown=False,
                resolution_check=ResolutionCheckResult(
                    supported=True,
                    status="supported",
                    reason="ok",
                    width=1920,
                    height=1080,
                    scale_x=1.0,
                    scale_y=1.0,
                    is_16_9=True,
                    is_verified=True,
                    is_exclusive_fullscreen=False,
                ),
            ),
            hud=None,
            battles_total=0,
            gold_delta=0,
            exp_delta=0,
            tasks_completed=0,
            on_task_completed=lambda _n: None,
            on_complete_requested=lambda _r: None,
        )
        with caplog.at_level(logging.INFO, logger="tankpilot.engine.modes"):
            mode.step(ctx)
        assert fake_input.clicks == []
        assert "手动点击" in caplog.text
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_regression_run_control_window_selection_syncs_dashboard_uipi_and_clear(
    qapp: QApplication, monkeypatch
) -> None:
    """Bug 1 regression: RunControlPage window_combo selection immediately syncs DashboardPage."""
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    reset_license_gate()
    ctrl = _build_controller()
    set_license_gate(TestBypassGate())

    try:
        uipi_blocked_win = _make_window_info(888999, exists=True, uipi=False)
        valid_win = _make_window_info(889000, exists=True, uipi=True)
        windows_map = {
            uipi_blocked_win.hwnd: uipi_blocked_win,
            valid_win.hwnd: valid_win,
        }
        ctrl._cached_windows = [uipi_blocked_win, valid_win]
        monkeypatch.setattr(ctrl, "_inspect_window", lambda hwnd: windows_map.get(hwnd))

        win = MainWindow(ctrl)
        win.show()
        _pump(qapp)

        dash = win.get_page("dashboard")
        run_ctrl = win.get_page("run_control")
        assert isinstance(dash, DashboardPage)
        assert isinstance(run_ctrl, RunControlPage)

        # Populate RunControlPage combo via windows_refreshed and pick UIPI-blocked window
        ctrl.windows_refreshed.emit(list(ctrl._cached_windows))
        _pump(qapp)

        idx_blocked = run_ctrl.window_combo.findData(888999)
        assert idx_blocked >= 0
        run_ctrl.window_combo.setCurrentIndex(idx_blocked)
        _pump(qapp)

        assert ctrl.get_selected_hwnd() == 888999
        assert ctrl.get_readiness_summary()["can_start"] is False
        assert dash.win_step_badge.text() == "权限受限"
        assert dash.start_pause_btn.isEnabled() is False

        # Clearing back to "自动查找目标窗口" (0) immediately restores auto-find & start enablement
        idx_auto = run_ctrl.window_combo.findData(0)
        assert idx_auto >= 0
        run_ctrl.window_combo.setCurrentIndex(idx_auto)
        _pump(qapp)

        assert ctrl.get_selected_hwnd() == 0
        assert ctrl.get_readiness_summary()["can_start"] is True
        assert dash.win_step_badge.text() == "自动查找"
        assert dash.start_pause_btn.isEnabled() is True

        win.close()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_regression_real_mode_missing_manifest_no_crash_and_blocks_start(
    qapp: QApplication, monkeypatch
) -> None:
    """Bug 2 regression: AppConfig(source_mode='real') without manifest.json never raises FileNotFoundError."""
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    reset_license_gate()

    real_manifest = get_bundle_root() / "assets" / "templates" / "real" / "manifest.json"
    assert not real_manifest.exists()

    ctrl = _build_controller(app_config=AppConfig(theme="dark", source_mode="real"))
    set_license_gate(TestBypassGate())

    try:
        ctrl.start_runtime_services()

        tpl_status = ctrl.get_template_status()
        assert tpl_status["source_mode"] == "real"
        assert tpl_status["status"] == "manifest_missing"
        assert tpl_status["is_ready"] is False

        readiness = ctrl.get_readiness_summary()
        assert readiness["source_mode"] == "real"
        assert readiness["template_ok"] is False
        assert readiness["can_start"] is False

        win = MainWindow(ctrl)
        win.show()
        _pump(qapp)

        dash = win.get_page("dashboard")
        assert isinstance(dash, DashboardPage)
        assert dash.start_pause_btn.isEnabled() is False
        assert dash.open_capture_btn.isVisibleTo(win) is True

        ok, msg = ctrl.start_task()
        assert ok is False
        assert "未就绪" in msg or "manifest_missing" in msg

        # Bug 4 regression: runner remains lazy/None and control calls return (False, ...) without FileNotFoundError
        assert ctrl._runner is None
        ok_toggle, msg_toggle = ctrl.toggle_start_pause()
        assert ok_toggle is False
        assert "未就绪" in msg_toggle or "manifest_missing" in msg_toggle

        # Shortcut handler (Ctrl+Shift+S) also does not crash
        sc_toggle = next(sc for sc in win._shortcuts if sc.key().toString() == "Ctrl+Shift+S")
        sc_toggle.activated.emit()
        win._on_start_pause_shortcut()
        _pump(qapp)

        ok_pause, msg_pause = ctrl.pause_task()
        assert ok_pause is False and "没有运行中" in msg_pause
        ok_resume, msg_resume = ctrl.resume_task()
        assert ok_resume is False and "没有运行中" in msg_resume
        ok_stop, msg_stop = ctrl.stop_task()
        assert ok_stop is False and "没有运行中" in msg_stop
        assert ctrl._runner is None

        win.close()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_regression_quick_mode_switch_preserves_dual_stop_conditions(
    qapp: QApplication, monkeypatch
) -> None:
    """Bug 3 regression: switching quick_mode_combo preserves both max_battles and duration_seconds."""
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    reset_license_gate()
    ctrl = _build_controller()
    set_license_gate(TestBypassGate())

    try:
        from tankpilot.core.config import StopCondition, StopConditionsConfig

        dual_cfg = TaskConfig(
            mode="comprehensive",
            source_mode="mock",
            stop_conditions=StopConditionsConfig(
                operator="ANY",
                conditions=[
                    StopCondition(type="max_battles", value=10),
                    StopCondition(type="duration_seconds", value=1800),
                ],
            ),
        )
        ok, _ = ctrl.update_task_config(dual_cfg)
        assert ok is True

        dash = DashboardPage(ctrl)
        dash.show()
        _pump(qapp)

        gold_idx = dash.quick_mode_combo.findData("gold_target")
        assert gold_idx >= 0
        dash.quick_mode_combo.setCurrentIndex(gold_idx)
        _pump(qapp)

        updated = ctrl.get_task_config()
        assert updated.mode == "gold_target"
        cond_pairs = {(c.type, c.value) for c in updated.stop_conditions.conditions}
        assert ("max_battles", 10) in cond_pairs
        assert ("duration_seconds", 1800) in cond_pairs

        dash.close()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_regression_mock_mode_rejects_real_game_and_shows_pause_fault_reason(
    qapp: QApplication, monkeypatch
) -> None:
    """Mock mode must not bind real dftk_game.exe, and Dashboard banner must surface pause/fault reasons."""
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    reset_license_gate()
    ctrl = _build_controller(app_config=AppConfig(theme="dark", source_mode="mock"))
    set_license_gate(TestBypassGate())

    real_win = WindowInfo(
        hwnd=999888,
        title="巅峰坦克",
        class_name="UnityWndClass",
        process_id=4584,
        process_name="dftk_game.exe",
        exe_path=r"F:\DFTK\QQ\game\dftk_game.exe",
        exists=True,
        visible=True,
        minimized=False,
        is_foreground=False,
        client_width=2625,
        client_height=1470,
        client_left=0,
        client_top=0,
        window_rect=(0, 0, 2625, 1470),
        extended_bounds=(0, 0, 2625, 1470),
        is_borderless=False,
        dpi=168,
        scaling=1.75,
        uipi_accessible=True,
        uipi_error="",
    )

    try:
        from tankpilot.engine.runner import RunnerStatusSnapshot
        import tankpilot.ui.viewmodels as vm_mod

        def _fake_find(title_patterns=None, **_kwargs):
            pats = [p.lower() for p in (title_patterns or ())]
            if any("巅峰坦克" in p or "peak tank" in p for p in pats):
                return real_win
            return None

        monkeypatch.setattr(vm_mod, "find_game_window", _fake_find)
        monkeypatch.setattr(ctrl, "_inspect_window", lambda hwnd: real_win if hwnd == real_win.hwnd else None)

        ctrl.start_runtime_services()
        assert ctrl._runner is not None

        # Auto-find in mock mode must NOT bind real dftk_game.exe, and must explain why
        assert ctrl.auto_find_game_window() is None
        assert "模拟练习模式" in ctrl.get_last_error_message()
        assert "打开模拟窗口" in ctrl.get_last_error_message()

        # Starting in mock mode without mock window must fail cleanly BEFORE launching TaskRunner
        ok, msg = ctrl.start_task()
        assert ok is False
        assert "模拟练习模式" in msg or "打开模拟窗口" in msg

        # Even if real window HWND is manually selected in mock mode, start_task must reject it cleanly
        ok2, msg2 = ctrl.start_task(hwnd=real_win.hwnd)
        assert ok2 is False
        assert "模拟练习模式" in msg2

        dash = DashboardPage(ctrl)
        dash.show()
        _pump(qapp)

        # Verify paused & faulted snapshots surface exact last_error in HeroAlertBanner
        paused_snap = RunnerStatusSnapshot(
            session_uuid="s1",
            state="PAUSED",
            mode="comprehensive",
            source_mode="mock",
            is_running=True,
            is_paused=True,
            is_waiting_schedule=False,
            scheduled_remaining_s=0.0,
            current_scene="UNKNOWN",
            scene_confidence=0.12,
            battles_total=0,
            battles_win=0,
            battles_loss=0,
            gold_delta=0,
            exp_delta=0,
            tasks_completed=0,
            duration_seconds=3.0,
            target_fps=5.0,
            stop_reason="",
            last_error="连续 3 帧识别为未知界面，已安全暂停",
            metrics=None,
        )
        dash._on_state_changed(paused_snap)
        _pump(qapp)
        assert "未知界面" in dash.action_hint_label.text()

        faulted_snap = RunnerStatusSnapshot(
            session_uuid="s2",
            state="FAULTED",
            mode="comprehensive",
            source_mode="mock",
            is_running=False,
            is_paused=False,
            is_waiting_schedule=False,
            scheduled_remaining_s=0.0,
            current_scene="UNKNOWN",
            scene_confidence=0.0,
            battles_total=0,
            battles_win=0,
            battles_loss=0,
            gold_delta=0,
            exp_delta=0,
            tasks_completed=0,
            duration_seconds=1.0,
            target_fps=5.0,
            stop_reason="CAPTURE_FAILED: 未找到目标游戏窗口",
            last_error="画面捕获失败：未找到目标游戏窗口",
            metrics=None,
        )
        dash._on_state_changed(faulted_snap)
        _pump(qapp)
        assert dash.hero_alert_badge.text() == "运行故障"
        assert "未找到目标游戏窗口" in dash.action_hint_label.text()

        dash.close()
    finally:
        ctrl.shutdown()
        reset_license_gate()
