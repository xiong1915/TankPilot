"""CaptureManager: WGC->BitBlt fallback, dynamic FPS, dHash deduplication, and telemetry."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Literal

import cv2
import numpy as np

from tankpilot.capture.base import (
    CaptureAccessDeniedError,
    CaptureBackend,
    CaptureError,
    CaptureIneligibleError,
    CaptureStats,
    FramePacket,
)
from tankpilot.capture.bitblt_backend import BitBltCaptureBackend
from tankpilot.capture.wgc_backend import WgcCaptureBackend
from tankpilot.capture.window_finder import (
    UIPI_ELEVATION_MESSAGE,
    WindowInfo,
    inspect_window,
    rebind_window_target,
)

BackendMode = Literal["auto", "wgc", "bitblt"]
ACTIVE_SCENES = frozenset({"in_battle", "battle", "active", "matchmaking", "IN_BATTLE", "MATCHMAKING"})


def compute_dhash(image: np.ndarray, hash_size: int = 8) -> int:
    """Compute a 64-bit difference hash (dHash) for duplicate frame detection."""
    if image is None or image.size == 0:
        return 0
    if image.ndim == 3 and image.shape[2] >= 3:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    else:
        gray = image
    resized = cv2.resize(gray, (hash_size + 1, hash_size), interpolation=cv2.INTER_AREA)
    diff = resized[:, 1:] > resized[:, :-1]
    value = 0
    for bit in diff.flatten():
        value = (value << 1) | int(bool(bit))
    return value


def hamming_distance(hash_a: int, hash_b: int) -> int:
    """Return Hamming distance between two integer perceptual hashes."""
    return (int(hash_a) ^ int(hash_b)).bit_count()


class DynamicFPSController:
    """Dynamic frame-rate scheduler adapting to scene activity and low-resource mode."""

    def __init__(
        self,
        *,
        fps_idle: float = 2.0,
        fps_active: float = 15.0,
        fps_low_resource: float = 5.0,
        low_resource_mode: bool = False,
    ) -> None:
        self.fps_idle = max(0.5, float(fps_idle))
        self.fps_active = max(0.5, float(fps_active))
        self.fps_low_resource = max(0.5, float(fps_low_resource))
        self.low_resource_mode = bool(low_resource_mode)
        self.scene_state: str = "idle"
        self._last_capture_ts: float = 0.0

    @property
    def target_fps(self) -> float:
        base = self.fps_active if self.scene_state in ACTIVE_SCENES else self.fps_idle
        if self.low_resource_mode:
            return min(base, self.fps_low_resource)
        return base

    @property
    def min_interval_seconds(self) -> float:
        return 1.0 / max(0.5, self.target_fps)

    def should_capture(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        if self._last_capture_ts <= 0.0:
            return True
        return (ts - self._last_capture_ts) >= self.min_interval_seconds

    def mark_captured(self, now: float | None = None) -> None:
        self._last_capture_ts = time.monotonic() if now is None else now

    def reset(self) -> None:
        self._last_capture_ts = 0.0


class CaptureManager:
    """Coordinates WGC/BitBlt capture backends, fallback, dynamic FPS, and deduplication."""

    def __init__(
        self,
        *,
        backend_mode: BackendMode = "auto",
        fps_idle: float = 2.0,
        fps_active: float = 15.0,
        fps_low_resource: float = 5.0,
        low_resource_mode: bool = False,
        dedup_enabled: bool = False,
        dedup_threshold: int = 3,
        reject_pure_color: bool = False,
        wgc_recovery_interval_s: float = 30.0,
        wgc_backend: CaptureBackend | None = None,
        bitblt_backend: CaptureBackend | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.backend_mode: BackendMode = backend_mode
        self.fps_controller = DynamicFPSController(
            fps_idle=fps_idle,
            fps_active=fps_active,
            fps_low_resource=fps_low_resource,
            low_resource_mode=low_resource_mode,
        )
        self.dedup_enabled = bool(dedup_enabled)
        self.dedup_threshold = max(0, int(dedup_threshold))
        self.reject_pure_color = bool(reject_pure_color)
        self._wgc_recovery_interval_s = max(5.0, float(wgc_recovery_interval_s))

        self._wgc: CaptureBackend = wgc_backend or WgcCaptureBackend()
        self._bitblt: CaptureBackend = bitblt_backend or BitBltCaptureBackend()
        self._active: CaptureBackend | None = None
        self._hwnd: int = 0
        self._target_pid: int = 0
        self._target_title: str = ""
        self._target_process_name: str = ""
        self._target_info: WindowInfo | None = None
        self._last_wgc_attempt: float = 0.0
        self._last_dhash: int | None = None
        self._last_frame_size: tuple[int, int] | None = None
        self._consecutive_failures: int = 0
        self._consecutive_pure_color: int = 0

        self._stats = CaptureStats()
        self._latencies_ms: deque[float] = deque(maxlen=60)
        self._frame_times: deque[float] = deque(maxlen=60)

    @property
    def hwnd(self) -> int:
        return self._hwnd

    @property
    def target_window_info(self) -> WindowInfo | None:
        with self._lock:
            return self._target_info

    @property
    def stats(self) -> CaptureStats:
        with self._lock:
            return CaptureStats(
                fps=self._stats.fps,
                avg_latency_ms=self._stats.avg_latency_ms,
                last_latency_ms=self._stats.last_latency_ms,
                frames_captured=self._stats.frames_captured,
                failure_count=self._stats.failure_count,
                pure_color_count=self._stats.pure_color_count,
                dropped_duplicates=self._stats.dropped_duplicates,
                active_backend=self._stats.active_backend,
                recovery_count=self._stats.recovery_count,
                rebind_count=self._stats.rebind_count,
                last_error=self._stats.last_error,
            )

    def set_scene_state(self, scene_state: str) -> None:
        with self._lock:
            self.fps_controller.scene_state = scene_state

    def set_low_resource_mode(self, enabled: bool) -> None:
        with self._lock:
            self.fps_controller.low_resource_mode = bool(enabled)

    def set_backend_mode(self, mode: BackendMode) -> None:
        with self._lock:
            if mode not in ("auto", "wgc", "bitblt"):
                raise ValueError(f"Unsupported backend_mode: {mode!r}")
            self.backend_mode = mode
            self._active = None
            if self._hwnd > 0:
                self._select_backend_for_hwnd(self._hwnd)

    def attach(self, hwnd: int) -> str:
        """Attach to target HWND and select initial capture backend."""
        with self._lock:
            target = int(hwnd)
            info = inspect_window(target)
            if info is None or not info.exists:
                raise CaptureIneligibleError("目标窗口不存在或已关闭")
            if not info.uipi_accessible:
                raise CaptureAccessDeniedError(info.uipi_error or UIPI_ELEVATION_MESSAGE)
            self._hwnd = target
            self._target_pid = info.process_id
            self._target_title = info.title
            self._target_process_name = info.process_name
            self._target_info = info
            self._last_dhash = None
            self._last_frame_size = None
            self._consecutive_failures = 0
            self._consecutive_pure_color = 0
            self.fps_controller.reset()
            backend = self._select_backend_for_hwnd(target)
            return backend.name

    def _try_rebind_target(self) -> bool:
        """Attempt to rebind to a recreated top-level HWND for the same game process/title."""
        if self._hwnd <= 0 and self._target_pid <= 0 and not self._target_title:
            return False
        cur = inspect_window(self._hwnd) if self._hwnd > 0 else None
        if (
            cur is not None
            and cur.exists
            and cur.visible
            and not cur.minimized
            and cur.client_width > 0
            and cur.client_height > 0
        ):
            self._target_info = cur
            return False

        rebound = rebind_window_target(
            self._hwnd,
            last_pid=self._target_pid,
            last_title=self._target_title,
            last_process_name=self._target_process_name,
            exclude_hwnd=self._hwnd,
        )
        if rebound is None or rebound.hwnd == self._hwnd:
            return False
        if not rebound.uipi_accessible:
            raise CaptureAccessDeniedError(rebound.uipi_error or UIPI_ELEVATION_MESSAGE)

        self._hwnd = rebound.hwnd
        self._target_pid = rebound.process_id or self._target_pid
        self._target_title = rebound.title or self._target_title
        self._target_process_name = rebound.process_name or self._target_process_name
        self._target_info = rebound
        self._last_dhash = None
        self._last_frame_size = None
        self._select_backend_for_hwnd(rebound.hwnd)
        self._stats.rebind_count += 1
        self._stats.recovery_count += 1
        return True

    def _select_backend_for_hwnd(self, hwnd: int) -> CaptureBackend:
        if self.backend_mode == "bitblt":
            self._bitblt.attach(hwnd)
            self._active = self._bitblt
            self._stats.active_backend = self._bitblt.name
            return self._bitblt

        if self.backend_mode == "wgc":
            if not self._wgc.is_available():
                raise CaptureIneligibleError("WGC 后端在当前系统或冷却期不可用")
            self._wgc.attach(hwnd)
            self._active = self._wgc
            self._stats.active_backend = self._wgc.name
            return self._wgc

        # auto: try WGC first, fall back to BitBlt
        self._last_wgc_attempt = time.monotonic()
        if self._wgc.is_available():
            try:
                self._wgc.attach(hwnd)
                self._active = self._wgc
                self._stats.active_backend = self._wgc.name
                return self._wgc
            except CaptureAccessDeniedError:
                raise
            except CaptureError as exc:
                self._stats.last_error = f"WGC attach fallback: {exc}"

        self._bitblt.attach(hwnd)
        self._active = self._bitblt
        self._stats.active_backend = self._bitblt.name
        return self._bitblt

    def _maybe_recover_wgc(self) -> None:
        if self.backend_mode != "auto" or self._hwnd <= 0:
            return
        if self._active is self._wgc:
            return
        now = time.monotonic()
        if (now - self._last_wgc_attempt) < self._wgc_recovery_interval_s:
            return
        self._last_wgc_attempt = now
        if not self._wgc.is_available():
            return
        try:
            self._wgc.attach(self._hwnd)
            self._active = self._wgc
            self._stats.active_backend = self._wgc.name
            self._stats.recovery_count += 1
        except CaptureError:
            pass

    def capture_frame(self, *, respect_fps: bool = False) -> FramePacket | None:
        """Capture one frame using the active backend with fallback & optional deduplication."""
        with self._lock:
            if self._hwnd <= 0:
                return None
            if respect_fps and not self.fps_controller.should_capture():
                return None

            if self._active is None:
                self._select_backend_for_hwnd(self._hwnd)
            else:
                self._maybe_recover_wgc()

            t0 = time.perf_counter()
            packet: FramePacket | None = None
            assert self._active is not None
            try:
                packet = self._active.capture_frame()
            except CaptureAccessDeniedError as exc:
                self._stats.failure_count += 1
                self._stats.last_error = str(exc)
                raise
            except CaptureError as exc:
                self._stats.failure_count += 1
                self._consecutive_failures += 1
                self._stats.last_error = str(exc)
                if self._try_rebind_target():
                    assert self._active is not None
                    try:
                        packet = self._active.capture_frame()
                    except CaptureAccessDeniedError:
                        raise
                    except CaptureError as exc_rebind:
                        self._stats.failure_count += 1
                        self._stats.last_error = str(exc_rebind)
                        packet = None
                if packet is None and self.backend_mode == "auto" and self._active is self._wgc:
                    # Immediate fallback to BitBlt
                    self._bitblt.attach(self._hwnd)
                    self._active = self._bitblt
                    self._stats.active_backend = self._bitblt.name
                    self._stats.recovery_count += 1
                    try:
                        packet = self._bitblt.capture_frame()
                    except CaptureAccessDeniedError:
                        raise
                    except CaptureError as exc2:
                        self._stats.failure_count += 1
                        self._stats.last_error = str(exc2)
                        return None
                elif packet is None:
                    return None

            if packet is None:
                self._stats.failure_count += 1
                self._consecutive_failures += 1
                return None

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.fps_controller.mark_captured()
            self._consecutive_failures = 0

            if packet.is_pure_color:
                self._stats.pure_color_count += 1
                self._consecutive_pure_color += 1
                if self.reject_pure_color:
                    if (
                        self.backend_mode == "auto"
                        and self._active is self._wgc
                        and self._consecutive_pure_color >= 3
                    ):
                        # Switch to BitBlt if WGC yields repeated solid/black frames
                        self._bitblt.attach(self._hwnd)
                        self._active = self._bitblt
                        self._stats.active_backend = self._bitblt.name
                        self._stats.recovery_count += 1
                    return None
            else:
                self._consecutive_pure_color = 0

            cur_size = (int(packet.width), int(packet.height))
            resolution_changed = (
                self._last_frame_size is not None and cur_size != self._last_frame_size
            )
            if resolution_changed:
                self._last_dhash = None

            if self.dedup_enabled:
                cur_hash = compute_dhash(packet.image)
                if (
                    not resolution_changed
                    and self._last_dhash is not None
                    and hamming_distance(self._last_dhash, cur_hash) <= self.dedup_threshold
                ):
                    self._stats.dropped_duplicates += 1
                    return None
                self._last_dhash = cur_hash

            self._last_frame_size = cur_size

            self._stats.frames_captured += 1
            self._stats.last_latency_ms = round(elapsed_ms, 2)
            self._latencies_ms.append(elapsed_ms)
            self._stats.avg_latency_ms = round(sum(self._latencies_ms) / len(self._latencies_ms), 2)

            now_mono = time.monotonic()
            self._frame_times.append(now_mono)
            if len(self._frame_times) >= 2:
                span = self._frame_times[-1] - self._frame_times[0]
                if span > 0:
                    self._stats.fps = round((len(self._frame_times) - 1) / span, 2)

            return packet

    def reset_dedup(self) -> None:
        with self._lock:
            self._last_dhash = None
            self._last_frame_size = None

    def close(self) -> None:
        with self._lock:
            for backend in (self._wgc, self._bitblt):
                try:
                    backend.close()
                except Exception:
                    pass
            self._active = None
            self._hwnd = 0
            self._target_pid = 0
            self._target_title = ""
            self._target_process_name = ""
            self._target_info = None
            self._last_frame_size = None
            self._stats.active_backend = "none"

    def __enter__(self) -> CaptureManager:
        return self

    def __exit__(self, exc_type: object, exc_val: object, tb: object) -> None:
        self.close()


__all__ = [
    "BackendMode",
    "CaptureManager",
    "DynamicFPSController",
    "compute_dhash",
    "hamming_distance",
]
