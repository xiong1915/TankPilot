"""Real system resource & pipeline performance metrics collector (psutil + honest GPU probe)."""

from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone

import psutil


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True, slots=True)
class MetricsSample:
    """Real measured process resource & capture/vision latency telemetry."""

    timestamp: str
    cpu_percent: float
    memory_rss_mb: float
    handle_count: int
    thread_count: int
    capture_fps: float
    capture_latency_ms: float
    recognize_latency_ms: float
    ocr_latency_ms: float
    gpu_usage_percent: float | None
    gpu_status: str  # "不可用" when not queryable without vendor SDK; never faked


class _WinGpuPdhProbe:
    """Best-effort standard Windows PDH GPU Engine counter probe (no vendor SDK / no subprocess)."""

    def __init__(self) -> None:
        self._available = False
        self._query = ctypes.c_void_p()
        self._counter = ctypes.c_void_p()
        self._pdh = None
        self._primed = False
        try:
            pdh = ctypes.WinDLL("pdh", use_last_error=True)
            pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
            pdh.PdhOpenQueryW.restype = ctypes.c_long
            pdh.PdhAddEnglishCounterW.argtypes = [
                ctypes.c_void_p,
                wintypes.LPCWSTR,
                ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_void_p),
            ]
            pdh.PdhAddEnglishCounterW.restype = ctypes.c_long
            pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
            pdh.PdhCollectQueryData.restype = ctypes.c_long
            pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
            pdh.PdhCloseQuery.restype = ctypes.c_long

            class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
                _fields_ = [
                    ("CStatus", wintypes.DWORD),
                    ("doubleValue", ctypes.c_double),
                ]

            self._val_cls = _PDH_FMT_COUNTERVALUE
            pdh.PdhGetFormattedCounterValue.argtypes = [
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(_PDH_FMT_COUNTERVALUE),
            ]
            pdh.PdhGetFormattedCounterValue.restype = ctypes.c_long

            q = ctypes.c_void_p()
            if pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) == 0:
                c = ctypes.c_void_p()
                pid = os.getpid()
                path = rf"\GPU Engine(pid_{pid}_*)\Utilization Percentage"
                if pdh.PdhAddEnglishCounterW(q, path, 0, ctypes.byref(c)) == 0:
                    pdh.PdhCollectQueryData(q)
                    self._pdh = pdh
                    self._query = q
                    self._counter = c
                    self._available = True
                else:
                    pdh.PdhCloseQuery(q)
        except Exception:
            self._available = False

    def sample(self) -> tuple[float | None, str]:
        if not self._available or self._pdh is None:
            return None, "不可用"
        try:
            if self._pdh.PdhCollectQueryData(self._query) != 0:
                return None, "不可用"
            if not self._primed:
                self._primed = True
                return None, "不可用"
            PDH_FMT_DOUBLE = 0x00000200
            val = self._val_cls()
            ctype = wintypes.DWORD(0)
            rc = self._pdh.PdhGetFormattedCounterValue(
                self._counter, PDH_FMT_DOUBLE, ctypes.byref(ctype), ctypes.byref(val)
            )
            if rc == 0 and val.CStatus in (0, 1):
                pct = max(0.0, min(100.0, float(val.doubleValue)))
                return round(pct, 2), "可用"
            return None, "不可用"
        except Exception:
            return None, "不可用"

    def close(self) -> None:
        if self._pdh is not None and self._query:
            try:
                self._pdh.PdhCloseQuery(self._query)
            except Exception:
                pass
            self._query = ctypes.c_void_p()
            self._available = False


class ResourceMetricsCollector:
    """Samples real OS process CPU%, RSS memory, handle count, and pipeline latencies."""

    def __init__(self, *, pid: int | None = None, enable_gpu_probe: bool = True) -> None:
        self._lock = threading.Lock()
        self._process = psutil.Process(pid or os.getpid())
        # Prime psutil CPU measurement so subsequent non-blocking calls return meaningful deltas.
        try:
            self._process.cpu_percent(interval=None)
        except Exception:
            pass
        self._gpu_probe = _WinGpuPdhProbe() if enable_gpu_probe else None
        self._latest: MetricsSample | None = None

    def sample(
        self,
        *,
        capture_fps: float = 0.0,
        capture_latency_ms: float = 0.0,
        recognize_latency_ms: float = 0.0,
        ocr_latency_ms: float = 0.0,
    ) -> MetricsSample:
        with self._lock:
            try:
                cpu = round(float(self._process.cpu_percent(interval=None)), 2)
            except Exception:
                cpu = 0.0
            try:
                mem_rss_mb = round(float(self._process.memory_info().rss) / (1024.0 * 1024.0), 3)
            except Exception:
                mem_rss_mb = 0.0
            try:
                handles = int(self._process.num_handles()) if hasattr(self._process, "num_handles") else int(self._process.num_fds())
            except Exception:
                handles = 0
            try:
                threads = int(self._process.num_threads())
            except Exception:
                threads = 0

            if self._gpu_probe is not None:
                gpu_pct, gpu_status = self._gpu_probe.sample()
            else:
                gpu_pct, gpu_status = None, "不可用"

            sample = MetricsSample(
                timestamp=_utc_now_iso(),
                cpu_percent=cpu,
                memory_rss_mb=mem_rss_mb,
                handle_count=handles,
                thread_count=threads,
                capture_fps=round(float(capture_fps), 2),
                capture_latency_ms=round(float(capture_latency_ms), 2),
                recognize_latency_ms=round(float(recognize_latency_ms), 2),
                ocr_latency_ms=round(float(ocr_latency_ms), 2),
                gpu_usage_percent=gpu_pct,
                gpu_status=gpu_status,
            )
            self._latest = sample
            return sample

    @property
    def latest(self) -> MetricsSample | None:
        with self._lock:
            return self._latest

    def close(self) -> None:
        with self._lock:
            if self._gpu_probe is not None:
                self._gpu_probe.close()


__all__ = ["MetricsSample", "ResourceMetricsCollector"]
