"""Unit tests for M6A: EulaDialog, Theme, Widgets, ViewModel, MainWindow, and App entry."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog

from tankpilot import __version__
from tankpilot.core.config import AppConfig
from tankpilot.core.crypto import (
    generate_ed25519_keypair,
    public_key_to_b64u,
    sha256_hex,
    sign_canonical_json,
)
from tankpilot.core.db import TankPilotDB
from tankpilot.core.license_gate import reset_license_gate
from tankpilot.core.paths import get_bundle_root, get_paths
from tankpilot.licensing.client import LicensingClient
from tankpilot.licensing.device_identity import DeviceIdentity
from tankpilot.licensing.terms_service import TermsService
from tankpilot.ui import app as ui_app
from tankpilot.ui.eula_dialog import CONSENT_CHECKBOX_TEXT, EulaDialog
from tankpilot.ui.main_window import MainWindow, PAGE_SPECS
from tankpilot.ui.theme import build_stylesheet, load_app_icon
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets.common import (
    ChartSeries,
    MetricStatCard,
    SimpleLineChart,
    SourceModeBadge,
    StatusBadge,
    ToastBanner,
)


def _pump_events(qapp: QApplication, duration_s: float = 0.05) -> None:
    deadline = time.monotonic() + duration_s
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)


def test_eula_scroll_and_checkbox_gate_and_offline_fallback(qapp: QApplication) -> None:
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    try:
        terms_svc = TermsService(db=db, client=None)
        dlg = EulaDialog(terms_svc, fetch_remote=False)
        try:
            # Verify verbatim default text and NO "不再提示" checkbox
            expected_text = (get_bundle_root() / "assets" / "TERMS_DEFAULT.md").read_text(encoding="utf-8")
            assert dlg.terms_edit.toPlainText() == expected_text
            assert dlg.agree_checkbox.text() == CONSENT_CHECKBOX_TEXT
            checkboxes = dlg.findChildren(QCheckBox)
            assert len(checkboxes) == 1
            assert "不再提示" not in dlg.agree_checkbox.text()

            dlg.show()
            _pump_events(qapp, 0.05)

            sb = dlg.terms_edit.verticalScrollBar()
            assert sb.maximum() > 0, "Expected EULA text to require vertical scrolling"

            # Initially disabled
            assert not dlg.accept_btn.isEnabled()

            # Checking box BEFORE scrolling to bottom MUST keep accept_btn disabled
            dlg.agree_checkbox.setChecked(True)
            _pump_events(qapp, 0.02)
            assert not dlg.scrolled_to_bottom
            assert not dlg.accept_btn.isEnabled()

            # Uncheck, scroll to bottom -> still disabled until checked
            dlg.agree_checkbox.setChecked(False)
            sb.setValue(sb.maximum())
            _pump_events(qapp, 0.02)
            assert dlg.scrolled_to_bottom
            assert not dlg.accept_btn.isEnabled()

            # Both scrolled to bottom AND checked -> enabled
            dlg.agree_checkbox.setChecked(True)
            _pump_events(qapp, 0.02)
            assert dlg.accept_btn.isEnabled()

            # Accepting writes local SQLite consent_records
            dlg.accept_btn.click()
            _pump_events(qapp, 0.02)
            assert dlg.result() == int(QDialog.DialogCode.Accepted)

            consent = db.get_latest_consent()
            assert consent is not None
            assert consent.source == "embedded_default"
            assert consent.terms_sha256 == sha256_hex(expected_text)
            assert consent.app_version == __version__
        finally:
            dlg.close()
    finally:
        db.close()


def test_eula_reject_starts_zero_background_threads(qapp: QApplication) -> None:
    reset_license_gate()
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    ctrl = TankPilotController(paths=paths, db=db)
    try:
        # Controller constructor MUST NOT start poller or runner or WinRT OCR thread
        assert ctrl.services_started is False
        assert ctrl._runner is None
        assert ctrl._recognizer is None
        assert ctrl.is_running() is False
        if ctrl.license_poller is not None:
            assert ctrl.license_poller.is_running() is False

        dlg = EulaDialog(ctrl.terms_service, fetch_remote=False)
        dlg.show()
        _pump_events(qapp, 0.03)
        dlg.reject_btn.click()
        _pump_events(qapp, 0.02)

        assert dlg.result() == int(QDialog.DialogCode.Rejected)
        assert db.get_latest_consent() is None
        assert ctrl.services_started is False
        assert ctrl._runner is None
        assert ctrl._recognizer is None
        assert ctrl.is_running() is False
        if ctrl.license_poller is not None:
            assert ctrl.license_poller.is_running() is False
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_eula_nonblocking_remote_signed_terms(qapp: QApplication, monkeypatch) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    priv, pub = generate_ed25519_keypair()
    pub_b64u = public_key_to_b64u(pub)

    remote_text = "远程签名测试协议正文\n<script>alert('xss')</script>\n" + ("风险条款说明行\n" * 35)
    payload = {
        "schema_version": 1,
        "version": "2.0.0",
        "version_code": 2,
        "title": "《TankPilot 测试远程协议》",
        "content_text": remote_text,
        "content_sha256": sha256_hex(remote_text),
        "effective_at": "2026-01-01T00:00:00Z",
        "published_at": "2026-12-24T00:00:00Z",
    }
    manifest = {
        "payload": payload,
        "signature_b64": sign_canonical_json(priv, payload),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/client/terms/latest":
            return httpx.Response(
                200,
                json={"terms_manifest": manifest},
                headers={"Date": "Thu, 24 Dec 2026 10:00:00 GMT"},
            )
        return httpx.Response(404, json={"code": "NOT_FOUND"})

    identity = DeviceIdentity.load_or_create(paths.device_dpapi_file)
    client = LicensingClient(
        "https://terms.tankpilot.local",
        identity,
        transport=httpx.MockTransport(handler),
    )
    terms_svc = TermsService(db=db, terms_public_key_b64=pub_b64u, client=client)

    try:
        dlg = EulaDialog(terms_svc, fetch_remote=True)
        dlg.show()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            qapp.processEvents()
            if dlg.current_terms.source == "remote_verified":
                break
            time.sleep(0.01)

        assert dlg.current_terms.source == "remote_verified"
        assert dlg.current_terms.version == "2.0.0"
        assert "远端已验签" in dlg.source_badge.text()
        # Plain text preserved verbatim (no HTML/script execution)
        assert "<script>alert('xss')</script>" in dlg.terms_edit.toPlainText()
        dlg.close()
    finally:
        client.close()
        db.close()


def test_post_update_check_writes_health_marker_and_exits_zero() -> None:
    paths = get_paths(ensure_dirs=True)
    env = os.environ.copy()
    env["TANKPILOT_POST_UPDATE_VERSION"] = "0.2.0-test"

    proc = subprocess.run(
        [sys.executable, "-m", "tankpilot.ui.app", "--post-update-check"],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}"
    health_file = paths.updates_dir / "health_0.2.0-test.ok"
    assert health_file.is_file()
    data = json.loads(health_file.read_text(encoding="utf-8"))
    assert data["ok"] is True
    assert data["version"] == "0.2.0-test"
    assert data["schema_version"] >= 1


def test_app_main_exits_cleanly_on_eula_reject(qapp: QApplication, monkeypatch) -> None:
    monkeypatch.setattr(EulaDialog, "exec", lambda self: int(QDialog.DialogCode.Rejected))
    rc = ui_app.main([])
    assert rc == 0


def test_theme_widgets_and_icons(qapp: QApplication) -> None:
    dark_qss = build_stylesheet("dark")
    light_qss = build_stylesheet("light")
    assert "#0D0F14" in dark_qss
    assert "#F8FAFC" in light_qss
    assert "#5E6AD2" in dark_qss

    icon = load_app_icon()
    assert not icon.isNull()
    ico_path = get_bundle_root() / "assets" / "icons" / "tankpilot.ico"
    svg_path = get_bundle_root() / "assets" / "icons" / "tankpilot.svg"
    assert ico_path.is_file() and svg_path.is_file()
    assert not QIcon(str(ico_path)).isNull()

    badge = StatusBadge("已授权", "success")
    assert badge.variant == "success"
    badge.set_status("未激活", "danger")
    assert badge.variant == "danger"

    src_badge = SourceModeBadge("mock")
    assert "MOCK" in src_badge.text()
    src_badge.set_source_mode("real")
    assert "REAL" in src_badge.text()

    card = MetricStatCard("累计场次", "42", "胜率 68%", badge_text="MOCK", badge_variant="warning")
    card.set_value("43", "胜率 70%")
    assert card.value_label.text() == "43"

    toast = ToastBanner()
    toast.show_toast("测试通知", "success", duration_ms=0)
    assert toast.message_label.text() == "测试通知"
    toast.hide_banner()

    chart = SimpleLineChart(title="收益趋势")
    chart.set_data(["10:00", "11:00"], [ChartSeries("金币", [100.0, 250.0])])
    chart.resize(400, 200)
    chart.repaint()
    chart.clear()
    chart.repaint()


def test_controller_and_main_window_themes_shortcuts_and_shutdown(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    cfg = AppConfig(theme="dark", source_mode="mock")
    ctrl = TankPilotController(paths=paths, db=db, app_config=cfg)

    try:
        # Must start runtime services explicitly after EULA
        assert ctrl.services_started is False
        ctrl.start_runtime_services()
        assert ctrl.services_started is True

        win = MainWindow(ctrl)
        win.show()
        _pump_events(qapp, 0.04)

        assert len(PAGE_SPECS) == 8
        assert win.page_stack.count() == 8
        assert win.page_title_label.text() == "总览仪表盘"
        assert "MOCK" in win.source_badge.text()

        # Navigate pages
        win.select_page(3)
        assert win.page_stack.currentIndex() == 3
        assert win.page_title_label.text() == "数据统计"

        # Toggle theme dark -> light -> dark
        assert ctrl.app_config.theme == "dark"
        ctrl.toggle_theme()
        _pump_events(qapp, 0.02)
        assert ctrl.app_config.theme == "light"
        assert "深色模式" in win.theme_toggle_btn.text()
        ctrl.toggle_theme()
        _pump_events(qapp, 0.02)
        assert ctrl.app_config.theme == "dark"

        # Emergency stop triggers state_changed + toast
        toast_events: list[tuple[str, str]] = []
        ctrl.toast_requested.connect(lambda m, l: toast_events.append((m, l)))
        win.emergency_stop_btn.click()
        _pump_events(qapp, 0.02)
        assert any("紧急停止" in m for m, _ in toast_events)
        assert win.engine_badge.text() == "紧急停止"

        # Verify keyboard shortcuts are bound cleanly
        bound_seqs = {sc.key().toString() for sc in win._shortcuts}
        for i in range(1, 9):
            assert f"Ctrl+{i}" in bound_seqs
        assert "Ctrl+T" in bound_seqs
        assert "Ctrl+Shift+S" in bound_seqs
        assert "Ctrl+Shift+X" in bound_seqs

        # Close window cleanly stops services & poller
        win.close()
        _pump_events(qapp, 0.03)
        if ctrl.license_poller is not None:
            assert ctrl.license_poller.is_running() is False
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_controller_viewmodel_presets_stats_logs_and_diagnostics(
    qapp: QApplication, tmp_path: Path, monkeypatch, caplog
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    ctrl = TankPilotController(paths=paths, db=db)

    try:
        # Presets CRUD & mode metadata in SQLite
        ok, _ = ctrl.save_preset("daily_farm", description="测试方案")
        assert ok is True
        preset_rec = ctrl.db.get_preset_record("daily_farm")
        assert preset_rec is not None
        assert preset_rec["mode"] == ctrl.task_config.mode
        presets = ctrl.list_presets()
        assert any(p.name == "daily_farm" for p in presets)
        ok, _ = ctrl.load_preset("daily_farm")
        assert ok is True
        ok, _ = ctrl.delete_preset("daily_farm")
        assert ok is True

        # Stats & templates status
        summary = ctrl.get_dashboard_summary()
        assert summary.sessions_total == 0
        assert ctrl.get_hourly_yield() == (0.0, 0.0)
        assert ctrl.get_period_stats("daily") == []
        assert ctrl.get_mode_breakdown() == []
        tpl_status = ctrl.get_template_status()
        assert tpl_status["source_mode"] == "mock"
        assert tpl_status["is_ready"] is True

        # Diagnostics export
        diag_zip = tmp_path / "diag_test.zip"
        ok, out = ctrl.export_diagnostics_zip(diag_zip)
        assert ok is True
        assert diag_zip.is_file()

        # License & device info (never exposes plaintext activation codes)
        dev_info = ctrl.get_device_info()
        assert len(dev_info["device_id"]) > 10
        assert len(dev_info["public_key_sha256"]) == 64
        caplog.clear()
        lic_status = ctrl.get_license_status()
        assert lic_status["valid"] is False
        assert "RecursionError" not in caplog.text
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_apply_staged_update_requests_parent_exit(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    ctrl = TankPilotController(paths=paths, db=db)

    try:
        from tankpilot.licensing.updater import StagedUpdate, UpdateManifest

        staged_app = tmp_path / "staged"
        staged_app.mkdir(parents=True, exist_ok=True)
        fake_manifest = UpdateManifest(
            schema_version=1,
            channel="stable",
            version="0.2.0",
            version_code=200,
            min_supported_version_code=1,
            download_url="https://updates.tankpilot.local/pkg.zip",
            sha256="0" * 64,
            size_bytes=100,
            changelog_md="- test",
            published_at="2026-12-24T12:00:00Z",
            raw_manifest={},
        )
        fake_staged = StagedUpdate(
            manifest=fake_manifest,
            zip_path=tmp_path / "pkg.zip",
            staged_app_dir=staged_app,
            staging_root=tmp_path,
        )

        called: list[bool] = []
        monkeypatch.setattr(
            ctrl.update_manager,
            "apply_staged_update",
            lambda *a, **kw: called.append(bool(kw.get("user_confirmed", False))) or None,
        )

        win = MainWindow(ctrl)
        win.show()
        _pump_events(qapp, 0.02)

        quit_signals: list[bool] = []
        app_quits: list[bool] = []
        ctrl.quit_requested.connect(lambda: quit_signals.append(True))
        monkeypatch.setattr(QApplication, "quit", classmethod(lambda cls: app_quits.append(True)))

        ok, _ = ctrl.apply_staged_update(fake_staged, user_confirmed=True)
        assert ok is True
        assert called == [True]

        _pump_events(qapp, 0.05)
        assert quit_signals == [True]
        assert app_quits == [True]
        assert not win.isVisible()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_mainwindow_grouped_sidebar_default_collapsed_and_auto_expand(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    ctrl = TankPilotController(paths=paths, db=db)

    try:
        win = MainWindow(ctrl)
        win.show()
        _pump_events(qapp, 0.04)

        # Default collapsed state: 3 primary buttons visible, secondary container & buttons hidden
        assert len(win.primary_nav_buttons) == 3
        assert len(win.secondary_nav_buttons) == 5
        assert win.is_more_expanded() is False
        assert win.more_container.isVisibleTo(win) is False
        for btn in win.primary_nav_buttons:
            assert btn.isVisibleTo(win) is True
        for btn in win.secondary_nav_buttons:
            assert btn.isVisibleTo(win) is False
        assert win.capture_btn.isVisibleTo(win) is False
        assert win.more_badge.isVisibleTo(win) is True

        # Clicking more_toggle_btn expands secondary entries, clicking again collapses
        win.more_toggle_btn.click()
        _pump_events(qapp, 0.02)
        assert win.is_more_expanded() is True
        assert win.more_container.isVisibleTo(win) is True
        for btn in win.secondary_nav_buttons:
            assert btn.isVisibleTo(win) is True
        assert win.capture_btn.isVisibleTo(win) is True

        win.more_toggle_btn.click()
        _pump_events(qapp, 0.02)
        assert win.is_more_expanded() is False
        assert win.more_container.isVisibleTo(win) is False

        # Triggering Ctrl+6 shortcut (index 5 = license) auto-expands more_container and highlights button
        ctrl6 = next(sc for sc in win._shortcuts if sc.key().toString() == "Ctrl+6")
        ctrl6.activated.emit()
        _pump_events(qapp, 0.02)
        assert win.page_stack.currentIndex() == 5
        assert win.is_more_expanded() is True
        assert win.more_container.isVisibleTo(win) is True
        assert win._nav_buttons[5].isChecked() is True
        assert win._nav_buttons[5].property("active") == "true"
        assert win._nav_buttons[0].property("active") == "false"

        # License becoming valid hides the "需激活" badge on more_toggle_btn
        ctrl.license_changed.emit({"valid": True, "offline_mode": False, "code": "OK", "message": "已授权"})
        _pump_events(qapp, 0.02)
        assert win.more_badge.isVisibleTo(win) is False

        win.close()
    finally:
        ctrl.shutdown()
        reset_license_gate()


def test_mainwindow_dashboard_minimum_size_1080x700_no_negative_geometry_or_overlap(
    qapp: QApplication, monkeypatch
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    reset_license_gate()
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)
    ctrl = TankPilotController(paths=paths, db=db)

    try:
        from tankpilot.ui.pages import DashboardPage

        win = MainWindow(ctrl)
        win.resize(1080, 700)
        win.show()
        _pump_events(qapp, 0.06)

        assert win.width() >= 1080
        assert win.height() >= 700

        dash = win.get_page("dashboard")
        assert isinstance(dash, DashboardPage)

        checked_widgets = [
            *win.primary_nav_buttons,
            win.more_toggle_btn,
            dash.lic_step_card,
            dash.win_step_card,
            dash.plan_step_card,
            dash.quick_activate_bar,
            dash.quick_code_edit,
            dash.quick_activate_btn,
            dash.start_pause_btn,
            dash.stop_btn,
            dash.emergency_stop_btn,
            dash.state_card,
            dash.duration_card,
            dash.battles_card,
            dash.yield_card,
        ]
        for widget in checked_widgets:
            assert widget.isVisibleTo(win) is True, f"Expected visible widget: {widget.objectName()}"
            geom = widget.geometry()
            assert geom.width() > 0, f"Zero/negative width on {widget.objectName()}: {geom}"
            assert geom.height() > 0, f"Zero/negative height on {widget.objectName()}: {geom}"
            assert geom.x() >= 0 and geom.y() >= 0, f"Negative origin on {widget.objectName()}: {geom}"

        # Readiness 3 cards must be side-by-side without horizontal overlap or clipping
        r1 = dash.lic_step_card.geometry()
        r2 = dash.win_step_card.geometry()
        r3 = dash.plan_step_card.geometry()
        assert r1.right() < r2.left()
        assert r2.right() < r3.left()
        assert r3.right() <= dash.width()

        # Quick activation bar fits within dashboard width
        assert dash.quick_activate_bar.geometry().right() <= dash.width()

        win.close()
    finally:
        ctrl.shutdown()
        reset_license_gate()
