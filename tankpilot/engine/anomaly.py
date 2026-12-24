"""Anomaly detection, finite retry policy, safety stops, and quota-pruned diagnostics."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from tankpilot.capture.process_monitor import ProcessHealthStatus
from tankpilot.core.db import TankPilotDB
from tankpilot.core.paths import get_paths
from tankpilot.vision.recognizer import SceneRecognitionResult

logger = logging.getLogger(__name__)

AnomalyDisposition = Literal[
    "none",
    "retry_popup",
    "recover",
    "pause",
    "stop",
    "fault_stop",
]


@dataclass(frozen=True, slots=True)
class AnomalyDecision:
    """Actionable decision returned by AnomalyMonitor for the current loop tick."""

    disposition: AnomalyDisposition
    error_code: str = ""
    message: str = ""
    action_target: str | None = None
    save_diagnostic: bool = False
    retry_attempt: int = 0
    retry_limit: int = 0


@dataclass
class AnomalyMonitor:
    """Tracks process/window loss, popups, unknown scenes, stalls, and finite retries."""

    max_retries_per_fault: int = 3
    consecutive_failure_limit: int = 3
    no_progress_timeout_seconds: float = 90.0
    unknown_scene_patience: int = 3
    diagnostic_screenshot_enabled: bool = True
    diagnostic_max_mb: int = 256
    diagnostics_dir: Path | None = None
    db: TankPilotDB | None = None

    _retry_counts: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _consecutive_failures: int = field(default=0, init=False, repr=False)
    _consecutive_unknown_frames: int = field(default=0, init=False, repr=False)
    _last_progress_ts: float = field(default_factory=time.monotonic, init=False, repr=False)
    _last_progress_marker: tuple[object, ...] | None = field(default=None, init=False, repr=False)
    _last_frame_bgr: np.ndarray | None = field(default=None, init=False, repr=False)

    def reset(self) -> None:
        self._retry_counts.clear()
        self._consecutive_failures = 0
        self._consecutive_unknown_frames = 0
        self._last_progress_ts = time.monotonic()
        self._last_progress_marker = None
        self._last_frame_bgr = None

    def update_last_frame(self, frame_bgr: np.ndarray | None) -> None:
        if frame_bgr is not None and frame_bgr.size > 0:
            self._last_frame_bgr = frame_bgr.copy()

    def mark_progress(self, marker: tuple[object, ...] | None = None, *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        if marker is None or marker != self._last_progress_marker:
            self._last_progress_marker = marker
            self._last_progress_ts = ts
            self._consecutive_failures = 0

    def reset_fault_retries(self, fault_key: str | None = None) -> None:
        if fault_key is None:
            self._retry_counts.clear()
        else:
            self._retry_counts.pop(fault_key, None)

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    def get_retry_count(self, fault_key: str) -> int:
        return self._retry_counts.get(fault_key, 0)

    def _increment_retry(self, fault_key: str) -> tuple[int, bool]:
        """Increment retry counter; return (attempt_number, exhausted)."""
        count = self._retry_counts.get(fault_key, 0) + 1
        self._retry_counts[fault_key] = count
        limit = max(0, int(self.max_retries_per_fault))
        return count, count > limit

    def _record_failure_and_decide(
        self,
        *,
        error_code: str,
        message: str,
        prefer_pause: bool = True,
    ) -> AnomalyDecision:
        self._consecutive_failures += 1
        if self._consecutive_failures >= max(1, int(self.consecutive_failure_limit)):
            return AnomalyDecision(
                disposition="fault_stop",
                error_code=error_code,
                message=f"{message}（连续失败 {self._consecutive_failures} 次，触发安全停止）",
                save_diagnostic=True,
                retry_attempt=self._consecutive_failures,
                retry_limit=self.consecutive_failure_limit,
            )
        return AnomalyDecision(
            disposition="pause" if prefer_pause else "fault_stop",
            error_code=error_code,
            message=message,
            save_diagnostic=True,
            retry_attempt=self._consecutive_failures,
            retry_limit=self.consecutive_failure_limit,
        )

    def evaluate_process_health(self, status: ProcessHealthStatus) -> AnomalyDecision:
        """Evaluate target process & window health status."""
        if status.healthy:
            self._retry_counts.pop("window_health", None)
            return AnomalyDecision(disposition="none")

        if status.reason_code == "uipi_restricted":
            return AnomalyDecision(
                disposition="pause",
                error_code="UIPI_RESTRICTED",
                message=status.message,
                save_diagnostic=False,
            )

        if status.reason_code in ("process_exited", "window_lost"):
            return AnomalyDecision(
                disposition="fault_stop",
                error_code=status.reason_code.upper(),
                message=status.message,
                save_diagnostic=True,
            )

        # window_hidden / prolonged_minimized
        return AnomalyDecision(
            disposition="pause",
            error_code=status.reason_code.upper(),
            message=status.message,
            save_diagnostic=True,
        )

    def evaluate_capture_failure(self, error_message: str = "") -> AnomalyDecision:
        """Handle transient capture failure with finite retries."""
        attempt, exhausted = self._increment_retry("capture_failure")
        if not exhausted:
            return AnomalyDecision(
                disposition="recover",
                error_code="CAPTURE_RETRY",
                message=f"画面捕获失败，正在第 {attempt}/{self.max_retries_per_fault} 次恢复: {error_message}",
                retry_attempt=attempt,
                retry_limit=self.max_retries_per_fault,
            )
        return self._record_failure_and_decide(
            error_code="CAPTURE_FAILED",
            message=f"画面捕获连续失败超过重试上限 ({self.max_retries_per_fault}): {error_message}",
            prefer_pause=False,
        )

    def evaluate_scene(
        self,
        recognition: SceneRecognitionResult,
        *,
        now: float | None = None,
        expect_progress: bool = True,
    ) -> AnomalyDecision:
        """Evaluate recognized scene for popups, unknown screens, unsupported resolution, and stalls."""
        ts = time.monotonic() if now is None else float(now)

        # 1. Unsupported resolution / exclusive fullscreen -> immediate safe pause
        if not recognition.resolution_check.supported:
            return AnomalyDecision(
                disposition="pause",
                error_code="UNSUPPORTED_MODE",
                message=recognition.resolution_check.diagnostic_zh,
                save_diagnostic=True,
            )

        # 2. Popups
        if recognition.scene == "POPUP_NETWORK_ERROR":
            self._consecutive_unknown_frames = 0
            attempt, exhausted = self._increment_retry("popup_network_error")
            if not exhausted:
                return AnomalyDecision(
                    disposition="retry_popup",
                    error_code="POPUP_NETWORK_ERROR",
                    message=f"检测到网络异常弹窗，执行第 {attempt}/{self.max_retries_per_fault} 次重连",
                    action_target="popup_network_retry",
                    retry_attempt=attempt,
                    retry_limit=self.max_retries_per_fault,
                )
            return self._record_failure_and_decide(
                error_code="NETWORK_RETRY_EXHAUSTED",
                message=f"网络异常弹窗重试超过上限 ({self.max_retries_per_fault} 次)",
                prefer_pause=False,
            )

        if recognition.scene == "POPUP_SHOP_GUARD":
            self._consecutive_unknown_frames = 0
            attempt, exhausted = self._increment_retry("popup_shop_guard")
            if not exhausted:
                return AnomalyDecision(
                    disposition="retry_popup",
                    error_code="POPUP_SHOP_GUARD",
                    message="检测到高危充值/购买弹窗，安全点击取消（严禁购买）",
                    action_target="popup_shop_cancel",
                    save_diagnostic=True,
                    retry_attempt=attempt,
                    retry_limit=self.max_retries_per_fault,
                )
            return AnomalyDecision(
                disposition="pause",
                error_code="SHOP_TRAP_PAUSE",
                message="反复出现购买确认弹窗，已触发安全暂停",
                save_diagnostic=True,
            )

        if recognition.scene == "POPUP_UNKNOWN":
            self._consecutive_unknown_frames = 0
            attempt, exhausted = self._increment_retry("popup_unknown")
            if not exhausted:
                return AnomalyDecision(
                    disposition="retry_popup",
                    error_code="POPUP_UNKNOWN",
                    message=f"检测到未知弹窗，尝试安全关闭 ({attempt}/{self.max_retries_per_fault})",
                    action_target="popup_unknown_close",
                    save_diagnostic=True,
                    retry_attempt=attempt,
                    retry_limit=self.max_retries_per_fault,
                )
            return self._record_failure_and_decide(
                error_code="POPUP_UNKNOWN_PERSIST",
                message=f"未知弹窗关闭重试超过上限 ({self.max_retries_per_fault} 次)，已暂停",
                prefer_pause=True,
            )

        # Popup cleared -> clear popup retry counters
        self._retry_counts.pop("popup_network_error", None)
        self._retry_counts.pop("popup_shop_guard", None)
        self._retry_counts.pop("popup_unknown", None)

        # 3. Unknown scene / low confidence
        if recognition.is_unknown or recognition.scene == "UNKNOWN":
            self._consecutive_unknown_frames += 1
            if self._consecutive_unknown_frames >= max(1, int(self.unknown_scene_patience)):
                return self._record_failure_and_decide(
                    error_code="UNKNOWN_SCENE",
                    message=(
                        f"连续 {self._consecutive_unknown_frames} 帧识别为未知界面或置信度不足 "
                        f"({recognition.confidence:.2f}, {recognition.reason})，已安全暂停"
                    ),
                    prefer_pause=True,
                )
            return AnomalyDecision(
                disposition="none",
                error_code="UNKNOWN_DEBOUNCE",
                message=f"未知界面缓冲观察 ({self._consecutive_unknown_frames}/{self.unknown_scene_patience})",
            )

        # Known non-popup scene recognized
        self._consecutive_unknown_frames = 0

        # 4. Stall / no-progress timeout check
        if expect_progress and self.no_progress_timeout_seconds > 0:
            stalled_for = max(0.0, ts - self._last_progress_ts)
            if stalled_for >= float(self.no_progress_timeout_seconds):
                attempt, exhausted = self._increment_retry("stall_timeout")
                self._last_progress_ts = ts  # Reset window so finite retry counts cleanly
                if not exhausted:
                    return AnomalyDecision(
                        disposition="recover",
                        error_code="NO_PROGRESS_TIMEOUT",
                        message=(
                            f"超过 {self.no_progress_timeout_seconds:.1f}s 无任务进展，"
                            f"触发第 {attempt}/{self.max_retries_per_fault} 次恢复"
                        ),
                        save_diagnostic=True,
                        retry_attempt=attempt,
                        retry_limit=self.max_retries_per_fault,
                    )
                return self._record_failure_and_decide(
                    error_code="STALL_TIMEOUT_EXHAUSTED",
                    message="长时间无进展且恢复重试耗尽，触发安全停止",
                    prefer_pause=False,
                )

        return AnomalyDecision(disposition="none")

    def handle_safety_block(self, reason: str) -> AnomalyDecision:
        """Shop/credential SafetyGuard trigger -> immediate safe pause + diagnostic."""
        return AnomalyDecision(
            disposition="pause",
            error_code="SAFETY_GUARD_BLOCKED",
            message=f"安全护栏拦截高危操作并暂停: {reason}",
            save_diagnostic=True,
        )

    def handle_uipi_error(self, message: str) -> AnomalyDecision:
        """UIPI elevation block -> immediate safe pause."""
        return AnomalyDecision(
            disposition="pause",
            error_code="UIPI_RESTRICTED",
            message=message,
            save_diagnostic=False,
        )

    def save_diagnostic_snapshot(
        self,
        *,
        session_uuid: str | None,
        error_code: str,
        message: str,
        frame_bgr: np.ndarray | None = None,
    ) -> Path | None:
        """Save local diagnostic screenshot (if enabled) and enforce disk quota via DB pruning."""
        shot_path: Path | None = None
        img = frame_bgr if (frame_bgr is not None and frame_bgr.size > 0) else self._last_frame_bgr

        if self.diagnostic_screenshot_enabled and img is not None:
            target_dir = self.diagnostics_dir or get_paths().diagnostics_dir
            target_dir.mkdir(parents=True, exist_ok=True)
            ts_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
            safe_code = "".join(c if (c.isalnum() or c in "_-") else "_" for c in error_code) or "DIAG"
            candidate = target_dir / f"diag_{ts_str}_{safe_code}.png"
            ok, buf = cv2.imencode(".png", img)
            if ok:
                candidate.write_bytes(buf.tobytes())
                shot_path = candidate

        if self.db is not None:
            try:
                self.db.add_diagnostic_record(
                    error_code=error_code,
                    message=message,
                    session_uuid=session_uuid,
                    screenshot_path=shot_path,
                )
                self.db.prune_diagnostics(
                    quota_mb=float(self.diagnostic_max_mb),
                    diagnostics_dir=self.diagnostics_dir,
                )
            except Exception as exc:
                logger.warning("Failed persisting diagnostic record: %s", exc)

        return shot_path


__all__ = [
    "AnomalyDecision",
    "AnomalyDisposition",
    "AnomalyMonitor",
]
