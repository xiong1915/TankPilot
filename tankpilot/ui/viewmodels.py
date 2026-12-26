"""Qt ViewModel / Controller bridging TankPilot backend services to PySide6 UI."""

from __future__ import annotations

import logging
import subprocess
import sys
import traceback
import weakref
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot

from tankpilot import __version__, VERSION_CODE
from tankpilot.capture.manager import CaptureManager
from tankpilot.capture.window_finder import (
    REAL_TITLE_PATTERNS,
    WindowInfo,
    find_game_window,
    inspect_window,
    list_windows,
    title_patterns_for_source_mode,
)
from tankpilot.core.config import (
    AppConfig,
    PresetConfig,
    StopCondition,
    StopConditionsConfig,
    TaskConfig,
    VALID_TASK_MODES,
    delete_preset as delete_preset_file,
    list_presets as list_preset_files,
    load_app_config,
    load_preset as load_preset_file,
    save_app_config as save_app_config_file,
    save_preset as save_preset_file,
)
from tankpilot.core.db import TankPilotDB
from tankpilot.core.license_gate import LicenseCheckError, get_license_gate
from tankpilot.core.logging_setup import (
    LogRecordSnapshot,
    RedactingFormatter,
    RedactionFilter,
    get_active_log_file,
    get_ring_buffer,
    redact_text,
)
from tankpilot.core.models import (
    BattleRecord,
    DiagnosticRecord,
    PeriodStatsRow,
    RunSession,
    StatsSummary,
)
from tankpilot.core.paths import TankPilotPaths, get_paths
from tankpilot.engine.metrics import MetricsSample, ResourceMetricsCollector
from tankpilot.engine.runner import RunnerStatusSnapshot, TaskRunner
from tankpilot.licensing.client import InsecureTransportError, LicensingApiError, LicensingClient
from tankpilot.licensing.device_identity import DeviceIdentity
from tankpilot.licensing.terms_service import TermsDocument, TermsService
from tankpilot.licensing.updater import StagedUpdate, UpdateManager, UpdateManifest
from tankpilot.licensing.verifier import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    LicensePoller,
    SignedLicenseGate,
)
from tankpilot.vision.recognizer import SceneRecognizer
from tankpilot.vision.templates import TemplateRegistry, resolve_templates_root

logger = logging.getLogger(__name__)


class _TaskSignals(QObject):
    finished = Signal(object, object)  # result, error_exception


class _BackgroundTask(QRunnable):
    """Lightweight QRunnable executing a callable off the Qt UI thread."""

    def __init__(self, fn: Any, *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self.signals = _TaskSignals()

    def run(self) -> None:
        try:
            res = self._fn(*self._args, **self._kwargs)
            self.signals.finished.emit(res, None)
        except Exception as exc:
            self.signals.finished.emit(None, exc)


class _QtLogBridgeHandler(logging.Handler):
    """Logging handler forwarding redacted LogRecordSnapshot items via Qt signal."""

    def __init__(self, controller: TankPilotController) -> None:
        super().__init__()
        self._ctrl_ref = weakref.ref(controller)
        self.addFilter(RedactionFilter())
        self.setFormatter(
            RedactingFormatter(
                fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )

    def emit(self, record: logging.LogRecord) -> None:
        ctrl = self._ctrl_ref()
        if ctrl is None or ctrl._is_shutting_down:
            return
        try:
            formatted = redact_text(self.format(record))
            ts = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            snapshot = LogRecordSnapshot(
                timestamp=ts,
                level=record.levelname,
                logger=record.name,
                message=redact_text(record.getMessage()),
                formatted=formatted,
            )
            ctrl._emit_log_from_thread(snapshot)
        except RuntimeError:
            pass
        except Exception:
            pass


class TankPilotController(QObject):
    """Central ViewModel/Controller connecting UI pages to Engine, Licensing, Vision, and DB.

    IMPORTANT: Constructing this controller NEVER starts LicensePoller, CaptureManager,
    or TaskRunner background threads. Runtime services only start when
    `start_runtime_services()` is explicitly invoked after EULA acceptance.
    """

    state_changed = Signal(object)  # RunnerStatusSnapshot
    metrics_updated = Signal(object)  # MetricsSample
    license_changed = Signal(dict)  # status summary dict
    log_received = Signal(object)  # LogRecordSnapshot
    toast_requested = Signal(str, str)  # message, level ('info'|'success'|'warning'|'error')
    run_finished = Signal(dict)  # run summary dict
    update_checked = Signal(dict)  # {ok, has_update, manifest, staged, error}
    theme_changed = Signal(str)  # 'dark' | 'light'
    pages_refresh_requested = Signal()
    source_mode_changed = Signal(str)  # 'mock' | 'real'
    windows_refreshed = Signal(list)  # list[WindowInfo]
    terms_loaded = Signal(object)  # TermsDocument
    operation_completed = Signal(str, bool, str)  # op_name, ok, message
    quit_requested = Signal()

    _internal_log_signal = Signal(object)
    _internal_status_signal = Signal(object)
    _internal_finished_signal = Signal(dict)
    _internal_license_stop_signal = Signal(str, str)

    def __init__(
        self,
        *,
        paths: TankPilotPaths | None = None,
        db: TankPilotDB | None = None,
        app_config: AppConfig | None = None,
        task_config: TaskConfig | None = None,
        identity: DeviceIdentity | None = None,
        license_gate: SignedLicenseGate | None = None,
        licensing_client: LicensingClient | None = None,
        license_poller: LicensePoller | None = None,
        terms_service: TermsService | None = None,
        update_manager: UpdateManager | None = None,
        capture_manager: CaptureManager | None = None,
        recognizer: SceneRecognizer | None = None,
        metrics_collector: ResourceMetricsCollector | None = None,
        runner: TaskRunner | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._is_shutting_down = False
        self._services_started = False
        self._handling_gate_stop = False
        self._last_gate_stop_key: tuple[str, str] | None = None
        self._active_tasks: set[_BackgroundTask] = set()
        self._spawned_procs: list[subprocess.Popen[bytes]] = []
        self._cached_windows: list[WindowInfo] = []
        self._last_error_message: str = ""
        self._window_not_found_after_probe: bool = False
        self._selected_hwnd: int = 0
        self._inspect_window = inspect_window
        self._refreshing_windows: bool = False
        self._initial_window_scan_triggered: bool = False
        self._latest_update_manifest: UpdateManifest | None = None
        self._latest_staged_update: StagedUpdate | None = None
        self._client_error: str = ""

        self.paths = paths or get_paths(ensure_dirs=True)
        self.db = db or TankPilotDB(self.paths.db_path)
        self.app_config = (app_config or load_app_config(self.paths.config_file)).validate()
        self.task_config = (
            task_config or self._load_initial_task_config()
        ).validate()

        self.identity = identity or DeviceIdentity.load_or_create(self.paths.device_dpapi_file)

        self.license_gate: SignedLicenseGate | None = license_gate
        if self.license_gate is None:
            try:
                self.license_gate = SignedLicenseGate(
                    identity=self.identity,
                    db=self.db,
                    clock_state_path=self.paths.clock_state_dpapi_file,
                    register=True,
                )
            except LicenseCheckError as exc:
                logger.warning("SignedLicenseGate unavailable (fail-closed): %s", exc)
                self.license_gate = None

        self.licensing_client = licensing_client
        if self.licensing_client is None:
            self.licensing_client = self._build_licensing_client(self.app_config.server_url)

        if self.license_gate is not None:
            self.license_gate.register_stop_callback(self._on_gate_revoked_or_expired)

        self.terms_service = terms_service or self._build_terms_service()
        self.update_manager = update_manager or self._build_update_manager()

        self.license_poller = license_poller
        if self.license_poller is None and self.licensing_client is not None and self.license_gate is not None:
            self.license_poller = LicensePoller(
                self.licensing_client,
                self.license_gate,
                interval_seconds=DEFAULT_POLL_INTERVAL_SECONDS,
                app_version=__version__,
            )

        self.capture_manager = capture_manager or CaptureManager(
            backend_mode=self.app_config.capture_backend,
            fps_idle=self.app_config.fps_idle,
            fps_active=self.app_config.fps_active,
            fps_low_resource=self.app_config.fps_low_resource,
            low_resource_mode=self.app_config.low_resource_mode,
        )
        # Lazy until start_runtime_services() so EULA reject spawns ZERO background threads
        # (SceneRecognizer eagerly starts WinrtOcrEngine -> tankpilot-winrt-ocr thread).
        self._recognizer: SceneRecognizer | None = recognizer
        self.metrics_collector = metrics_collector or ResourceMetricsCollector(enable_gpu_probe=True)
        self._runner: TaskRunner | None = runner

        # Thread-safe Qt signal hops
        self._internal_log_signal.connect(self.log_received.emit)
        self._internal_status_signal.connect(self._handle_status_snapshot)
        self._internal_finished_signal.connect(self._handle_run_finished)
        self._internal_license_stop_signal.connect(self._handle_gate_stop)

        self._log_handler: _QtLogBridgeHandler | None = None
        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(2000)
        self._telemetry_timer.timeout.connect(self._on_telemetry_tick)

    def _load_initial_task_config(self) -> TaskConfig:
        preset_name = (self.app_config.active_preset or "").strip()
        if preset_name:
            try:
                preset = load_preset_file(preset_name, presets_dir=self.paths.presets_dir)
                return preset.task
            except FileNotFoundError:
                pass
            except Exception as exc:
                logger.warning("Failed loading active preset %r: %s", preset_name, exc)
        return TaskConfig(
            source_mode=self.app_config.source_mode,
        )

    def _build_licensing_client(self, base_url: str) -> LicensingClient | None:
        try:
            self._client_error = ""
            return LicensingClient(
                base_url=base_url,
                identity=self.identity,
                verifier=self.license_gate,
                db=self.db,
            )
        except InsecureTransportError as exc:
            self._client_error = str(exc)
            logger.warning("LicensingClient disabled due to transport policy: %s", exc)
            return None
        except Exception as exc:
            self._client_error = str(exc)
            logger.warning("LicensingClient init failed: %s", exc)
            return None

    def _build_terms_service(self) -> TermsService:
        try:
            return TermsService(db=self.db, client=self.licensing_client)
        except Exception:
            # Fallback using an ephemeral valid key only for embedded default viewing if dev keys absent
            from tankpilot.core.crypto import generate_ed25519_keypair, public_key_to_b64u

            _, pub = generate_ed25519_keypair()
            return TermsService(
                db=self.db,
                terms_public_key_b64=public_key_to_b64u(pub),
                client=None,
            )

    def _build_update_manager(self) -> UpdateManager | None:
        try:
            return UpdateManager(
                current_version_code=VERSION_CODE,
                current_version=__version__,
                channel=self.app_config.update_channel,
                updates_dir=self.paths.updates_dir,
            )
        except Exception as exc:
            logger.warning("UpdateManager unavailable: %s", exc)
            return None

    # ------------------------------------------------------------------
    # Lazy runtime components (never instantiated before EULA acceptance)
    # ------------------------------------------------------------------
    def _ensure_recognizer(self) -> SceneRecognizer:
        if self._recognizer is None:
            self._recognizer = SceneRecognizer(source_mode=self.app_config.source_mode)
        return self._recognizer

    def _ensure_runner(self) -> TaskRunner:
        if self._runner is None:
            rec = self._ensure_recognizer()
            self._runner = TaskRunner(
                db=self.db,
                app_config=self.app_config,
                task_config=self.task_config,
                preset_name=self.app_config.active_preset,
                recognizer=rec,
                capture_manager=self.capture_manager,
                metrics_collector=self.metrics_collector,
                on_status_changed=self._on_runner_status_callback,
                on_run_finished=self._on_runner_finished_callback,
            )
        return self._runner

    @property
    def recognizer(self) -> SceneRecognizer:
        return self._ensure_recognizer()

    @recognizer.setter
    def recognizer(self, value: SceneRecognizer | None) -> None:
        self._recognizer = value

    @property
    def runner(self) -> TaskRunner:
        return self._ensure_runner()

    @runner.setter
    def runner(self, value: TaskRunner | None) -> None:
        self._runner = value

    # ------------------------------------------------------------------
    # Lifecycle (only start services AFTER EULA accepted)
    # ------------------------------------------------------------------
    @property
    def services_started(self) -> bool:
        return self._services_started

    def start_runtime_services(self) -> None:
        """Start background LicensePoller, log bridge, and telemetry timer after EULA acceptance."""
        if self._is_shutting_down or self._services_started:
            return
        self._services_started = True

        # Initialize vision recognizer & task runner only after EULA acceptance
        try:
            self._ensure_recognizer()
            self._ensure_runner()
        except (FileNotFoundError, ValueError, OSError) as exc:
            logger.warning("Runtime recognizer/runner deferred (templates unavailable): %s", exc)

        # Attach live log bridge
        if self._log_handler is None:
            self._log_handler = _QtLogBridgeHandler(self)
            logging.getLogger("tankpilot").addHandler(self._log_handler)

        # Start 15-min license heartbeat poller if available
        if self.license_poller is not None and not self.license_poller.is_running():
            self.license_poller.start()

        # Refresh initial telemetry & license status
        self._telemetry_timer.start()
        self._on_telemetry_tick()
        self.license_changed.emit(self.get_license_status())

    def shutdown(self) -> None:
        """Cleanly stop TaskRunner, LicensePoller, CaptureManager, metrics, and DB."""
        if self._is_shutting_down:
            return
        self._is_shutting_down = True
        self._telemetry_timer.stop()

        if self._log_handler is not None:
            try:
                logging.getLogger("tankpilot").removeHandler(self._log_handler)
                self._log_handler.close()
            except Exception:
                pass
            self._log_handler = None

        if self._runner is not None:
            try:
                if self._runner.is_running:
                    self._runner.stop(reason="app_shutdown")
                    self._runner.wait(timeout=2.0)
            except Exception as exc:
                logger.warning("Error stopping TaskRunner on shutdown: %s", exc)

        if self._recognizer is not None:
            try:
                winrt_close = getattr(self._recognizer.winrt_ocr, "close", None)
                if callable(winrt_close):
                    winrt_close()
            except Exception:
                pass

        if self.license_poller is not None:
            try:
                self.license_poller.stop(timeout=1.5)
            except Exception:
                pass

        try:
            self.capture_manager.close()
        except Exception:
            pass

        try:
            self.metrics_collector.close()
        except Exception:
            pass

        if self.licensing_client is not None:
            try:
                self.licensing_client.close()
            except Exception:
                pass

        try:
            self.db.close()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Internal cross-thread signal handlers
    # ------------------------------------------------------------------
    def _emit_log_from_thread(self, snapshot: LogRecordSnapshot) -> None:
        if not self._is_shutting_down:
            self._internal_log_signal.emit(snapshot)

    def _on_runner_status_callback(self, snapshot: RunnerStatusSnapshot) -> None:
        if not self._is_shutting_down:
            self._internal_status_signal.emit(snapshot)

    def _on_runner_finished_callback(self, summary: dict[str, Any]) -> None:
        if not self._is_shutting_down:
            self._internal_finished_signal.emit(summary)

    def _on_gate_revoked_or_expired(self, code: str, message: str) -> None:
        if not self._is_shutting_down:
            self._internal_license_stop_signal.emit(code, message)

    @Slot(object)
    def _handle_status_snapshot(self, snapshot: RunnerStatusSnapshot) -> None:
        self.state_changed.emit(snapshot)
        if snapshot.metrics is not None:
            self.metrics_updated.emit(snapshot.metrics)

    @Slot(dict)
    def _handle_run_finished(self, summary: dict[str, Any]) -> None:
        self.run_finished.emit(summary)
        self.pages_refresh_requested.emit()
        status = str(summary.get("status", "stopped"))
        battles = int(summary.get("battles_total", 0))
        gold = int(summary.get("gold_delta", 0))
        exp = int(summary.get("exp_delta", 0))
        reason = str(summary.get("stop_reason", ""))
        notif = self.task_config.end_notification
        msg = f"任务结束（状态: {status}，场次: {battles}，金币: {gold:+d}，经验: {exp:+d}）"
        if reason:
            msg += f" — {reason}"
        level = "success" if status == "completed" else ("error" if status == "faulted" else "info")
        if notif.in_app_banner or self.app_config.end_notification_enabled:
            self.toast_requested.emit(msg, level)

    @Slot(str, str)
    def _handle_gate_stop(self, code: str, message: str) -> None:
        if self._handling_gate_stop or self._is_shutting_down:
            return
        self._handling_gate_stop = True
        try:
            was_running = self._runner is not None and self._runner.is_running
            if was_running and self._runner is not None:
                self._runner.stop(reason=f"{code}: {message}")
            self.license_changed.emit(
                {
                    "valid": False,
                    "code": code,
                    "message": message,
                    "offline_mode": False,
                    "client_available": self.licensing_client is not None,
                    "client_error": self._client_error,
                }
            )
            stop_key = (code, message)
            if was_running or self._last_gate_stop_key != stop_key:
                self._last_gate_stop_key = stop_key
                self.toast_requested.emit(f"授权状态变更 ({code}): {message}", "warning")
        finally:
            self._handling_gate_stop = False

    def _on_telemetry_tick(self) -> None:
        if self._is_shutting_down:
            return
        if self._runner is not None and self._runner.is_running:
            snap = self._runner.get_status_snapshot()
            self.state_changed.emit(snap)
            if snap.metrics is not None:
                self.metrics_updated.emit(snap.metrics)
            return
        cap_stats = self.capture_manager.stats
        if self._recognizer is not None:
            rec_stats = self._recognizer.stats.snapshot()
            rec_ms = rec_stats.avg_recognize_ms
            ocr_ms = rec_stats.avg_ocr_ms
        else:
            rec_ms = 0.0
            ocr_ms = 0.0
        sample = self.metrics_collector.sample(
            capture_fps=cap_stats.fps,
            capture_latency_ms=cap_stats.avg_latency_ms,
            recognize_latency_ms=rec_ms,
            ocr_latency_ms=ocr_ms,
        )
        self.metrics_updated.emit(sample)

    def _run_async(self, fn: Any, on_done: Any, *args: Any, **kwargs: Any) -> None:
        task = _BackgroundTask(fn, *args, **kwargs)
        self._active_tasks.add(task)

        def _cleanup_and_dispatch(res: Any, err: Any) -> None:
            self._active_tasks.discard(task)
            if self._is_shutting_down:
                return
            on_done(res, err)

        task.signals.finished.connect(_cleanup_and_dispatch)
        QThreadPool.globalInstance().start(task)

    # ------------------------------------------------------------------
    # Dashboard / Engine / Window Controls
    # ------------------------------------------------------------------
    def is_running(self) -> bool:
        return bool(self._runner is not None and self._runner.is_running)

    def get_runner_snapshot(self) -> RunnerStatusSnapshot:
        if self._runner is not None:
            return self._runner.get_status_snapshot()
        return RunnerStatusSnapshot(
            state="IDLE",
            mode=self.task_config.mode,
            source_mode=self.app_config.source_mode,
            session_uuid=None,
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
            duration_seconds=0.0,
            target_fps=self.capture_manager.fps_controller.target_fps,
            stop_reason="",
            last_error="",
            metrics=self.metrics_collector.latest,
        )

    def get_latest_metrics(self) -> MetricsSample | None:
        return self.metrics_collector.latest

    def get_source_mode(self) -> str:
        return self.app_config.source_mode

    def get_template_status(self) -> dict[str, Any]:
        src = self.app_config.source_mode
        if self._recognizer is not None:
            reg = self._recognizer.registry
            return {
                "source_mode": reg.source_mode,
                "is_ready": reg.is_ready,
                "status": reg.status,
                "scenes_count": len(reg.scenes),
                "templates_count": len(reg.templates),
                "missing_files": list(reg.missing_files),
                "manifest_path": str(reg.manifest_path),
            }
        expected_manifest = resolve_templates_root() / src / "manifest.json"
        try:
            reg = TemplateRegistry(source_mode=src)
            return {
                "source_mode": reg.source_mode,
                "is_ready": reg.is_ready,
                "status": reg.status,
                "scenes_count": len(reg.scenes),
                "templates_count": len(reg.templates),
                "missing_files": list(reg.missing_files),
                "manifest_path": str(reg.manifest_path),
            }
        except FileNotFoundError:
            return {
                "source_mode": src,
                "is_ready": False,
                "status": "manifest_missing",
                "scenes_count": 0,
                "templates_count": 0,
                "missing_files": [],
                "manifest_path": str(expected_manifest),
            }
        except (ValueError, OSError):
            return {
                "source_mode": src,
                "is_ready": False,
                "status": "manifest_invalid",
                "scenes_count": 0,
                "templates_count": 0,
                "missing_files": [],
                "manifest_path": str(expected_manifest),
            }

    def get_selected_hwnd(self) -> int:
        return self._selected_hwnd

    def set_selected_hwnd(self, hwnd: int) -> None:
        target = max(0, int(hwnd))
        changed = target != self._selected_hwnd
        self._selected_hwnd = target
        self._window_not_found_after_probe = False
        self._last_error_message = ""
        if changed:
            self.windows_refreshed.emit(list(self._cached_windows))
            self.state_changed.emit(self.get_runner_snapshot())

    def get_cached_windows(self) -> list[WindowInfo]:
        return list(self._cached_windows)

    def list_windows_sync(self) -> list[WindowInfo]:
        wins = list_windows(visible_only=True, include_untitled=False)
        self._cached_windows = wins
        return wins

    def refresh_windows_async(self) -> None:
        if self._refreshing_windows or self._is_shutting_down:
            return
        self._refreshing_windows = True

        def _done(res: Any, err: Any) -> None:
            self._refreshing_windows = False
            if err is not None:
                self.toast_requested.emit(f"刷新窗口列表失败: {err}", "error")
                return
            self._cached_windows = list(res or [])
            self.windows_refreshed.emit(self._cached_windows)

        self._run_async(list_windows, _done, visible_only=True, include_untitled=False)

    def auto_find_game_window(self) -> WindowInfo | None:
        source_mode = self.app_config.source_mode
        hints = (
            [self.app_config.window_title_hint]
            if self.app_config.window_title_hint.strip()
            else title_patterns_for_source_mode(source_mode)
        )
        win = find_game_window(title_patterns=hints)
        if win is not None:
            self._selected_hwnd = win.hwnd
            self._window_not_found_after_probe = False
            self._last_error_message = ""
            updated = [w for w in self._cached_windows if w.hwnd != win.hwnd]
            updated.insert(0, win)
            self._cached_windows = updated
            self.windows_refreshed.emit(list(self._cached_windows))
            self.state_changed.emit(self.get_runner_snapshot())
        else:
            self._window_not_found_after_probe = True
            if source_mode == "mock":
                real_win = find_game_window(title_patterns=REAL_TITLE_PATTERNS)
                if real_win is not None:
                    self._last_error_message = (
                        f"当前为「模拟练习模式」，但检测到您开着真实《巅峰坦克》({real_win.title})。"
                        "请先点上方「打开模拟窗口」练手；真实游戏模板尚未补采完成，暂不能在模拟模式下识别真实游戏。"
                    )
                else:
                    self._last_error_message = (
                        "未检测到模拟练习窗口：请先点上方「打开模拟窗口」，窗口打开后会自动连接。"
                    )
            else:
                self._last_error_message = (
                    "未检测到《巅峰坦克》游戏窗口：请先打开游戏（窗口化或无边框模式），再重试。"
                )
        return win

    def get_last_error_message(self) -> str:
        return self._last_error_message

    def clear_last_error(self) -> None:
        self._last_error_message = ""

    def get_readiness_summary(self) -> dict[str, Any]:
        lic = self.get_license_status()
        license_ok = bool(lic.get("valid", False))
        offline_mode = bool(lic.get("offline_mode", False))
        lic_code = str(lic.get("code", "UNLICENSED"))
        lic_msg = str(lic.get("message", "")).strip()
        if license_ok:
            license_label = "离线宽限中" if offline_mode else "已授权"
            license_detail = lic_msg or ("离线宽限期间可继续运行" if offline_mode else "设备授权有效")
        else:
            license_label = "未激活" if lic_code == "UNLICENSED" else f"授权受限 ({lic_code})"
            license_detail = lic_msg or "未激活，请输入激活码完成设备授权"

        tpl = self.get_template_status()
        source_mode = str(tpl.get("source_mode", self.get_source_mode()))
        template_ok = bool(tpl.get("is_ready", False))
        if template_ok:
            scenes_count = int(tpl.get("scenes_count", 0))
            template_detail = (
                f"真实模板已就绪 ({scenes_count} 场景)"
                if source_mode == "real"
                else f"模拟模板已就绪 ({scenes_count} 场景)"
            )
        else:
            tpl_status = str(tpl.get("status", "not_ready"))
            template_detail = (
                f"真实模板未就绪 ({tpl_status})，请先打开素材采集工具采集真实画面"
                if source_mode == "real"
                else f"模板未就绪 ({tpl_status})"
            )

        window_ok = False
        window_hwnd = 0
        window_title = ""
        uipi_ok = True
        window_detail = "未手动指定窗口（可直接启动并自动查找）"

        if self._selected_hwnd > 0:
            try:
                info = self._inspect_window(self._selected_hwnd)
            except Exception:
                info = None
            if info is None or not getattr(info, "exists", False):
                stale_hwnd = self._selected_hwnd
                self._selected_hwnd = 0
                self._cached_windows = [w for w in self._cached_windows if w.hwnd != stale_hwnd]
                window_detail = "原绑定窗口已关闭或失效，请重新定位或启动时自动查找"
            else:
                window_ok = True
                window_hwnd = int(info.hwnd)
                window_title = info.title or f"HWND {info.hwnd}"
                uipi_ok = bool(info.uipi_accessible)
                if not uipi_ok:
                    window_detail = info.uipi_error or "目标窗口权限高于助手，请以普通权限运行游戏"
                else:
                    dpi_pct = int(round(info.scaling * 100)) if info.scaling else 100
                    window_detail = f"{info.client_width}x{info.client_height} · DPI {dpi_pct}%"
        elif not self._cached_windows and not self._initial_window_scan_triggered:
            self._initial_window_scan_triggered = True
            self.refresh_windows_async()

        mode = self.task_config.mode
        custom_ok = (mode != "custom") or (len(self.task_config.steps) > 0)
        config_ok = custom_ok
        if not custom_ok:
            config_detail = "自定义模式尚未配置执行步骤，请前往「任务配置」添加步骤"
        elif mode == "gold_target" and self.task_config.target_gold_delta == 0:
            config_detail = "金币目标增量为 0（将持续运行至手动或停机条件触发）"
        elif mode == "exp_target" and self.task_config.target_exp_delta == 0:
            config_detail = "经验目标增量为 0（将持续运行至手动或停机条件触发）"
        elif (
            self.task_config.stop_conditions.operator == "ALL"
            and self.task_config.stop_conditions.conditions
        ):
            cond_count = len(self.task_config.stop_conditions.conditions)
            config_detail = f"方案就绪（当前保留高阶组合规则 ALL，共 {cond_count} 项停机条件）"
        else:
            config_detail = "任务方案配置就绪"

        blockers: list[str] = []
        if not license_ok:
            blockers.append(license_detail)
        if source_mode == "real" and not template_ok:
            blockers.append(template_detail)
        if not uipi_ok:
            blockers.append(window_detail)
        if not config_ok:
            blockers.append(config_detail)

        can_start = len(blockers) == 0
        all_ready = bool(can_start and window_ok)
        blocking_reason = blockers[0] if blockers else ""

        return {
            "license_ok": license_ok,
            "license_label": license_label,
            "license_detail": license_detail,
            "window_ok": window_ok,
            "window_not_found": bool(self._window_not_found_after_probe and not window_ok),
            "window_hwnd": window_hwnd,
            "window_title": window_title,
            "window_detail": window_detail,
            "uipi_ok": uipi_ok,
            "template_ok": template_ok,
            "source_mode": source_mode,
            "template_detail": template_detail,
            "custom_ok": custom_ok,
            "config_ok": config_ok,
            "config_detail": config_detail,
            "can_start": can_start,
            "all_ready": all_ready,
            "blocking_reason": blocking_reason,
            "last_error": self._last_error_message,
        }

    def quick_apply_mode_and_stop(
        self,
        mode: str,
        *,
        max_battles: int = 0,
        duration_minutes: int = 0,
    ) -> tuple[bool, str]:
        if self.is_running():
            return False, "任务运行中，请先停止后再切换模式或停机条件"

        cleaned_mode = str(mode or "").strip()
        if cleaned_mode not in VALID_TASK_MODES:
            return False, f"不支持的任务模式: {mode!r}"

        try:
            battles = int(max_battles)
            minutes = int(duration_minutes)
        except (TypeError, ValueError):
            return False, "停机目标必须为整数"
        if battles < 0 or minutes < 0:
            return False, "停机目标数值不能为负数"

        try:
            next_cfg = TaskConfig.from_dict(self.task_config.to_dict())
            next_cfg.mode = cleaned_mode  # type: ignore[assignment]

            prev_op = next_cfg.stop_conditions.operator
            other_conditions = [
                c
                for c in next_cfg.stop_conditions.conditions
                if c.type not in ("max_battles", "duration_seconds")
            ]
            new_conditions = list(other_conditions)
            if battles > 0:
                new_conditions.append(StopCondition(type="max_battles", value=battles))
            if minutes > 0:
                new_conditions.append(StopCondition(type="duration_seconds", value=minutes * 60))

            new_op = "ANY" if not new_conditions else prev_op
            next_cfg.stop_conditions = StopConditionsConfig(
                operator=new_op,  # type: ignore[arg-type]
                conditions=new_conditions,
            )
            validated = next_cfg.validate()

            preset_name = (self.app_config.active_preset or "").strip() or "default"
            desc = ""
            try:
                existing_preset = load_preset_file(preset_name, presets_dir=self.paths.presets_dir)
                desc = existing_preset.description
            except Exception:
                desc = ""

            preset = PresetConfig(name=preset_name, task=validated, description=desc).validate()
            save_preset_file(preset, presets_dir=self.paths.presets_dir)
            self.db.save_preset_record(preset.name, preset.task.mode, preset.to_dict())
            if self.app_config.active_preset != preset.name:
                self.app_config.active_preset = preset.name
                save_app_config_file(self.app_config, path=self.paths.config_file)

            ok, msg = self.update_task_config(validated)
            if not ok:
                return False, msg

            notes: list[str] = []
            if new_op == "ALL" and other_conditions:
                notes.append("当前保留高阶组合规则 (ALL)")
            if validated.mode == "custom" and not validated.steps:
                notes.append("自定义模式尚未配置执行步骤")
            suffix = f"（{'；'.join(notes)}）" if notes else ""
            return True, f"已应用快捷任务方案{suffix}"
        except Exception as exc:
            return False, f"应用快捷方案失败: {exc}"

    def start_task(self, hwnd: int = 0) -> tuple[bool, str]:
        target_hwnd = int(hwnd) if hwnd > 0 else self._selected_hwnd
        try:
            get_license_gate().require_valid()
        except LicenseCheckError as exc:
            msg = f"未授权或授权无效，无法启动任务 ({exc.code}): {exc}"
            self.toast_requested.emit(msg, "warning")
            return False, msg

        tpl = self.get_template_status()
        if tpl.get("source_mode") == "real" and not tpl.get("is_ready"):
            msg = "真实游戏画面模板未就绪，请先点击「打开素材采集」补采截图，或在设置里切回「模拟练习」试用。"
            self._last_error_message = msg
            self.toast_requested.emit(msg, "warning")
            return False, msg

        has_synthetic_provider = (
            self._runner is not None
            and getattr(self._runner, "_frame_provider", None) is not None
        )
        source_mode = str(tpl.get("source_mode", self.app_config.source_mode))

        if not has_synthetic_provider and target_hwnd == 0:
            found = self.auto_find_game_window()
            if found is None:
                msg = self._last_error_message or (
                    "未检测到模拟练习窗口：请先点「打开模拟窗口」试用。"
                    if source_mode == "mock"
                    else "未检测到《巅峰坦克》游戏窗口：请先打开游戏（窗口化或无边框模式），再点「一键启动」。"
                )
                self._last_error_message = msg
                self.toast_requested.emit(msg, "error")
                self.state_changed.emit(self.get_runner_snapshot())
                return False, msg
            target_hwnd = int(found.hwnd)
        elif not has_synthetic_provider and target_hwnd > 0 and source_mode == "mock":
            info = self._inspect_window(target_hwnd)
            if info is not None and getattr(info, "exists", False):
                title_l = str(getattr(info, "title", "")).lower()
                proc_l = str(getattr(info, "process_name", "")).lower()
                if "mock game" not in title_l and (
                    "dftk" in proc_l or "巅峰坦克" in title_l or "peak tank" in title_l
                ):
                    msg = (
                        "当前处于「模拟练习模式」，无法识别真实《巅峰坦克》画面（否则会因画面不匹配暂停）。"
                        "请点上方「打开模拟窗口」练手，或在补齐真实画面素材后再切到真实游戏模式。"
                    )
                    self._last_error_message = msg
                    self.toast_requested.emit(msg, "error")
                    self.state_changed.emit(self.get_runner_snapshot())
                    return False, msg

        try:
            self._last_error_message = ""
            sid = self.runner.start(
                task_config=self.task_config,
                preset_name=self.app_config.active_preset,
                hwnd=target_hwnd,
            )
            self.state_changed.emit(self.runner.get_status_snapshot())
            self.toast_requested.emit("挂机任务已启动！随时可按 Ctrl+Shift+X 紧急停止", "success")
            return True, sid
        except Exception as exc:
            msg = f"启动任务失败：{exc}"
            self._last_error_message = msg
            self.toast_requested.emit(msg, "error")
            self.state_changed.emit(self.get_runner_snapshot())
            return False, msg

    def pause_task(self) -> tuple[bool, str]:
        if not self.is_running():
            return False, "当前没有运行中的任务"
        self.runner.pause("user_pause")
        self.toast_requested.emit("任务已暂停", "info")
        return True, "任务已暂停"

    def resume_task(self) -> tuple[bool, str]:
        if not self.is_running():
            return False, "当前没有运行中的任务"
        try:
            self.runner.resume()
            self.toast_requested.emit("任务已恢复运行", "success")
            return True, "任务已恢复运行"
        except LicenseCheckError as exc:
            msg = f"授权校验失败，无法恢复 ({exc.code}): {exc}"
            self.toast_requested.emit(msg, "warning")
            return False, msg

    def toggle_start_pause(self, hwnd: int = 0) -> tuple[bool, str]:
        if not self.is_running():
            return self.start_task(hwnd=hwnd)
        if self.runner.is_paused:
            return self.resume_task()
        return self.pause_task()

    def stop_task(self, reason: str = "user_stop") -> tuple[bool, str]:
        if not self.is_running():
            return False, "当前没有运行中的任务"
        self.runner.stop(reason=reason)
        self.toast_requested.emit("已发送安全停止信号", "info")
        return True, "已发送安全停止信号"

    def emergency_stop(self, reason: str = "user_emergency_stop") -> dict[str, int]:
        try:
            released = self.runner.emergency_stop(reason=reason)
            self.state_changed.emit(self.runner.get_status_snapshot())
        except (FileNotFoundError, ValueError, OSError):
            released = {"released_keys": 0, "released_mouse": 0}
            self.state_changed.emit(self.get_runner_snapshot())
        self.toast_requested.emit("已触发紧急停止！全部待执行操作已中断并释放输入状态", "warning")
        return released

    def launch_mock_game(self) -> tuple[bool, str]:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--mock-game"]
            else:
                cmd = [sys.executable, "-m", "tankpilot.mock_game"]
            proc = subprocess.Popen(cmd, creationflags=flags)
            self._spawned_procs.append(proc)
            self._last_error_message = ""
            self.toast_requested.emit("正在打开模拟练习窗口，稍后将自动连接...", "success")
            QTimer.singleShot(1200, self._auto_bind_after_mock_launch)
            return True, f"PID={proc.pid}"
        except Exception as exc:
            msg = f"打开模拟练习窗口失败：{exc}"
            self._last_error_message = msg
            self.toast_requested.emit(msg, "error")
            return False, msg

    def _auto_bind_after_mock_launch(self) -> None:
        win = self.auto_find_game_window()
        if win is not None:
            self.toast_requested.emit(f"已自动连接模拟窗口：{win.title}", "success")

    def launch_capture_tool(self) -> tuple[bool, str]:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
            if getattr(sys, "frozen", False):
                exe_dir = Path(sys.executable).resolve().parent
                candidates = [
                    exe_dir / "TankPilotCapture.exe",
                    exe_dir.parent / "TankPilotCapture" / "TankPilotCapture.exe",
                ]
                cap_exe = next((p for p in candidates if p.is_file()), None)
                if cap_exe is None:
                    msg = "未找到独立的 TankPilotCapture.exe，请点击左侧「更多与系统 → 素材采集」直接打开内置采集器。"
                    self.toast_requested.emit(msg, "warning")
                    return False, msg
                cmd = [str(cap_exe)]
            else:
                cmd = [sys.executable, "-m", "tankpilot.capture_tool.main"]
            proc = subprocess.Popen(cmd, creationflags=flags)
            self._spawned_procs.append(proc)
            self.toast_requested.emit("已打开 TankPilot Capture 素材采集工具", "success")
            return True, f"PID={proc.pid}"
        except Exception as exc:
            msg = f"打开素材采集工具失败：{exc}"
            self._last_error_message = msg
            self.toast_requested.emit(msg, "error")
            return False, msg

    # ------------------------------------------------------------------
    # Tasks & Presets & Templates
    # ------------------------------------------------------------------
    def get_task_config(self) -> TaskConfig:
        return self.task_config

    def update_task_config(self, cfg: TaskConfig) -> tuple[bool, str]:
        try:
            validated = cfg.validate()
            self.task_config = validated
            if self.app_config.source_mode != validated.source_mode:
                self.switch_source_mode(validated.source_mode)
            if self._runner is not None:
                self._runner.task_config = validated
            self.pages_refresh_requested.emit()
            return True, "任务配置已更新"
        except Exception as exc:
            return False, f"任务配置无效: {exc}"

    def list_presets(self) -> list[PresetConfig]:
        return list_preset_files(presets_dir=self.paths.presets_dir)

    def load_preset(self, name: str) -> tuple[bool, str]:
        try:
            preset = load_preset_file(name, presets_dir=self.paths.presets_dir)
            self.app_config.active_preset = preset.name
            save_app_config_file(self.app_config, path=self.paths.config_file)
            ok, msg = self.update_task_config(preset.task)
            if ok:
                self.toast_requested.emit(f"已加载预设方案「{preset.name}」", "success")
            return ok, msg
        except Exception as exc:
            msg = f"加载预设失败: {exc}"
            self.toast_requested.emit(msg, "error")
            return False, msg

    def save_preset(
        self,
        name: str,
        task_config: TaskConfig | None = None,
        description: str = "",
    ) -> tuple[bool, str]:
        try:
            target_task = (task_config or self.task_config).validate()
            preset = PresetConfig(name=name, task=target_task, description=description).validate()
            save_preset_file(preset, presets_dir=self.paths.presets_dir)
            self.db.save_preset_record(preset.name, preset.task.mode, preset.to_dict())
            self.app_config.active_preset = preset.name
            save_app_config_file(self.app_config, path=self.paths.config_file)
            self.update_task_config(target_task)
            self.toast_requested.emit(f"预设方案「{preset.name}」已保存", "success")
            return True, f"已保存预设「{preset.name}」"
        except Exception as exc:
            msg = f"保存预设失败: {exc}"
            self.toast_requested.emit(msg, "error")
            return False, msg

    def delete_preset(self, name: str) -> tuple[bool, str]:
        try:
            removed = delete_preset_file(name, presets_dir=self.paths.presets_dir)
            self.db.delete_preset_record(name)
            if self.app_config.active_preset == name:
                self.app_config.active_preset = "default"
                save_app_config_file(self.app_config, path=self.paths.config_file)
            self.pages_refresh_requested.emit()
            if removed:
                self.toast_requested.emit(f"已删除预设「{name}」", "info")
                return True, f"已删除预设「{name}」"
            return False, f"预设「{name}」不存在"
        except Exception as exc:
            return False, f"删除预设失败: {exc}"

    def switch_source_mode(self, source_mode: str) -> tuple[bool, str]:
        cleaned = "real" if str(source_mode).strip().lower() == "real" else "mock"
        try:
            if self._recognizer is not None:
                self._recognizer.switch_source_mode(cleaned)  # type: ignore[arg-type]
                if self._runner is not None:
                    self._runner.input_ctrl.set_safety_guard(self._recognizer.safety_guard)
            else:
                # Validate manifest availability without starting WinrtOcrEngine thread
                TemplateRegistry(source_mode=cleaned)  # type: ignore[arg-type]
            self.app_config.source_mode = cleaned  # type: ignore[assignment]
            self.task_config.source_mode = cleaned  # type: ignore[assignment]
            save_app_config_file(self.app_config, path=self.paths.config_file)
            self.source_mode_changed.emit(cleaned)
            self.pages_refresh_requested.emit()
            label = "真实素材目录 (REAL)" if cleaned == "real" else "模拟环境 (MOCK)"
            self.toast_requested.emit(f"已切换至 {label}", "info")
            return True, f"已切换至 {cleaned}"
        except Exception as exc:
            msg = f"切换素材模式失败: {exc}"
            self.toast_requested.emit(msg, "error")
            return False, msg

    def reload_templates(self) -> tuple[bool, str]:
        try:
            self.runner.reload_templates()
            st = self.get_template_status()
            self.pages_refresh_requested.emit()
            if st["is_ready"]:
                msg = f"模板热加载成功 ({st['source_mode'].upper()}, 场景={st['scenes_count']})"
                self.toast_requested.emit(msg, "success")
                return True, msg
            msg = f"模板已重载但尚未就绪 ({st['status']})"
            self.toast_requested.emit(msg, "warning")
            return False, msg
        except Exception as exc:
            msg = f"模板热加载失败: {exc}"
            self.toast_requested.emit(msg, "error")
            return False, msg

    # ------------------------------------------------------------------
    # Stats & SQLite Queries & CSV Export
    # ------------------------------------------------------------------
    def get_dashboard_summary(self, source_mode: str | None = None) -> StatsSummary:
        return self.db.get_dashboard_summary(source_mode=source_mode)  # type: ignore[arg-type]

    def list_recent_sessions(
        self,
        limit: int = 20,
        mode: str | None = None,
        source_mode: str | None = None,
    ) -> list[RunSession]:
        return self.db.list_run_sessions(
            limit=limit,
            mode=mode,
            source_mode=source_mode,  # type: ignore[arg-type]
        )

    def get_period_stats(
        self,
        granularity: str = "daily",
        mode: str | None = None,
        source_mode: str | None = None,
        limit: int = 90,
    ) -> list[PeriodStatsRow]:
        return self.db.get_period_stats(
            granularity=granularity,  # type: ignore[arg-type]
            mode=mode,
            source_mode=source_mode,  # type: ignore[arg-type]
            limit=limit,
        )

    def get_mode_breakdown(self, source_mode: str | None = None) -> list[PeriodStatsRow]:
        return self.db.get_mode_breakdown(source_mode=source_mode)  # type: ignore[arg-type]

    def get_hourly_yield(self, source_mode: str | None = None) -> tuple[float, float]:
        return self.db.get_hourly_yield(source_mode=source_mode)  # type: ignore[arg-type]

    def list_battles(
        self,
        session_uuid: str | None = None,
        source_mode: str | None = None,
        limit: int = 200,
    ) -> list[BattleRecord]:
        return self.db.list_battles(
            session_uuid=session_uuid,
            source_mode=source_mode,  # type: ignore[arg-type]
            limit=limit,
        )

    def list_diagnostic_records(self, limit: int = 50) -> list[DiagnosticRecord]:
        return self.db.list_diagnostic_records(limit=limit)

    def export_sessions_csv(
        self,
        output_path: Path,
        *,
        mode: str | None = None,
        source_mode: str | None = None,
    ) -> int:
        cnt = self.db.export_sessions_csv(
            output_path,
            mode=mode,
            source_mode=source_mode,  # type: ignore[arg-type]
        )
        self.toast_requested.emit(f"已导出 {cnt} 条运行记录至 {output_path.name}", "success")
        return cnt

    def export_daily_stats_csv(
        self,
        output_path: Path,
        *,
        mode: str | None = None,
        source_mode: str | None = None,
    ) -> int:
        cnt = self.db.export_daily_stats_csv(
            output_path,
            mode=mode,
            source_mode=source_mode,  # type: ignore[arg-type]
        )
        self.toast_requested.emit(f"已导出 {cnt} 条统计数据至 {output_path.name}", "success")
        return cnt

    # ------------------------------------------------------------------
    # Logs
    # ------------------------------------------------------------------
    def get_log_entries(
        self,
        limit: int = 500,
        min_level: str | None = None,
    ) -> list[LogRecordSnapshot]:
        return get_ring_buffer().entries(limit=limit, min_level=min_level)

    def clear_log_buffer(self) -> None:
        get_ring_buffer().clear()

    def get_log_file_path(self) -> Path | None:
        return get_active_log_file()

    # ------------------------------------------------------------------
    # Licensing (never logs or retains plaintext activation codes)
    # ------------------------------------------------------------------
    def get_license_status(self) -> dict[str, Any]:
        summary = get_license_gate().status_summary()
        summary["client_available"] = self.licensing_client is not None
        summary["client_error"] = self._client_error
        return summary

    def get_device_info(self) -> dict[str, str]:
        return {
            "device_id": self.identity.device_id,
            "public_key_sha256": self.identity.public_key_sha256,
            "device_label": self.identity.device_label,
            "fingerprint_prefix": self.identity.fingerprint_hash[:16] + "...",
            "created_at": self.identity.created_at,
        }

    def activate_license(self, activation_code: str) -> tuple[bool, str]:
        if self.licensing_client is None:
            msg = self._client_error or "授权客户端不可用，请检查服务端 URL 设置"
            return False, msg
        cleaned = (activation_code or "").strip()
        if not cleaned:
            return False, "请输入激活码"
        try:
            self.licensing_client.activate(cleaned, app_version=__version__)
            self._last_gate_stop_key = None
            self.license_changed.emit(self.get_license_status())
            self.toast_requested.emit("设备授权激活成功", "success")
            return True, "设备授权激活成功"
        except LicensingApiError as exc:
            return False, f"激活失败 ({exc.code}): {exc.message}"
        except LicenseCheckError as exc:
            return False, f"凭证校验失败 ({exc.code}): {exc}"
        except Exception as exc:
            return False, f"激活请求失败: {exc}"

    def activate_license_async(self, activation_code: str) -> None:
        cleaned = (activation_code or "").strip()

        def _done(res: Any, err: Any) -> None:
            if err is not None:
                msg = f"激活请求异常: {err}"
                self.operation_completed.emit("activate", False, msg)
                self.toast_requested.emit(msg, "error")
                return
            ok, msg = res
            self.license_changed.emit(self.get_license_status())
            self.operation_completed.emit("activate", ok, msg)
            if ok:
                self.toast_requested.emit(msg, "success")
            else:
                self.toast_requested.emit(msg, "error")

        self._run_async(self.activate_license, _done, cleaned)

    def refresh_license(self) -> tuple[bool, str]:
        if self.licensing_client is None:
            return False, self._client_error or "授权客户端不可用"
        if self.license_gate is None:
            return False, "授权门禁未初始化"
        license_id = self.license_gate.current_license_id()
        if not license_id:
            return False, "当前尚未激活，无授权记录可刷新"
        try:
            self.licensing_client.heartbeat(license_id, app_version=__version__)
            self._last_gate_stop_key = None
            self.license_changed.emit(self.get_license_status())
            return True, "授权状态已与服务端同步"
        except LicensingApiError as exc:
            if exc.status_code == 403 and self.license_gate is not None:
                self.license_gate.invalidate(exc.code, exc.message)
            self.license_changed.emit(self.get_license_status())
            return False, f"心跳校验失败 ({exc.code}): {exc.message}"
        except Exception as exc:
            self.license_changed.emit(self.get_license_status())
            return False, f"联网刷新失败（离线宽限规则继续生效）: {exc}"

    def refresh_license_async(self) -> None:
        def _done(res: Any, err: Any) -> None:
            if err is not None:
                msg = f"刷新授权异常: {err}"
                self.operation_completed.emit("heartbeat", False, msg)
                self.toast_requested.emit(msg, "error")
                return
            ok, msg = res
            self.operation_completed.emit("heartbeat", ok, msg)
            self.toast_requested.emit(msg, "success" if ok else "warning")

        self._run_async(self.refresh_license, _done)

    # ------------------------------------------------------------------
    # Settings & Theme
    # ------------------------------------------------------------------
    def get_app_config(self) -> AppConfig:
        return self.app_config

    def save_app_config(self, cfg: AppConfig) -> tuple[bool, str]:
        try:
            validated = cfg.validate()
            prev_theme = self.app_config.theme
            prev_url = self.app_config.server_url
            prev_channel = self.app_config.update_channel
            prev_source = self.app_config.source_mode

            self.app_config = validated
            save_app_config_file(validated, path=self.paths.config_file)

            self.capture_manager.set_backend_mode(validated.capture_backend)
            self.capture_manager.fps_controller.fps_idle = validated.fps_idle
            self.capture_manager.fps_controller.fps_active = validated.fps_active
            self.capture_manager.fps_controller.fps_low_resource = validated.fps_low_resource
            self.capture_manager.set_low_resource_mode(validated.low_resource_mode)
            if self._runner is not None:
                self._runner.app_config = validated
                self._runner.set_low_resource_mode(validated.low_resource_mode)
                self._runner.anomaly.diagnostic_screenshot_enabled = validated.diagnostic_screenshot_enabled
                self._runner.anomaly.diagnostic_max_mb = validated.diagnostic_quota_mb
            logging.getLogger("tankpilot").setLevel(
                getattr(logging, validated.log_level.upper(), logging.INFO)
            )

            if validated.server_url != prev_url:
                if self.licensing_client is not None:
                    try:
                        self.licensing_client.close()
                    except Exception:
                        pass
                self.licensing_client = self._build_licensing_client(validated.server_url)
                self.terms_service = self._build_terms_service()
                if self.license_poller is not None and self.licensing_client is not None:
                    self.license_poller.client = self.licensing_client

            if validated.update_channel != prev_channel and self.update_manager is not None:
                self.update_manager.channel = validated.update_channel

            if validated.source_mode != prev_source:
                self.switch_source_mode(validated.source_mode)

            if validated.theme != prev_theme:
                self.theme_changed.emit(validated.theme)

            self.pages_refresh_requested.emit()
            self.toast_requested.emit("软件设置已保存并应用", "success")
            return True, "软件设置已保存并应用"
        except Exception as exc:
            msg = f"保存设置失败: {exc}"
            self.toast_requested.emit(msg, "error")
            return False, msg

    def set_theme(self, theme: str) -> None:
        cleaned = "light" if str(theme).strip().lower() == "light" else "dark"
        if self.app_config.theme != cleaned:
            self.app_config.theme = cleaned  # type: ignore[assignment]
            try:
                save_app_config_file(self.app_config, path=self.paths.config_file)
            except Exception as exc:
                logger.warning("Failed persisting theme setting: %s", exc)
        self.theme_changed.emit(cleaned)

    def toggle_theme(self) -> str:
        next_theme = "light" if self.app_config.theme == "dark" else "dark"
        self.set_theme(next_theme)
        return next_theme

    def set_low_resource_mode(self, enabled: bool) -> None:
        self.app_config.low_resource_mode = bool(enabled)
        self.capture_manager.set_low_resource_mode(bool(enabled))
        if self._runner is not None:
            self._runner.set_low_resource_mode(bool(enabled))
        try:
            save_app_config_file(self.app_config, path=self.paths.config_file)
        except Exception:
            pass
        self.pages_refresh_requested.emit()

    # ------------------------------------------------------------------
    # Terms, Updates & Diagnostics
    # ------------------------------------------------------------------
    def get_current_terms(self) -> TermsDocument:
        cached = self.terms_service.load_cached_terms()
        if cached is not None:
            return cached
        return self.terms_service.load_embedded_default_terms()

    def refresh_terms_async(self) -> None:
        def _done(res: Any, err: Any) -> None:
            if err is not None:
                self.toast_requested.emit(f"获取最新条款失败: {err}", "warning")
                return
            if isinstance(res, TermsDocument):
                self.terms_loaded.emit(res)
                self.toast_requested.emit(f"当前条款版本: {res.version} ({res.source})", "info")

        self._run_async(self.terms_service.get_latest_terms, _done, timeout=4.0)

    def get_update_status(self) -> dict[str, Any]:
        return {
            "current_version": __version__,
            "current_version_code": VERSION_CODE,
            "channel": self.app_config.update_channel,
            "update_manager_available": self.update_manager is not None,
            "client_available": self.licensing_client is not None,
            "latest_manifest": self._latest_update_manifest,
            "staged_update": self._latest_staged_update,
        }

    def check_for_updates(self) -> dict[str, Any]:
        if self.licensing_client is None:
            return {"ok": False, "has_update": False, "error": self._client_error or "授权/更新服务端不可用"}
        if self.update_manager is None:
            return {"ok": False, "has_update": False, "error": "更新公钥未配置，无法校验更新清单"}
        try:
            raw_manifest = self.licensing_client.fetch_update_manifest(
                channel=self.app_config.update_channel,
                timeout=5.0,
            )
            verified = self.update_manager.verify_manifest(raw_manifest)
            has_upd = self.update_manager.has_update(verified)
            self._latest_update_manifest = verified
            return {
                "ok": True,
                "has_update": has_upd,
                "manifest": verified,
                "staged": self._latest_staged_update,
                "error": "",
            }
        except LicensingApiError as exc:
            if exc.status_code == 404:
                return {"ok": True, "has_update": False, "manifest": None, "error": ""}
            return {"ok": False, "has_update": False, "error": f"{exc.code}: {exc.message}"}
        except Exception as exc:
            return {"ok": False, "has_update": False, "error": str(exc)}

    def check_for_updates_async(self) -> None:
        def _done(res: Any, err: Any) -> None:
            if err is not None:
                payload = {"ok": False, "has_update": False, "error": str(err)}
            else:
                payload = dict(res)
            self.update_checked.emit(payload)
            if payload.get("ok"):
                if payload.get("has_update"):
                    m: UpdateManifest = payload["manifest"]
                    self.toast_requested.emit(f"发现新版本 {m.version}（需下载并由您确认后安装）", "info")
                else:
                    self.toast_requested.emit("当前已是最新版本", "success")
            else:
                self.toast_requested.emit(f"检查更新失败: {payload.get('error', '')}", "warning")

        self._run_async(self.check_for_updates, _done)

    def download_update_async(self, manifest: UpdateManifest | dict[str, Any] | None = None) -> None:
        target = manifest or self._latest_update_manifest
        if target is None or self.update_manager is None:
            self.toast_requested.emit("没有可下载的已验签更新清单", "warning")
            return

        def _done(res: Any, err: Any) -> None:
            if err is not None:
                msg = f"更新包下载/校验失败: {err}"
                self.operation_completed.emit("download_update", False, msg)
                self.toast_requested.emit(msg, "error")
                return
            self._latest_staged_update = res
            msg = f"更新包 {res.manifest.version} 已完成 Ed25519 与 SHA-256 校验，等待您的安装确认"
            self.operation_completed.emit("download_update", True, msg)
            self.update_checked.emit(
                {
                    "ok": True,
                    "has_update": True,
                    "manifest": res.manifest,
                    "staged": res,
                    "error": "",
                }
            )
            self.toast_requested.emit(msg, "success")

        self._run_async(self.update_manager.download_and_stage, _done, target)

    def _request_quit_for_update(self) -> None:
        self.shutdown()
        self.quit_requested.emit()

    def apply_staged_update(
        self,
        staged: StagedUpdate | None = None,
        *,
        user_confirmed: bool = False,
    ) -> tuple[bool, str]:
        target = staged or self._latest_staged_update
        if target is None or self.update_manager is None:
            return False, "没有已准备好的更新包"
        if not user_confirmed:
            return False, "必须由用户明确确认后才能应用更新"
        try:
            install_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
            target_exe = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else (install_dir / "tankpilot" / "ui" / "app.py")
            self.update_manager.apply_staged_update(
                target,
                install_dir=install_dir,
                target_exe=target_exe,
                user_confirmed=True,
            )
            self.toast_requested.emit("已启动安全换包程序，即将退出并完成更新", "info")
            QTimer.singleShot(0, self._request_quit_for_update)
            return True, "已启动安全换包程序"
        except Exception as exc:
            msg = f"启动更新换包失败: {exc}"
            self.toast_requested.emit(msg, "error")
            return False, msg

    def export_diagnostics_zip(self, output_path: Path) -> tuple[bool, str]:
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                log_file = get_active_log_file()
                if log_file is not None and log_file.is_file():
                    zf.write(log_file, arcname=f"logs/{log_file.name}")

                ring_lines = get_ring_buffer().lines(limit=1000)
                zf.writestr("logs/ring_buffer.log", "\n".join(ring_lines))

                diag_records = self.db.list_diagnostic_records(limit=100)
                summary_lines = [
                    f"version={__version__} ({VERSION_CODE})",
                    f"source_mode={self.app_config.source_mode}",
                    f"device_id={self.identity.device_id}",
                    f"license_status={self.get_license_status()}",
                    f"diagnostics_count={len(diag_records)}",
                ]
                for rec in diag_records:
                    summary_lines.append(
                        f"[{rec.created_at}] {rec.error_code}: {redact_text(rec.message)}"
                    )
                    if rec.screenshot_path:
                        sp = Path(rec.screenshot_path)
                        if sp.is_file():
                            zf.write(sp, arcname=f"screenshots/{sp.name}")

                zf.writestr("diagnostics_summary.txt", "\n".join(summary_lines))
            self.toast_requested.emit(f"本地诊断包已导出: {output_path.name}", "success")
            return True, str(output_path)
        except Exception as exc:
            logger.debug("export_diagnostics_zip error: %s", traceback.format_exc())
            msg = f"导出诊断包失败: {exc}"
            self.toast_requested.emit(msg, "error")
            return False, msg


__all__ = ["TankPilotController"]
