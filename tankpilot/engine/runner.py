"""TaskRunner: non-blocking background FSM loop, SQLite persistence, dynamic FPS, and safe close."""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import numpy as np

from tankpilot.capture.base import CaptureAccessDeniedError, CaptureError, FramePacket
from tankpilot.capture.manager import CaptureManager
from tankpilot.capture.process_monitor import ProcessHealthStatus, ProcessMonitor
from tankpilot.capture.window_finder import (
    find_game_window,
    inspect_window,
    title_patterns_for_source_mode,
)
from tankpilot.core.config import AppConfig, TaskConfig
from tankpilot.core.db import TankPilotDB
from tankpilot.core.license_gate import LicenseCheckError, get_license_gate
from tankpilot.core.models import BattleResult, RunSession, SessionStatus
from tankpilot.engine.anomaly import AnomalyDecision, AnomalyMonitor
from tankpilot.engine.fsm import EngineState, SAFE_HALT_STATES, TaskFSM
from tankpilot.engine.input_ctrl import (
    EmergencyAbortedError,
    InputController,
    SafetyBlockedError,
    UipiBlockedError,
)
from tankpilot.engine.metrics import MetricsSample, ResourceMetricsCollector
from tankpilot.engine.modes import BaseTaskMode, ModeContext, create_mode
from tankpilot.engine.stop_conditions import RunMetricsSnapshot, StopConditionEvaluator
from tankpilot.engine.timer import ScheduledStartController
from tankpilot.vision.recognizer import HudNumbers, SceneRecognitionResult, SceneRecognizer

logger = logging.getLogger(__name__)

WM_CLOSE = 0x0010

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.restype = wintypes.BOOL


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def safe_close_game_window(
    hwnd: int,
    *,
    wait_timeout_s: float = 5.0,
    post_message_fn: Callable[[int, int, int, int], bool] | None = None,
    is_window_fn: Callable[[int], bool] | None = None,
) -> bool:
    """Close target game window gracefully using ONLY WM_CLOSE (never TerminateProcess/injection)."""
    target = int(hwnd)
    if target <= 0:
        return False

    post_fn = post_message_fn or (
        lambda h, msg, wp, lp: bool(_user32.PostMessageW(wintypes.HWND(h), msg, wp, lp))
    )
    exists_fn = is_window_fn or (lambda h: bool(_user32.IsWindow(wintypes.HWND(h))))

    if not exists_fn(target):
        return True

    posted = post_fn(target, WM_CLOSE, 0, 0)
    if not posted:
        return False

    deadline = time.monotonic() + max(0.2, float(wait_timeout_s))
    while time.monotonic() < deadline:
        if not exists_fn(target):
            return True
        time.sleep(0.05)
    return not exists_fn(target)


@dataclass(frozen=True, slots=True)
class RunnerStatusSnapshot:
    """Thread-safe status snapshot consumed by UI ViewModels and tests."""

    state: str
    mode: str
    source_mode: str
    session_uuid: str | None
    is_running: bool
    is_paused: bool
    is_waiting_schedule: bool
    scheduled_remaining_s: float
    current_scene: str
    scene_confidence: float
    battles_total: int
    battles_win: int
    battles_loss: int
    gold_delta: int
    exp_delta: int
    tasks_completed: int
    duration_seconds: float
    target_fps: float
    stop_reason: str
    last_error: str
    metrics: MetricsSample | None


class TaskRunner:
    """Non-blocking background task engine orchestrating Capture, Vision, FSM, Modes, and DB."""

    def __init__(
        self,
        *,
        db: TankPilotDB,
        app_config: AppConfig | None = None,
        task_config: TaskConfig | None = None,
        preset_name: str = "",
        recognizer: SceneRecognizer | None = None,
        capture_manager: CaptureManager | None = None,
        input_ctrl: InputController | None = None,
        process_monitor: ProcessMonitor | None = None,
        metrics_collector: ResourceMetricsCollector | None = None,
        frame_provider: Callable[[], FramePacket | np.ndarray | None] | None = None,
        window_health_provider: Callable[[], ProcessHealthStatus] | None = None,
        window_closer: Callable[[], bool] | None = None,
        on_status_changed: Callable[[RunnerStatusSnapshot], None] | None = None,
        on_run_finished: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.db = db
        self.app_config = (app_config or AppConfig()).validate()
        self.task_config = (task_config or TaskConfig(source_mode=self.app_config.source_mode)).validate()
        self.preset_name = preset_name

        self.recognizer = recognizer or SceneRecognizer(source_mode=self.task_config.source_mode)
        self.capture_manager = capture_manager or CaptureManager(
            backend_mode=self.app_config.capture_backend,
            fps_idle=self.app_config.fps_idle,
            fps_active=self.app_config.fps_active,
            fps_low_resource=self.app_config.fps_low_resource,
            low_resource_mode=self.app_config.low_resource_mode,
        )
        self.input_ctrl = input_ctrl or InputController(
            safety_guard=self.recognizer.safety_guard,
            scaler=self.recognizer.scaler,
        )
        self.input_ctrl.set_safety_guard(self.recognizer.safety_guard)

        self.process_monitor = process_monitor or ProcessMonitor()
        self.metrics_collector = metrics_collector or ResourceMetricsCollector()
        self._frame_provider = frame_provider
        self._window_health_provider = window_health_provider
        self._window_closer = window_closer
        self._on_status_changed = on_status_changed
        self._on_run_finished = on_run_finished

        self.fsm = TaskFSM(EngineState.IDLE)
        self.scheduler = ScheduledStartController(
            enabled=self.task_config.scheduled_start.enabled,
            target_time_hhmm=self.task_config.scheduled_start.target_time_hhmm,
        )
        self.anomaly = AnomalyMonitor(
            max_retries_per_fault=self.task_config.max_retries_per_fault,
            consecutive_failure_limit=self.task_config.consecutive_failure_limit,
            no_progress_timeout_seconds=self.task_config.no_progress_timeout_seconds,
            diagnostic_screenshot_enabled=self.app_config.diagnostic_screenshot_enabled,
            diagnostic_max_mb=self.app_config.diagnostic_quota_mb,
            db=self.db,
        )

        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._emergency_event = threading.Event()
        self._running: bool = False
        self._thread: threading.Thread | None = None

        self._session: RunSession | None = None
        self._session_uuid: str | None = None
        self._started_mono: float = 0.0
        self._hwnd: int = 0
        self._current_scene: str = "UNKNOWN"
        self._scene_confidence: float = 0.0
        self._stop_reason: str = ""
        self._last_error: str = ""
        self._is_waiting_schedule: bool = False
        self._last_metrics: MetricsSample | None = None

        self._battles_total: int = 0
        self._battles_win: int = 0
        self._battles_loss: int = 0
        self._gold_delta: int = 0
        self._exp_delta: int = 0
        self._tasks_completed: int = 0

        self._battle_started_iso: str | None = None
        self._battle_started_mono: float | None = None
        self._settlement_recorded: bool = False
        self._last_known_gold: int | None = None
        self._last_known_exp: int | None = None
        self._mode_impl: BaseTaskMode | None = None
        self._complete_reason_from_mode: str = ""
        self._last_metrics_sample_ts: float = 0.0

    # ------------------------------------------------------------------
    # Properties & public control API
    # ------------------------------------------------------------------
    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running and self._thread is not None and self._thread.is_alive()

    @property
    def is_paused(self) -> bool:
        return self._pause_event.is_set() or self.fsm.state == EngineState.PAUSED

    @property
    def session_uuid(self) -> str | None:
        with self._lock:
            return self._session_uuid

    def set_low_resource_mode(self, enabled: bool) -> None:
        with self._lock:
            self.app_config.low_resource_mode = bool(enabled)
            self.capture_manager.set_low_resource_mode(bool(enabled))

    def reload_templates(self) -> None:
        """Hot-reload templates for active source_mode and refresh SafetyGuard."""
        with self._lock:
            self.recognizer.reload_templates(source_mode=self.task_config.source_mode)
            self.input_ctrl.set_safety_guard(self.recognizer.safety_guard)

    def start(
        self,
        *,
        task_config: TaskConfig | None = None,
        preset_name: str | None = None,
        hwnd: int = 0,
    ) -> str:
        """Validate LicenseGate and start non-blocking background execution thread."""
        # Fail-closed gate check BEFORE launching any execution thread
        get_license_gate().require_valid()

        with self._lock:
            if self._running:
                raise RuntimeError("TaskRunner is already running")
            if self._thread is not None and self._thread.is_alive():
                self._thread.join(timeout=0.5)
                if self._thread.is_alive():
                    raise RuntimeError("TaskRunner is already running")

            if task_config is not None:
                self.task_config = task_config.validate()
            if preset_name is not None:
                self.preset_name = preset_name

            if self.recognizer.registry.source_mode != self.task_config.source_mode:
                self.recognizer.switch_source_mode(self.task_config.source_mode)
                self.input_ctrl.set_safety_guard(self.recognizer.safety_guard)

            mode_impl = create_mode(self.task_config)
            mode_impl.validate_config(self.recognizer.safety_guard)
            self._mode_impl = mode_impl

            self.fsm = TaskFSM(EngineState.IDLE)
            self.fsm.transition(EngineState.CHECKING_LICENSE, reason="runner:start")

            self.scheduler.configure(
                enabled=self.task_config.scheduled_start.enabled,
                target_time_hhmm=self.task_config.scheduled_start.target_time_hhmm,
            )
            self.anomaly = AnomalyMonitor(
                max_retries_per_fault=self.task_config.max_retries_per_fault,
                consecutive_failure_limit=self.task_config.consecutive_failure_limit,
                no_progress_timeout_seconds=self.task_config.no_progress_timeout_seconds,
                diagnostic_screenshot_enabled=self.app_config.diagnostic_screenshot_enabled,
                diagnostic_max_mb=self.app_config.diagnostic_quota_mb,
                db=self.db,
            )
            self.input_ctrl.reset_abort()
            self._stop_event.clear()
            self._pause_event.clear()
            self._emergency_event.clear()

            self._hwnd = int(hwnd)
            if self._hwnd > 0:
                self.input_ctrl.set_hwnd(self._hwnd)

            self._battles_total = 0
            self._battles_win = 0
            self._battles_loss = 0
            self._gold_delta = 0
            self._exp_delta = 0
            self._tasks_completed = 0
            self._battle_started_iso = None
            self._battle_started_mono = None
            self._settlement_recorded = False
            self._last_known_gold = None
            self._last_known_exp = None
            self._current_scene = "UNKNOWN"
            self._scene_confidence = 0.0
            self._stop_reason = ""
            self._last_error = ""
            self._complete_reason_from_mode = ""
            self._started_mono = time.monotonic()

            session = self.db.create_run_session(
                mode=self.task_config.mode,
                source_mode=self.task_config.source_mode,
                preset_name=self.preset_name,
                status="running",
            )
            self._session = session
            self._session_uuid = session.session_uuid

            self._running = True
            self._thread = threading.Thread(
                target=self._run_loop,
                name=f"TankPilotRunner-{session.session_uuid[:8]}",
                daemon=True,
            )
            self._thread.start()
            return session.session_uuid

    def pause(self, reason: str = "user_pause") -> None:
        with self._lock:
            self._pause_event.set()
            self.input_ctrl.release_held_inputs()
            if self.fsm.state not in (EngineState.IDLE, EngineState.STOPPING, EngineState.EMERGENCY_STOPPED, EngineState.FAULTED):
                self.fsm.force_halt(EngineState.PAUSED, reason=reason)
            if self._session_uuid is not None:
                try:
                    self.db.update_run_session(
                        self._session_uuid,
                        status="paused",
                        duration_seconds=self._elapsed_seconds(),
                    )
                except Exception:
                    pass
        self._emit_status()

    def resume(self) -> None:
        get_license_gate().require_valid()
        with self._lock:
            self._pause_event.clear()
            self.anomaly.mark_progress(now=time.monotonic())
            if self.fsm.state == EngineState.PAUSED:
                self.fsm.transition(EngineState.FINDING_WINDOW, reason="user_resume")
            if self._session_uuid is not None:
                try:
                    self.db.update_run_session(self._session_uuid, status="running")
                except Exception:
                    pass
        self._emit_status()

    def stop(self, reason: str = "user_stop") -> None:
        with self._lock:
            if not self._stop_reason:
                self._stop_reason = reason
            self._stop_event.set()
            self._pause_event.clear()
            self.input_ctrl.release_held_inputs()
            self.scheduler.cancel()
            if self.fsm.state not in (EngineState.IDLE, EngineState.EMERGENCY_STOPPED, EngineState.FAULTED):
                self.fsm.force_halt(EngineState.STOPPING, reason=reason)

    def emergency_stop(self, reason: str = "emergency_stop") -> dict[str, int]:
        """Immediately abort pending actions/waits, release held inputs, and halt runner."""
        with self._lock:
            self._stop_reason = reason
            self._emergency_event.set()
            self._stop_event.set()
            self._pause_event.clear()
            self.scheduler.cancel()
            released = self.input_ctrl.emergency_abort()
            self.fsm.force_halt(EngineState.EMERGENCY_STOPPED, reason=reason)
        self._emit_status()
        return released

    def wait(self, timeout: float | None = None) -> bool:
        thread = self._thread
        if thread is None:
            return True
        thread.join(timeout=timeout)
        return not thread.is_alive()

    def get_status_snapshot(self) -> RunnerStatusSnapshot:
        with self._lock:
            return RunnerStatusSnapshot(
                state=self.fsm.state.value,
                mode=self.task_config.mode,
                source_mode=self.task_config.source_mode,
                session_uuid=self._session_uuid,
                is_running=self.is_running,
                is_paused=self.is_paused,
                is_waiting_schedule=self._is_waiting_schedule,
                scheduled_remaining_s=self.scheduler.seconds_until_trigger() if self._is_waiting_schedule else 0.0,
                current_scene=self._current_scene,
                scene_confidence=self._scene_confidence,
                battles_total=self._battles_total,
                battles_win=self._battles_win,
                battles_loss=self._battles_loss,
                gold_delta=self._gold_delta,
                exp_delta=self._exp_delta,
                tasks_completed=self._tasks_completed,
                duration_seconds=self._elapsed_seconds(),
                target_fps=self.capture_manager.fps_controller.target_fps,
                stop_reason=self._stop_reason,
                last_error=self._last_error,
                metrics=self._last_metrics,
            )

    # ------------------------------------------------------------------
    # Internal orchestration loop
    # ------------------------------------------------------------------
    def _elapsed_seconds(self) -> float:
        if self._started_mono <= 0.0:
            return 0.0
        return max(0.0, time.monotonic() - self._started_mono)

    def _emit_status(self) -> None:
        cb = self._on_status_changed
        if cb is not None:
            try:
                cb(self.get_status_snapshot())
            except Exception as exc:
                logger.debug("Status callback error: %s", exc)

    def _sample_metrics(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_metrics_sample_ts) < 0.5:
            return
        self._last_metrics_sample_ts = now
        cap_stats = self.capture_manager.stats
        rec_stats = self.recognizer.stats.snapshot()
        self._last_metrics = self.metrics_collector.sample(
            capture_fps=cap_stats.fps,
            capture_latency_ms=cap_stats.avg_latency_ms,
            recognize_latency_ms=rec_stats.avg_recognize_ms,
            ocr_latency_ms=rec_stats.avg_ocr_ms,
        )

    def _sync_rebound_hwnd(self, new_hwnd: int, *, source: str) -> None:
        target = int(new_hwnd)
        if target <= 0 or target == self._hwnd:
            return
        old_hwnd = self._hwnd
        self.input_ctrl.release_held_inputs()
        self._hwnd = target
        self.input_ctrl.set_hwnd(target)
        if self.process_monitor.hwnd != target:
            self.process_monitor.attach(target)
        if self._frame_provider is None and self.capture_manager.hwnd != target:
            try:
                self.capture_manager.attach(target)
            except CaptureError as exc:
                logger.warning("CaptureManager rebind attach failed (%s -> %s): %s", old_hwnd, target, exc)
        logger.info("Synced rebound target HWND via %s: %s -> %s", source, old_hwnd, target)

    def _ensure_target_attached(self) -> bool:
        if self._frame_provider is not None:
            return True

        if self._hwnd <= 0:
            hints = (
                [self.app_config.window_title_hint]
                if self.app_config.window_title_hint.strip()
                else title_patterns_for_source_mode(self.task_config.source_mode)
            )
            win = find_game_window(title_patterns=hints)
            if win is None:
                return False
            self._hwnd = win.hwnd

        self.input_ctrl.set_hwnd(self._hwnd)
        if self.process_monitor.hwnd != self._hwnd:
            self.process_monitor.attach(self._hwnd)
        if self.capture_manager.hwnd != self._hwnd:
            self.capture_manager.attach(self._hwnd)
        return True

    def _capture_next_frame(self) -> FramePacket | None:
        if self._frame_provider is not None:
            res = self._frame_provider()
            if res is None:
                return None
            if isinstance(res, FramePacket):
                return res
            h, w = res.shape[:2]
            return FramePacket(
                image=res,
                timestamp=time.monotonic(),
                width=w,
                height=h,
                dpi=96,
                scaling=1.0,
                backend="provider",
            )
        return self.capture_manager.capture_frame(respect_fps=False)

    def _check_window_health(self) -> ProcessHealthStatus | None:
        if self._window_health_provider is not None:
            return self._window_health_provider()
        if self._hwnd <= 0 and self._frame_provider is not None:
            return None
        return self.process_monitor.check()

    def _apply_anomaly_decision(self, decision: AnomalyDecision, frame_bgr: np.ndarray | None = None) -> bool:
        """Apply an AnomalyDecision. Returns True if main loop should continue skipping normal mode step."""
        if decision.disposition == "none":
            return False

        self._last_error = decision.message
        if decision.save_diagnostic:
            self.anomaly.save_diagnostic_snapshot(
                session_uuid=self._session_uuid,
                error_code=decision.error_code,
                message=decision.message,
                frame_bgr=frame_bgr,
            )

        if decision.disposition == "retry_popup":
            if self.fsm.can_transition(EngineState.HANDLING_POPUP):
                self.fsm.transition(EngineState.HANDLING_POPUP, reason=decision.error_code)
            if decision.action_target:
                roi = self.recognizer.registry.get_click_roi(decision.action_target)
                if roi is not None and frame_bgr is not None:
                    fh, fw = frame_bgr.shape[:2]
                    self.input_ctrl.click_roi(
                        roi,
                        frame_size=(fw, fh),
                        frame_bgr=frame_bgr,
                        target_name=decision.action_target,
                    )
            return True

        if decision.disposition == "recover":
            if self.fsm.can_transition(EngineState.RECOVERING):
                self.fsm.transition(EngineState.RECOVERING, reason=decision.error_code)
            return True

        if decision.disposition == "pause":
            self.pause(reason=f"{decision.error_code}: {decision.message}")
            return True

        if decision.disposition in ("stop", "fault_stop"):
            self._stop_reason = f"{decision.error_code}: {decision.message}"
            self._stop_event.set()
            self.fsm.force_halt(
                EngineState.FAULTED if decision.disposition == "fault_stop" else EngineState.STOPPING,
                reason=self._stop_reason,
            )
            return True

        return False

    def _track_battle_and_hud(
        self,
        recognition: SceneRecognitionResult,
        frame_bgr: np.ndarray,
    ) -> HudNumbers | None:
        scene = recognition.scene
        need_hud = scene in ("LOBBY", "IN_BATTLE", "BATTLE_SETTLEMENT", "DAILY_TASKS")
        hud = recognition.hud
        if need_hud and hud is None:
            hud = self.recognizer.read_hud_numbers(
                frame_bgr,
                scene=scene,
                prefer_fast_digits=(self.task_config.source_mode == "mock"),
            )

        if hud is not None:
            if hud.gold is not None:
                self._last_known_gold = hud.gold
            if hud.exp is not None:
                self._last_known_exp = hud.exp

        if scene == "IN_BATTLE":
            if self._battle_started_iso is None:
                self._battle_started_iso = _utc_now_iso()
                self._battle_started_mono = time.monotonic()
            self._settlement_recorded = False

        if scene == "BATTLE_SETTLEMENT" and not self._settlement_recorded:
            ended_iso = _utc_now_iso()
            started_iso = self._battle_started_iso or ended_iso
            dur = (
                max(0.1, time.monotonic() - self._battle_started_mono)
                if self._battle_started_mono is not None
                else 0.5
            )
            outcome_txt = (hud.settlement_result or "").upper() if hud else ""
            if "VICTORY" in outcome_txt:
                result: BattleResult = "win"
            elif "DEFEAT" in outcome_txt:
                result = "loss"
            else:
                result = "unknown"

            g_delta = int(hud.settlement_gold_delta) if (hud and hud.settlement_gold_delta is not None) else 0
            e_delta = int(hud.settlement_exp_delta) if (hud and hud.settlement_exp_delta is not None) else 0

            if self._session_uuid is not None:
                self.db.record_battle(
                    self._session_uuid,
                    started_at=started_iso,
                    ended_at=ended_iso,
                    duration_seconds=dur,
                    result=result,
                    gold_delta=g_delta,
                    exp_delta=e_delta,
                    source_mode=self.task_config.source_mode,
                    confidence=recognition.confidence,
                )

            self._battles_total += 1
            if result == "win":
                self._battles_win += 1
            elif result == "loss":
                self._battles_loss += 1
            self._gold_delta += g_delta
            self._exp_delta += e_delta

            self._settlement_recorded = True
            self._battle_started_iso = None
            self._battle_started_mono = None
            self.anomaly.mark_progress(("battle_settled", self._battles_total))

        return hud

    def _increment_tasks(self, delta: int) -> None:
        if delta <= 0:
            return
        self._tasks_completed += int(delta)
        if self._session_uuid is not None:
            self.db.increment_session_tasks(self._session_uuid, int(delta))
        self.anomaly.mark_progress(("task", self._tasks_completed))

    def _request_mode_complete(self, reason: str) -> None:
        self._complete_reason_from_mode = reason
        self._stop_reason = reason
        self._stop_event.set()

    def _run_loop(self) -> None:
        final_status: SessionStatus = "stopped"
        started_local = datetime.now()
        evaluator = StopConditionEvaluator(
            self.task_config.stop_conditions,
            started_at_local=started_local,
        )

        try:
            # 1. Optional session-only scheduled start wait
            if self.scheduler.enabled:
                self._is_waiting_schedule = True
                self.scheduler.arm(started_local)
                self._emit_status()
                due = self.scheduler.wait_until_due(self._stop_event, poll_interval_s=0.1)
                self._is_waiting_schedule = False
                if not due or self._stop_event.is_set() or self._emergency_event.is_set():
                    final_status = "emergency_stopped" if self._emergency_event.is_set() else "stopped"
                    self._stop_reason = self._stop_reason or "scheduled_start_cancelled"
                    return

            # 2. Enter FINDING_WINDOW
            get_license_gate().require_valid()
            self.fsm.transition(EngineState.FINDING_WINDOW, reason="runner:finding_window")
            self._emit_status()

            assert self._mode_impl is not None
            while not self._stop_event.is_set() and not self._emergency_event.is_set():
                # Always enforce fail-closed LicenseGate on every loop tick
                get_license_gate().require_valid()

                if self._pause_event.is_set():
                    self._sample_metrics()
                    self._emit_status()
                    time.sleep(0.05)
                    continue

                # Check stop conditions AST
                eval_res = evaluator.evaluate(
                    RunMetricsSnapshot(
                        duration_seconds=self._elapsed_seconds(),
                        battles_total=self._battles_total,
                        gold_delta=self._gold_delta,
                        exp_delta=self._exp_delta,
                        tasks_completed=self._tasks_completed,
                    )
                )
                if eval_res.should_stop:
                    self._stop_reason = eval_res.reason
                    final_status = "completed"
                    self.fsm.force_halt(EngineState.STOPPING, reason=eval_res.reason)
                    break

                # Attach window if needed
                if not self._ensure_target_attached():
                    dec = self.anomaly.evaluate_capture_failure("未找到目标游戏窗口")
                    if self._apply_anomaly_decision(dec):
                        if self._stop_event.is_set():
                            final_status = "faulted" if self.fsm.state == EngineState.FAULTED else "stopped"
                            break
                    time.sleep(0.2)
                    continue

                # Check process/window health
                health = self._check_window_health()
                if health is not None:
                    if health.rebound and health.window_info is not None:
                        self._sync_rebound_hwnd(health.window_info.hwnd, source="process_monitor")
                    if not health.healthy:
                        dec = self.anomaly.evaluate_process_health(health)
                        if self._apply_anomaly_decision(dec):
                            if self._stop_event.is_set():
                                final_status = "faulted" if self.fsm.state == EngineState.FAULTED else "stopped"
                                break
                            continue

                # Capture frame
                try:
                    packet = self._capture_next_frame()
                except CaptureAccessDeniedError as exc:
                    dec = self.anomaly.handle_uipi_error(str(exc))
                    self._apply_anomaly_decision(dec)
                    continue
                except CaptureError as exc:
                    dec = self.anomaly.evaluate_capture_failure(str(exc))
                    if self._apply_anomaly_decision(dec):
                        if self._stop_event.is_set():
                            final_status = "faulted"
                            break
                    time.sleep(0.1)
                    continue

                if self._frame_provider is None and self.capture_manager.hwnd > 0 and self.capture_manager.hwnd != self._hwnd:
                    self._sync_rebound_hwnd(self.capture_manager.hwnd, source="capture_manager")

                if packet is None:
                    dec = self.anomaly.evaluate_capture_failure("捕获帧为空")
                    if self._apply_anomaly_decision(dec):
                        if self._stop_event.is_set():
                            final_status = "faulted"
                            break
                    time.sleep(0.05)
                    continue

                self.anomaly.update_last_frame(packet.image)

                # Recognize scene
                rec = self.recognizer.recognize_scene(
                    packet.image,
                    dpi_percent=int(round(packet.scaling * 100)) if packet.scaling > 0 else 100,
                    read_hud=True,
                    prefer_fast_digits=(self.task_config.source_mode == "mock"),
                )
                self._current_scene = rec.scene
                self._scene_confidence = rec.confidence
                self.capture_manager.set_scene_state(rec.scene)

                # In real mode, recognize non-interactive loading/loadout transitions so
                # 10-15s map/lobby loading screens do not falsely trip unknown_scene_patience.
                if (
                    self.task_config.source_mode == "real"
                    and rec.is_unknown
                    and rec.resolution_check.supported
                ):
                    from tankpilot.vision.regular import transition_phase

                    trans = transition_phase(packet.image)
                    if trans is not None:
                        self.input_ctrl.release_held_inputs()
                        self._current_scene = trans
                        self._scene_confidence = 0.90
                        self.anomaly.mark_progress((trans, self._battles_total))
                        self._sample_metrics()
                        self._emit_status()
                        interval = self.capture_manager.fps_controller.min_interval_seconds
                        self._stop_event.wait(timeout=min(0.5, max(0.05, interval)))
                        continue

                if self.fsm.state == EngineState.FINDING_WINDOW and not rec.is_unknown and not rec.is_popup:
                    target_init = {
                        "LOBBY": EngineState.LOBBY,
                        "MODE_SELECT": EngineState.LOBBY,
                        "MATCHMAKING": EngineState.MATCHMAKING,
                        "IN_BATTLE": EngineState.IN_BATTLE,
                        "BATTLE_SETTLEMENT": EngineState.BATTLE_SETTLEMENT,
                        "DAILY_TASKS": EngineState.CLAIMING_REWARDS,
                    }.get(rec.scene, EngineState.LOBBY)
                    self.fsm.transition(target_init, reason=f"initial_scene:{rec.scene}")

                # Track meaningful progress (scene / HUD / battle counter)
                hud = self._track_battle_and_hud(rec, packet.image)
                if not rec.is_unknown and not rec.is_popup:
                    self.anomaly.mark_progress(
                        (
                            rec.scene,
                            self._battles_total,
                            self._tasks_completed,
                            hud.gold if hud else None,
                            hud.exp if hud else None,
                            round(hud.battle_timer_s, 1) if (hud and hud.battle_timer_s is not None) else None,
                        )
                    )

                # Anomaly check on scene
                expect_prog = rec.scene in ("MATCHMAKING", "IN_BATTLE") or self.task_config.mode == "custom"
                dec = self.anomaly.evaluate_scene(rec, expect_progress=expect_prog)
                if self._apply_anomaly_decision(dec, frame_bgr=packet.image):
                    if self._stop_event.is_set():
                        final_status = "faulted" if self.fsm.state == EngineState.FAULTED else "stopped"
                        break
                    self._sample_metrics()
                    self._emit_status()
                    time.sleep(self.capture_manager.fps_controller.min_interval_seconds)
                    continue

                # Execute active mode step
                ctx = ModeContext(
                    task_config=self.task_config,
                    recognizer=self.recognizer,
                    input_ctrl=self.input_ctrl,
                    fsm=self.fsm,
                    frame_bgr=packet.image,
                    recognition=rec,
                    hud=hud,
                    battles_total=self._battles_total,
                    gold_delta=self._gold_delta,
                    exp_delta=self._exp_delta,
                    tasks_completed=self._tasks_completed,
                    on_task_completed=self._increment_tasks,
                    on_complete_requested=self._request_mode_complete,
                )
                self._mode_impl.step(ctx)

                if self._complete_reason_from_mode:
                    final_status = "completed"
                    self.fsm.force_halt(EngineState.STOPPING, reason=self._complete_reason_from_mode)
                    break

                self._sample_metrics()
                self._emit_status()

                # Sleep respecting dynamic FPS (idle vs in_battle vs low_resource_mode)
                interval = self.capture_manager.fps_controller.min_interval_seconds
                self._stop_event.wait(timeout=min(0.5, max(0.02, interval)))

            if self._emergency_event.is_set():
                final_status = "emergency_stopped"
            elif self.fsm.state == EngineState.FAULTED:
                final_status = "faulted"
            elif self._complete_reason_from_mode or final_status == "completed":
                final_status = "completed"

        except EmergencyAbortedError as exc:
            final_status = "emergency_stopped"
            self._stop_reason = self._stop_reason or str(exc)
            self.fsm.force_halt(EngineState.EMERGENCY_STOPPED, reason=self._stop_reason)
        except LicenseCheckError as exc:
            final_status = "faulted"
            self._last_error = str(exc)
            self._stop_reason = f"LICENSE_INVALID: {exc}"
            self.fsm.force_halt(EngineState.FAULTED, reason=self._stop_reason)
        except UipiBlockedError as exc:
            final_status = "faulted"
            self._last_error = str(exc)
            self._stop_reason = f"UIPI_RESTRICTED: {exc}"
            self.fsm.force_halt(EngineState.FAULTED, reason=self._stop_reason)
        except SafetyBlockedError as exc:
            final_status = "faulted"
            self._last_error = str(exc)
            self._stop_reason = f"SAFETY_GUARD_BLOCKED: {exc}"
            self.anomaly.save_diagnostic_snapshot(
                session_uuid=self._session_uuid,
                error_code="SAFETY_GUARD_BLOCKED",
                message=str(exc),
            )
            self.fsm.force_halt(EngineState.FAULTED, reason=self._stop_reason)
        except Exception as exc:
            logger.exception("TaskRunner encountered unhandled exception")
            final_status = "faulted"
            self._last_error = str(exc)
            self._stop_reason = f"UNHANDLED_ERROR: {exc}"
            self.anomaly.save_diagnostic_snapshot(
                session_uuid=self._session_uuid,
                error_code="UNHANDLED_ERROR",
                message=str(exc),
            )
            self.fsm.force_halt(EngineState.FAULTED, reason=self._stop_reason)
        finally:
            self._is_waiting_schedule = False
            self._sample_metrics(force=True)

            # Optional graceful close game on finish (ONLY WM_CLOSE, never force kill/inject)
            if self.task_config.close_game_on_finish and final_status == "completed":
                try:
                    if self._window_closer is not None:
                        self._window_closer()
                    elif self._hwnd > 0:
                        safe_close_game_window(self._hwnd)
                except Exception as exc:
                    logger.warning("safe_close_game_window failed: %s", exc)

            if self._session_uuid is not None:
                try:
                    self.db.update_run_session(
                        self._session_uuid,
                        status=final_status,
                        stop_reason=self._stop_reason or final_status,
                        ended_at=_utc_now_iso(),
                        duration_seconds=self._elapsed_seconds(),
                    )
                except Exception as exc:
                    logger.warning("Failed updating final RunSession in DB: %s", exc)

            if self.fsm.state == EngineState.STOPPING:
                self.fsm.force_halt(EngineState.IDLE, reason=self._stop_reason or "stopped")

            with self._lock:
                self._running = False

            self._emit_status()

            if self._on_run_finished is not None:
                try:
                    self._on_run_finished(
                        {
                            "session_uuid": self._session_uuid,
                            "status": final_status,
                            "stop_reason": self._stop_reason or final_status,
                            "mode": self.task_config.mode,
                            "source_mode": self.task_config.source_mode,
                            "battles_total": self._battles_total,
                            "battles_win": self._battles_win,
                            "battles_loss": self._battles_loss,
                            "gold_delta": self._gold_delta,
                            "exp_delta": self._exp_delta,
                            "tasks_completed": self._tasks_completed,
                            "duration_seconds": self._elapsed_seconds(),
                        }
                    )
                except Exception as exc:
                    logger.debug("on_run_finished callback error: %s", exc)


__all__ = [
    "RunnerStatusSnapshot",
    "TaskRunner",
    "WM_CLOSE",
    "safe_close_game_window",
]
