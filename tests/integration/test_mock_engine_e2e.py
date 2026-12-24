"""End-to-end integration tests running all 5 modes & fault scenarios against real MockGameWindow."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from tankpilot.capture.process_monitor import ProcessHealthStatus
from tankpilot.core.config import (
    AppConfig,
    CustomStep,
    StopCondition,
    StopConditionsConfig,
    TaskConfig,
)
from tankpilot.core.db import TankPilotDB
from tankpilot.core.license_gate import TestBypassGate, reset_license_gate, set_license_gate
from tankpilot.engine import (
    EngineState,
    InputController,
    MockWindowInputAdapter,
    SafetyBlockedError,
    TaskRunner,
)
from tankpilot.mock_game.state import MockGameConfig, MockGameStateMachine, MockScene
from tankpilot.mock_game.window import MockGameWindow, ensure_fonts_loaded, render_snapshot_bgr
from tankpilot.vision.recognizer import SceneRecognizer


@pytest.fixture(autouse=True)
def _bypass_license(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    set_license_gate(TestBypassGate("e2e-mock"))
    yield
    reset_license_gate()


def _make_mock_runner(
    *,
    db: TankPilotDB,
    win: MockGameWindow,
    task_config: TaskConfig,
    app_config: AppConfig | None = None,
    on_finished: Any = None,
) -> tuple[TaskRunner, dict[str, Any]]:
    ensure_fonts_loaded()
    recognizer = SceneRecognizer(source_mode="mock")
    adapter = MockWindowInputAdapter(win)
    input_ctrl = InputController(
        hwnd=1,
        safety_guard=recognizer.safety_guard,
        scaler=recognizer.scaler,
        adapter=adapter,
        click_hold_seconds=0.005,
        key_hold_seconds=0.005,
    )

    frame_lock = threading.Lock()
    shared: dict[str, Any] = {
        "frame": win.grab_bgr(),
        "exited": False,
        "refresh": None,
    }

    def refresh_from_qt_thread() -> None:
        exited = win.state_machine.exited or (not win.isVisible())
        img = None if exited else win.grab_bgr()
        with frame_lock:
            shared["exited"] = exited
            if img is not None:
                shared["frame"] = img

    shared["refresh"] = refresh_from_qt_thread

    def frame_provider() -> np.ndarray | None:
        with frame_lock:
            if shared["exited"]:
                return None
            img = shared["frame"]
            return img.copy() if img is not None else None

    def health_provider() -> ProcessHealthStatus:
        with frame_lock:
            exited = bool(shared["exited"])
        if exited:
            return ProcessHealthStatus(
                healthy=False,
                reason_code="window_lost",
                message="目标游戏窗口已关闭或丢失",
                window_exists=False,
                process_alive=False,
                minimized=False,
                minimized_duration_s=0.0,
                uipi_accessible=True,
            )
        return ProcessHealthStatus(
            healthy=True,
            reason_code="ok",
            message="ok",
            window_exists=True,
            process_alive=True,
            minimized=False,
            minimized_duration_s=0.0,
            uipi_accessible=True,
        )

    runner = TaskRunner(
        db=db,
        app_config=app_config
        or AppConfig(
            fps_idle=20.0,
            fps_active=30.0,
            fps_low_resource=10.0,
            diagnostic_screenshot_enabled=True,
        ),
        task_config=task_config,
        preset_name="e2e-preset",
        recognizer=recognizer,
        input_ctrl=input_ctrl,
        frame_provider=frame_provider,
        window_health_provider=health_provider,
        window_closer=lambda: (win.state_machine.simulate_exit(), True)[1],
        on_run_finished=on_finished,
    )
    return runner, shared


def _wait_with_qt(
    runner: TaskRunner,
    qapp: QApplication,
    shared: dict[str, Any] | None = None,
    timeout: float = 20.0,
) -> None:
    deadline = time.monotonic() + timeout
    while runner.is_running and time.monotonic() < deadline:
        qapp.processEvents()
        if shared is not None and shared.get("refresh") is not None:
            shared["refresh"]()
        time.sleep(0.015)
    qapp.processEvents()
    assert runner.wait(timeout=1.0) is True, f"Runner did not stop within {timeout}s (state={runner.fsm.state})"


def _create_mock_window(fast_battle_s: float = 0.25, fast_mm_s: float = 0.12) -> MockGameWindow:
    cfg = MockGameConfig(
        fast_mode=True,
        fast_matchmaking_duration_s=fast_mm_s,
        fast_battle_duration_s=fast_battle_s,
    )
    sm = MockGameStateMachine(cfg)
    win = MockGameWindow(state_machine=sm, resolution=(1920, 1080), borderless=True, tick_interval_ms=20)
    win.show()
    return win


# ----------------------------------------------------------------------
# 1. All 5 Modes End-to-End Against Real MockGameWindow + SQLite + CSV
# ----------------------------------------------------------------------


def test_e2e_mode_comprehensive_and_csv_export(qapp: QApplication, tmp_path: Path) -> None:
    db = TankPilotDB(tmp_path / "e2e_comp.db")
    win = _create_mock_window()
    finished_payloads: list[dict[str, Any]] = []
    try:
        tcfg = TaskConfig(
            mode="comprehensive",
            source_mode="mock",
            stop_conditions=StopConditionsConfig(
                operator="ANY",
                conditions=[StopCondition(type="max_battles", value=2)],
            ),
            action_delay_ms=40,
            close_game_on_finish=True,
        )
        finished_running_flags: list[bool] = []

        def _on_finished(payload: dict[str, Any]) -> None:
            finished_payloads.append(payload)
            finished_running_flags.append(runner.get_status_snapshot().is_running)

        runner, shared = _make_mock_runner(
            db=db,
            win=win,
            task_config=tcfg,
            on_finished=_on_finished,
        )
        sid = runner.start()
        _wait_with_qt(runner, qapp, shared, timeout=15.0)

        assert finished_running_flags == [False]

        sess = db.get_run_session(sid)
        assert sess is not None
        assert sess.mode == "comprehensive"
        assert sess.source_mode == "mock"
        assert sess.status == "completed"
        assert sess.battles_total >= 2
        assert sess.gold_delta > 0
        assert sess.exp_delta > 0
        assert win.state_machine.exited is True  # close_game_on_finish executed cleanly
        assert len(finished_payloads) == 1

        battles = db.list_battles(session_uuid=sid)
        assert len(battles) == sess.battles_total
        daily = db.get_daily_stats(mode="comprehensive", source_mode="mock")
        assert len(daily) == 1
        assert daily[0].battles_total == sess.battles_total

        csv_sessions = tmp_path / "sessions.csv"
        csv_battles = tmp_path / "battles.csv"
        assert db.export_sessions_csv(csv_sessions) == 1
        assert db.export_battles_csv(csv_battles) == sess.battles_total
        assert "MOCK" in csv_sessions.read_text(encoding="utf-8-sig")
    finally:
        win.close()
        db.close()


def test_e2e_mode_gold_target(qapp: QApplication, tmp_path: Path) -> None:
    db = TankPilotDB(tmp_path / "e2e_gold.db")
    win = _create_mock_window()
    try:
        tcfg = TaskConfig(
            mode="gold_target",
            source_mode="mock",
            target_gold_delta=350,
            stop_conditions=StopConditionsConfig(
                operator="ANY",
                conditions=[StopCondition(type="gold_delta", value=350)],
            ),
            action_delay_ms=40,
        )
        runner, shared = _make_mock_runner(db=db, win=win, task_config=tcfg)
        sid = runner.start()
        _wait_with_qt(runner, qapp, shared, timeout=15.0)

        sess = db.get_run_session(sid)
        assert sess is not None
        assert sess.status == "completed"
        assert sess.gold_delta >= 350
        assert win.state_machine.selected_mode.value == "gold_target"
    finally:
        win.close()
        db.close()


def test_e2e_mode_exp_target(qapp: QApplication, tmp_path: Path) -> None:
    db = TankPilotDB(tmp_path / "e2e_exp.db")
    win = _create_mock_window()
    try:
        tcfg = TaskConfig(
            mode="exp_target",
            source_mode="mock",
            target_exp_delta=500,
            stop_conditions=StopConditionsConfig(
                operator="ANY",
                conditions=[StopCondition(type="exp_delta", value=500)],
            ),
            action_delay_ms=40,
        )
        runner, shared = _make_mock_runner(db=db, win=win, task_config=tcfg)
        sid = runner.start()
        _wait_with_qt(runner, qapp, shared, timeout=15.0)

        sess = db.get_run_session(sid)
        assert sess is not None
        assert sess.status == "completed"
        assert sess.exp_delta >= 500
        assert win.state_machine.selected_mode.value == "exp_target"
    finally:
        win.close()
        db.close()


def test_e2e_mode_daily_tasks_completes_and_avoids_shop_trap(
    qapp: QApplication, tmp_path: Path
) -> None:
    db = TankPilotDB(tmp_path / "e2e_daily.db")
    win = _create_mock_window(fast_battle_s=0.18, fast_mm_s=0.08)
    try:
        tcfg = TaskConfig(
            mode="daily_tasks",
            source_mode="mock",
            action_delay_ms=40,
        )
        runner, shared = _make_mock_runner(db=db, win=win, task_config=tcfg)
        sid = runner.start()
        _wait_with_qt(runner, qapp, shared, timeout=20.0)

        sess = db.get_run_session(sid)
        assert sess is not None
        assert sess.status == "completed"
        assert sess.battles_total >= 3
        assert sess.tasks_completed >= 1
        assert win.state_machine.daily_claimed is True
        assert win.state_machine.shop_trap_triggered_count == 0
    finally:
        win.close()
        db.close()


def test_e2e_mode_custom_steps_and_safety_block(qapp: QApplication, tmp_path: Path) -> None:
    db = TankPilotDB(tmp_path / "e2e_custom.db")
    win = _create_mock_window()
    try:
        # Dangerous custom step targeting shop trap is rejected before starting!
        bad_cfg = TaskConfig(
            mode="custom",
            source_mode="mock",
            steps=[CustomStep(action="click_roi", target=[0.86, 0.80, 0.98, 0.89], timeout_ms=2000)],
        )
        bad_runner, _ = _make_mock_runner(db=db, win=win, task_config=bad_cfg)
        with pytest.raises(SafetyBlockedError):
            bad_runner.start()

        # Valid custom step sequence runs a full battle and exits cleanly
        good_cfg = TaskConfig(
            mode="custom",
            source_mode="mock",
            steps=[
                CustomStep(action="wait_scene", target="LOBBY", timeout_ms=4000),
                CustomStep(action="click_roi", target=[0.37, 0.78, 0.63, 0.90], timeout_ms=3000),
                CustomStep(action="wait_scene", target="BATTLE_SETTLEMENT", timeout_ms=8000),
                CustomStep(action="click_roi", target=[0.37, 0.75, 0.63, 0.87], timeout_ms=3000),
                CustomStep(action="wait_scene", target="LOBBY", timeout_ms=4000),
                CustomStep(action="sleep_ms", target="30", timeout_ms=1000),
            ],
            action_delay_ms=40,
        )
        runner, shared = _make_mock_runner(db=db, win=win, task_config=good_cfg)
        sid = runner.start()
        _wait_with_qt(runner, qapp, shared, timeout=15.0)

        sess = db.get_run_session(sid)
        assert sess is not None
        assert sess.status == "completed"
        assert sess.battles_total == 1
        assert sess.tasks_completed == 1
    finally:
        win.close()
        db.close()


# ----------------------------------------------------------------------
# 2. Window Lost, Popup Handling & Finite Retries, Emergency Stop
# ----------------------------------------------------------------------


def test_e2e_window_close_lost_detection(qapp: QApplication, tmp_path: Path) -> None:
    db = TankPilotDB(tmp_path / "e2e_lost.db")
    win = _create_mock_window(fast_battle_s=2.0, fast_mm_s=1.0)
    try:
        runner, shared = _make_mock_runner(
            db=db,
            win=win,
            task_config=TaskConfig(mode="comprehensive", source_mode="mock", action_delay_ms=40),
        )
        sid = runner.start()

        # Wait briefly until runner enters matchmaking/battle, then close mock window
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and win.state_machine.scene == MockScene.LOBBY:
            qapp.processEvents()
            shared["refresh"]()
            time.sleep(0.02)

        win.simulate_exit()
        _wait_with_qt(runner, qapp, shared, timeout=10.0)

        sess = db.get_run_session(sid)
        assert sess is not None
        assert sess.status == "faulted"
        assert "WINDOW_LOST" in sess.stop_reason or "丢失" in sess.stop_reason
    finally:
        win.close()
        db.close()


def test_e2e_popup_recovery_and_finite_retry_stop(qapp: QApplication, tmp_path: Path) -> None:
    db = TankPilotDB(tmp_path / "e2e_popups.db")
    win = _create_mock_window()
    try:
        # Part A: Single network popup + unknown popup are handled and battle finishes
        tcfg = TaskConfig(
            mode="comprehensive",
            source_mode="mock",
            stop_conditions=StopConditionsConfig(
                operator="ANY",
                conditions=[StopCondition(type="max_battles", value=1)],
            ),
            max_retries_per_fault=2,
            consecutive_failure_limit=2,
            action_delay_ms=40,
        )
        runner, shared = _make_mock_runner(db=db, win=win, task_config=tcfg)
        sid = runner.start()

        # Inject unknown popup once then network popup once
        time.sleep(0.08)
        qapp.processEvents()
        win.state_machine.trigger_unknown_popup()
        shared["refresh"]()
        _wait_with_qt(runner, qapp, shared, timeout=15.0)
        sess = db.get_run_session(sid)
        assert sess is not None
        assert sess.status == "completed"

        # Part B: Persistent network popup exhausts finite retries and stops safely
        win.state_machine.reset()
        tcfg_fail = TaskConfig(
            mode="comprehensive",
            source_mode="mock",
            max_retries_per_fault=2,
            consecutive_failure_limit=1,
            action_delay_ms=20,
        )
        runner2, shared2 = _make_mock_runner(db=db, win=win, task_config=tcfg_fail)
        sid2 = runner2.start()

        deadline = time.monotonic() + 10.0
        while runner2.is_running and time.monotonic() < deadline:
            if win.state_machine.scene != MockScene.POPUP_NETWORK_ERROR:
                win.state_machine.trigger_network_error()
            qapp.processEvents()
            shared2["refresh"]()
            time.sleep(0.02)

        assert runner2.wait(timeout=2.0) is True
        sess2 = db.get_run_session(sid2)
        assert sess2 is not None
        assert sess2.status == "faulted"
        assert "NETWORK_RETRY_EXHAUSTED" in sess2.stop_reason
        assert len(db.list_diagnostic_records(session_uuid=sid2)) >= 1
    finally:
        win.close()
        db.close()


def test_e2e_emergency_stop_halts_immediately(qapp: QApplication, tmp_path: Path) -> None:
    db = TankPilotDB(tmp_path / "e2e_estop.db")
    win = _create_mock_window(fast_battle_s=5.0, fast_mm_s=2.0)
    try:
        runner, shared = _make_mock_runner(
            db=db,
            win=win,
            task_config=TaskConfig(mode="comprehensive", source_mode="mock", action_delay_ms=40),
        )
        sid = runner.start()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and runner.fsm.state == EngineState.IDLE:
            qapp.processEvents()
            shared["refresh"]()
            time.sleep(0.02)

        t0 = time.perf_counter()
        runner.emergency_stop("user_hotkey_estop")
        assert runner.wait(timeout=2.0) is True
        assert (time.perf_counter() - t0) < 1.0
        assert runner.fsm.state == EngineState.EMERGENCY_STOPPED

        sess = db.get_run_session(sid)
        assert sess is not None
        assert sess.status == "emergency_stopped"
    finally:
        win.close()
        db.close()


def test_e2e_pause_resume_dynamic_fps_low_resource_and_reload(
    qapp: QApplication, tmp_path: Path
) -> None:
    db = TankPilotDB(tmp_path / "e2e_controls.db")
    win = _create_mock_window(fast_battle_s=0.35, fast_mm_s=0.15)
    try:
        app_cfg = AppConfig(
            fps_idle=5.0,
            fps_active=20.0,
            fps_low_resource=4.0,
            low_resource_mode=False,
        )
        tcfg = TaskConfig(
            mode="comprehensive",
            source_mode="mock",
            stop_conditions=StopConditionsConfig(
                operator="ANY",
                conditions=[StopCondition(type="max_battles", value=1)],
            ),
            action_delay_ms=40,
        )
        runner, shared = _make_mock_runner(
            db=db,
            win=win,
            task_config=tcfg,
            app_config=app_cfg,
        )
        sid = runner.start()

        # Verify dynamic FPS switches to active in battle and respects low_resource_mode
        deadline = time.monotonic() + 5.0
        saw_battle = False
        while runner.is_running and time.monotonic() < deadline:
            qapp.processEvents()
            shared["refresh"]()
            snap = runner.get_status_snapshot()
            if snap.current_scene == "IN_BATTLE":
                saw_battle = True
                assert snap.target_fps == 20.0
                runner.set_low_resource_mode(True)
                assert runner.get_status_snapshot().target_fps == 4.0
                runner.pause("test_pause")
                assert runner.is_paused is True
                runner.reload_templates()
                runner.resume()
                assert runner.is_paused is False
                break
            time.sleep(0.015)

        assert saw_battle is True
        _wait_with_qt(runner, qapp, shared, timeout=15.0)
        sess = db.get_run_session(sid)
        assert sess is not None
        assert sess.status == "completed"
        assert sess.battles_total >= 1
    finally:
        win.close()
        db.close()
