"""Unit tests for tankpilot.engine (FSM, LicenseGate, Timer, StopConditions, InputCtrl, Anomaly, Metrics)."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from tankpilot.capture.process_monitor import ProcessHealthStatus
from tankpilot.capture.window_finder import UIPI_ELEVATION_MESSAGE
from tankpilot.core.config import AppConfig, StopCondition, StopConditionsConfig, TaskConfig
from tankpilot.core.db import TankPilotDB
from tankpilot.core.license_gate import (
    LicenseCheckError,
    TestBypassGate,
    reset_license_gate,
    set_license_gate,
)
from tankpilot.engine import (
    AnomalyMonitor,
    EmergencyAbortedError,
    EngineState,
    InputController,
    InvalidTransitionError,
    ResourceMetricsCollector,
    RunMetricsSnapshot,
    ScheduledStartController,
    SafetyBlockedError,
    StopConditionEvaluator,
    TaskFSM,
    TaskRunner,
    Timer,
    UipiBlockedError,
    Win32SendInputAdapter,
    normalize_virtual_desktop_coords,
    safe_close_game_window,
)
from tankpilot.mock_game.state import MockGameConfig, MockGameStateMachine
from tankpilot.mock_game.window import render_snapshot_bgr
from tankpilot.vision.recognizer import SceneRecognizer
from tankpilot.vision.safety_guard import SafetyGuard
from tankpilot.vision.scaler import ResolutionScaler


@pytest.fixture(autouse=True)
def _clean_license_gate():
    reset_license_gate()
    yield
    reset_license_gate()


def _enable_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    set_license_gate(TestBypassGate("unit-test"))


# ----------------------------------------------------------------------
# 1. FSM & Fail-Closed LicenseGate
# ----------------------------------------------------------------------


def test_fsm_fail_closed_license_denial(monkeypatch: pytest.MonkeyPatch) -> None:
    fsm = TaskFSM()
    assert fsm.state == EngineState.IDLE

    # Unlicensed default gate denies active transitions
    with pytest.raises(LicenseCheckError):
        fsm.transition(EngineState.CHECKING_LICENSE)
    assert fsm.state == EngineState.IDLE

    _enable_bypass(monkeypatch)
    assert fsm.transition(EngineState.CHECKING_LICENSE) == EngineState.CHECKING_LICENSE
    assert fsm.transition(EngineState.FINDING_WINDOW) == EngineState.FINDING_WINDOW
    assert fsm.transition(EngineState.LOBBY) == EngineState.LOBBY

    # Revoking license mid-run immediately blocks next active transition
    reset_license_gate()
    with pytest.raises(LicenseCheckError):
        fsm.transition(EngineState.ENTERING_QUEUE)

    # Safe halt transitions remain allowed even when unlicensed
    assert fsm.transition(EngineState.STOPPING, reason="license_revoked") == EngineState.STOPPING
    assert fsm.transition(EngineState.IDLE) == EngineState.IDLE


def test_fsm_valid_and_invalid_transitions(monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_bypass(monkeypatch)
    fsm = TaskFSM()

    # Invalid jump from IDLE -> IN_BATTLE
    with pytest.raises(InvalidTransitionError):
        fsm.transition(EngineState.IN_BATTLE)

    # Full valid gameplay cycle across all core states
    for target in (
        EngineState.CHECKING_LICENSE,
        EngineState.FINDING_WINDOW,
        EngineState.LOBBY,
        EngineState.ENTERING_QUEUE,
        EngineState.MATCHMAKING,
        EngineState.IN_BATTLE,
        EngineState.BATTLE_SETTLEMENT,
        EngineState.CLAIMING_REWARDS,
        EngineState.HANDLING_POPUP,
        EngineState.RECOVERING,
        EngineState.PAUSED,
        EngineState.STOPPING,
        EngineState.IDLE,
    ):
        assert fsm.transition(target) == target

    assert len(fsm.history()) == 13


def test_task_runner_and_input_ctrl_deny_when_unlicensed(tmp_path: Path) -> None:
    db = TankPilotDB(tmp_path / "unlicensed.db")
    try:
        runner = TaskRunner(db=db)
        with pytest.raises(LicenseCheckError):
            runner.start()
        assert runner.is_running is False
        assert db.list_run_sessions() == []

        ctrl = InputController()
        with pytest.raises(LicenseCheckError):
            ctrl.click_physical(100, 100)
        with pytest.raises(LicenseCheckError):
            ctrl.press_key("space")
    finally:
        db.close()


# ----------------------------------------------------------------------
# 2. Dual Timer(limit, count) & Session-Only ScheduledStartController
# ----------------------------------------------------------------------


def test_dual_timer_requires_both_elapsed_and_min_checks() -> None:
    now = [0.0]
    timer = Timer(limit_seconds=5.0, min_checks=3, clock=lambda: now[0])
    timer.start()

    # Elapsed >= 5s, but only 1 check -> not reached
    now[0] = 6.0
    assert timer.reached() is False
    assert timer.check_count == 1

    # 2nd check -> still < min_checks
    assert timer.reached() is False
    assert timer.check_count == 2

    # 3rd check -> both elapsed >= 5s AND checks >= 3 -> reached
    assert timer.reached() is True
    assert timer.check_count == 3

    # Reverse order: 3 checks before limit_seconds -> not reached until time passes
    timer.reset()
    now[0] = 7.0
    assert timer.reached() is False
    assert timer.reached() is False
    assert timer.reached() is False
    now[0] = 12.5
    assert timer.reached() is True

    # reached_and_reset clears count & resets start
    timer.reset()
    now[0] = 20.0
    timer.reached()
    timer.reached()
    assert timer.reached_and_reset() is True
    assert timer.check_count == 0


def test_scheduled_start_controller_session_only() -> None:
    base = datetime(2026, 12, 24, 10, 0, 0)
    cur = [base]
    sched = ScheduledStartController(enabled=True, target_time_hhmm="10:05", now_fn=lambda: cur[0])
    target = sched.arm()
    assert target == datetime(2026, 12, 24, 10, 5, 0)
    assert sched.is_due() is False
    assert sched.seconds_until_trigger() == pytest.approx(300.0)

    # Past time wraps to next day
    sched_next = ScheduledStartController(enabled=True, target_time_hhmm="09:50", now_fn=lambda: cur[0])
    assert sched_next.arm() == datetime(2026, 12, 25, 9, 50, 0)

    # Advance to trigger time
    cur[0] = datetime(2026, 12, 24, 10, 5, 1)
    assert sched.is_due() is True
    abort = threading.Event()
    assert sched.wait_until_due(abort, poll_interval_s=0.02) is True

    # Abort cancels scheduled wait immediately
    cur[0] = base
    sched.arm()
    abort.set()
    assert sched.wait_until_due(abort, poll_interval_s=0.02) is False


# ----------------------------------------------------------------------
# 3. Stop Conditions AST (ANY / ALL across all 6 condition types)
# ----------------------------------------------------------------------


def test_stop_conditions_all_six_types_and_any_all_operators() -> None:
    cfg_any = StopConditionsConfig(
        operator="ANY",
        conditions=[
            StopCondition(type="duration_seconds", value=120),
            StopCondition(type="max_battles", value=5),
            StopCondition(type="gold_delta", value=500),
            StopCondition(type="exp_delta", value=800),
            StopCondition(type="tasks_completed", value=2),
            StopCondition(type="end_time_hhmm", value="22:30"),
        ],
    )
    ev_any = StopConditionEvaluator(
        cfg_any,
        started_at_local=datetime(2026, 12, 24, 21, 0, 0),
    )

    # None met
    res_none = ev_any.evaluate(
        RunMetricsSnapshot(
            duration_seconds=30,
            battles_total=1,
            gold_delta=100,
            exp_delta=200,
            tasks_completed=0,
            now_local=datetime(2026, 12, 24, 21, 10, 0),
        )
    )
    assert res_none.should_stop is False

    # Each individual condition triggers ANY
    assert ev_any.evaluate(RunMetricsSnapshot(duration_seconds=120, now_local=datetime(2026, 12, 24, 21, 2, 0))).should_stop is True
    assert ev_any.evaluate(RunMetricsSnapshot(battles_total=5, now_local=datetime(2026, 12, 24, 21, 2, 0))).should_stop is True
    assert ev_any.evaluate(RunMetricsSnapshot(gold_delta=500, now_local=datetime(2026, 12, 24, 21, 2, 0))).should_stop is True
    assert ev_any.evaluate(RunMetricsSnapshot(exp_delta=800, now_local=datetime(2026, 12, 24, 21, 2, 0))).should_stop is True
    assert ev_any.evaluate(RunMetricsSnapshot(tasks_completed=2, now_local=datetime(2026, 12, 24, 21, 2, 0))).should_stop is True
    assert ev_any.evaluate(RunMetricsSnapshot(now_local=datetime(2026, 12, 24, 22, 30, 0))).should_stop is True

    # ALL operator requires every condition to be satisfied
    cfg_all = StopConditionsConfig(
        operator="ALL",
        conditions=[
            StopCondition(type="max_battles", value=3),
            StopCondition(type="gold_delta", value=400),
            StopCondition(type="tasks_completed", value=1),
        ],
    )
    ev_all = StopConditionEvaluator(cfg_all)
    assert ev_all.evaluate(RunMetricsSnapshot(battles_total=3, gold_delta=400, tasks_completed=0)).should_stop is False
    res_all = ev_all.evaluate(RunMetricsSnapshot(battles_total=3, gold_delta=450, tasks_completed=1))
    assert res_all.should_stop is True
    assert len(res_all.matched_conditions) == 3

    # Overnight end_time_hhmm check
    ev_overnight = StopConditionEvaluator(
        StopConditionsConfig(operator="ANY", conditions=[StopCondition(type="end_time_hhmm", value="00:15")]),
        started_at_local=datetime(2026, 12, 24, 23, 50, 0),
    )
    assert ev_overnight.evaluate(RunMetricsSnapshot(now_local=datetime(2026, 12, 24, 23, 59, 0))).should_stop is False
    assert ev_overnight.evaluate(RunMetricsSnapshot(now_local=datetime(2026, 12, 25, 0, 15, 0))).should_stop is True


# ----------------------------------------------------------------------
# 4. InputController: SafetyGuard, VirtualDesktop, UIPI & Emergency Abort
# ----------------------------------------------------------------------


def test_virtual_desktop_normalization_multi_monitor() -> None:
    # Two 1920x1080 monitors where secondary monitor sits on the left (-1920..1920)
    bounds = (-1920, 0, 3840, 1080)
    assert normalize_virtual_desktop_coords(-1920, 0, bounds) == (0, 0)
    assert normalize_virtual_desktop_coords(1919, 1079, bounds) == (65535, 65535)
    mx, my = normalize_virtual_desktop_coords(0, 540, bounds)
    assert 32700 <= mx <= 32850
    assert 32700 <= my <= 32850


def test_input_ctrl_blocks_shop_trap_and_uipi_and_aborts_immediately(
    qapp: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_bypass(monkeypatch)
    recognizer = SceneRecognizer(source_mode="mock")
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    sm.trigger_shop_guard()
    shop_frame = render_snapshot_bgr(sm.snapshot(), 1920, 1080)

    sent_batches: list[list[tuple[int, int, int, int]]] = []

    def fake_send_ok(count: int, arr: object, cb_size: int) -> int:
        batch = []
        for i in range(count):
            inp = arr[i]  # type: ignore[index]
            if inp.type == 0:
                batch.append((inp.type, inp.union.mi.dx, inp.union.mi.dy, inp.union.mi.dwFlags))
            else:
                batch.append((inp.type, inp.union.ki.wVk, inp.union.ki.dwFlags, 0))
        sent_batches.append(batch)
        return count

    adapter = Win32SendInputAdapter(
        send_input_fn=fake_send_ok,
        get_last_error_fn=lambda: 0,
        client_to_screen_fn=lambda _h, x, y: (x + 100, y + 50),
        virtual_bounds_fn=lambda: (0, 0, 1920, 1080),
        uipi_check_fn=lambda _h: (True, ""),
    )
    ctrl = InputController(
        hwnd=12345,
        safety_guard=recognizer.safety_guard,
        scaler=recognizer.scaler,
        adapter=adapter,
        click_hold_seconds=0.01,
        key_hold_seconds=0.01,
    )

    # Shop trap blocked BEFORE any SendInput is called
    trap_roi = recognizer.registry.get_click_roi("popup_shop_confirm_trap")
    assert trap_roi is not None
    with pytest.raises(SafetyBlockedError):
        ctrl.click_roi(trap_roi, frame_size=(1920, 1080), frame_bgr=shop_frame)
    assert sent_batches == []

    # Safe click succeeds and routes through ClientToScreen + VirtualDesktop flags
    safe_roi = recognizer.registry.get_click_roi("popup_shop_cancel")
    assert safe_roi is not None
    ctrl.click_roi(safe_roi, frame_size=(1920, 1080), frame_bgr=shop_frame, target_name="popup_shop_cancel")
    assert len(sent_batches) == 2  # mouse down + mouse up
    assert sent_batches[0][0][3] & 0xC000 == 0xC000  # ABSOLUTE | VIRTUALDESK

    # UIPI SendInput==0 / GetLastError==5 raises UipiBlockedError with exact diagnostic
    uipi_adapter = Win32SendInputAdapter(
        send_input_fn=lambda _c, _a, _s: 0,
        get_last_error_fn=lambda: 5,
        client_to_screen_fn=lambda _h, x, y: (x, y),
        virtual_bounds_fn=lambda: (0, 0, 1920, 1080),
        uipi_check_fn=lambda _h: (True, ""),
    )
    ctrl.set_adapter(uipi_adapter)
    with pytest.raises(UipiBlockedError) as exc_info:
        ctrl.click_physical(960, 540)
    assert str(exc_info.value) == UIPI_ELEVATION_MESSAGE

    # Emergency abort cancels sleep immediately AND releases held keys/buttons
    ctrl.set_adapter(adapter)
    sent_batches.clear()
    adapter.key_down(12345, 0x20, "space")
    ctrl._held_vks[0x20] = "space"  # simulate held key mid-action
    ctrl._held_mouse_buttons["left"] = (500, 500)

    # Even if license is revoked mid-action, emergency_abort must still release held keys/buttons
    reset_license_gate()

    t0 = time.perf_counter()

    def trigger_abort() -> None:
        time.sleep(0.05)
        released = ctrl.emergency_abort()
        assert released == {"released_keys": 1, "released_buttons": 1}

    t = threading.Thread(target=trigger_abort)
    t.start()
    with pytest.raises(EmergencyAbortedError):
        ctrl.interruptible_sleep(5.0)
    t.join(timeout=2.0)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.5
    # Verify key-up and mouse-up release events were sent even while unlicensed
    assert any(b[0][0] == 1 and b[0][2] == 0x0002 for b in sent_batches)
    assert any(b[0][0] == 0 and (b[0][3] & 0x0004) for b in sent_batches)

    # Low-level adapter active actions remain blocked while unlicensed
    with pytest.raises(LicenseCheckError):
        adapter.mouse_move_client(12345, 10, 10)
    with pytest.raises(LicenseCheckError):
        adapter.mouse_down_client(12345, 10, 10)
    with pytest.raises(LicenseCheckError):
        adapter.key_down(12345, 0x20, "space")


# ----------------------------------------------------------------------
# 5. AnomalyMonitor, Safe WM_CLOSE & Real ResourceMetricsCollector
# ----------------------------------------------------------------------


def test_anomaly_finite_retries_and_diagnostic_quota(tmp_path: Path) -> None:
    db = TankPilotDB(tmp_path / "diag.db")
    diag_dir = tmp_path / "diags"
    try:
        sess = db.create_run_session(mode="comprehensive", source_mode="mock")
        mon = AnomalyMonitor(
            max_retries_per_fault=2,
            consecutive_failure_limit=2,
            no_progress_timeout_seconds=10.0,
            diagnostic_screenshot_enabled=True,
            diagnostic_max_mb=1,
            diagnostics_dir=diag_dir,
            db=db,
        )

        # Process exit -> immediate fault_stop
        dec_exit = mon.evaluate_process_health(
            ProcessHealthStatus(
                healthy=False,
                reason_code="process_exited",
                message="目标游戏进程已退出",
                window_exists=False,
                process_alive=False,
                minimized=False,
                minimized_duration_s=0.0,
                uipi_accessible=True,
            )
        )
        assert dec_exit.disposition == "fault_stop"

        # UIPI -> immediate pause
        dec_uipi = mon.evaluate_process_health(
            ProcessHealthStatus(
                healthy=False,
                reason_code="uipi_restricted",
                message=UIPI_ELEVATION_MESSAGE,
                window_exists=True,
                process_alive=True,
                minimized=False,
                minimized_duration_s=0.0,
                uipi_accessible=False,
            )
        )
        assert dec_uipi.disposition == "pause"

        # Finite capture retries (2 retries then fault_stop)
        assert mon.evaluate_capture_failure("e1").disposition == "recover"
        assert mon.evaluate_capture_failure("e2").disposition == "recover"
        dec_exhausted = mon.evaluate_capture_failure("e3")
        assert dec_exhausted.disposition in ("pause", "fault_stop")

        # Diagnostic screenshot saved & quota enforced
        frame = np.full((240, 320, 3), 80, dtype=np.uint8)
        shot = mon.save_diagnostic_snapshot(
            session_uuid=sess.session_uuid,
            error_code="TEST_DIAG",
            message="diag test",
            frame_bgr=frame,
        )
        assert shot is not None and shot.is_file()
        assert len(db.list_diagnostic_records(session_uuid=sess.session_uuid)) == 1
    finally:
        db.close()


def test_safe_close_uses_only_wm_close() -> None:
    calls: list[tuple[int, int, int, int]] = []
    alive = [True]

    def fake_post(hwnd: int, msg: int, wp: int, lp: int) -> bool:
        calls.append((hwnd, msg, wp, lp))
        alive[0] = False
        return True

    ok = safe_close_game_window(
        9999,
        wait_timeout_s=0.5,
        post_message_fn=fake_post,
        is_window_fn=lambda _h: alive[0],
    )
    assert ok is True
    assert calls == [(9999, 0x0010, 0, 0)]


def test_real_psutil_metrics_collector() -> None:
    collector = ResourceMetricsCollector()
    try:
        sample = collector.sample(
            capture_fps=14.5,
            capture_latency_ms=3.2,
            recognize_latency_ms=8.1,
            ocr_latency_ms=4.5,
        )
        assert sample.memory_rss_mb > 5.0
        assert sample.handle_count > 0
        assert sample.thread_count >= 1
        assert sample.cpu_percent >= 0.0
        assert sample.capture_fps == 14.5
        assert sample.gpu_status in ("可用", "不可用")
        if sample.gpu_status == "不可用":
            assert sample.gpu_usage_percent is None
        else:
            assert sample.gpu_usage_percent is not None
            assert 0.0 <= sample.gpu_usage_percent <= 100.0
    finally:
        collector.close()
