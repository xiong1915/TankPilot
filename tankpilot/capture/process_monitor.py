"""Target process and window health monitor (exit, lost window, prolonged minimize, UIPI)."""

from __future__ import annotations

import time
from dataclasses import dataclass

import psutil

from tankpilot.capture.window_finder import UIPI_ELEVATION_MESSAGE, WindowInfo, inspect_window


@dataclass(frozen=True, slots=True)
class ProcessHealthStatus:
    """Health evaluation snapshot for a monitored game process and window."""

    healthy: bool
    reason_code: str
    message: str
    window_exists: bool
    process_alive: bool
    minimized: bool
    minimized_duration_s: float
    uipi_accessible: bool
    window_info: WindowInfo | None = None


class ProcessMonitor:
    """Tracks process survival, window presence, UIPI status, and prolonged minimization."""

    def __init__(self, *, minimized_grace_seconds: float = 10.0) -> None:
        self._minimized_grace_seconds = max(0.5, float(minimized_grace_seconds))
        self._hwnd: int = 0
        self._pid: int = 0
        self._minimized_since: float | None = None

    @property
    def hwnd(self) -> int:
        return self._hwnd

    @property
    def pid(self) -> int:
        return self._pid

    def attach(self, hwnd: int, pid: int | None = None) -> None:
        self._hwnd = int(hwnd)
        self._minimized_since = None
        if pid is not None and pid > 0:
            self._pid = int(pid)
        else:
            info = inspect_window(self._hwnd)
            self._pid = info.process_id if info is not None else 0

    def _is_pid_alive(self) -> bool:
        if self._pid <= 0:
            return False
        try:
            proc = psutil.Process(self._pid)
            return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return False
        except psutil.AccessDenied:
            # Process exists but cannot open full details (UIPI will catch handle restriction).
            return psutil.pid_exists(self._pid)

    def check(self, now: float | None = None) -> ProcessHealthStatus:
        ts = time.monotonic() if now is None else now
        pid_alive = self._is_pid_alive() if self._pid > 0 else True
        info = inspect_window(self._hwnd) if self._hwnd > 0 else None

        if self._pid > 0 and not pid_alive:
            return ProcessHealthStatus(
                healthy=False,
                reason_code="process_exited",
                message="目标游戏进程已退出",
                window_exists=False,
                process_alive=False,
                minimized=False,
                minimized_duration_s=0.0,
                uipi_accessible=True,
                window_info=None,
            )

        if info is None or not info.exists:
            return ProcessHealthStatus(
                healthy=False,
                reason_code="window_lost",
                message="目标游戏窗口已关闭或丢失",
                window_exists=False,
                process_alive=pid_alive,
                minimized=False,
                minimized_duration_s=0.0,
                uipi_accessible=True,
                window_info=None,
            )

        if self._pid <= 0 and info.process_id > 0:
            self._pid = info.process_id

        if not info.uipi_accessible:
            return ProcessHealthStatus(
                healthy=False,
                reason_code="uipi_restricted",
                message=info.uipi_error or UIPI_ELEVATION_MESSAGE,
                window_exists=True,
                process_alive=True,
                minimized=info.minimized,
                minimized_duration_s=0.0,
                uipi_accessible=False,
                window_info=info,
            )

        if not info.visible:
            return ProcessHealthStatus(
                healthy=False,
                reason_code="window_hidden",
                message="目标游戏窗口不可见",
                window_exists=True,
                process_alive=True,
                minimized=info.minimized,
                minimized_duration_s=0.0,
                uipi_accessible=True,
                window_info=info,
            )

        if info.minimized:
            if self._minimized_since is None:
                self._minimized_since = ts
            duration = max(0.0, ts - self._minimized_since)
            if duration >= self._minimized_grace_seconds:
                return ProcessHealthStatus(
                    healthy=False,
                    reason_code="prolonged_minimized",
                    message=f"目标游戏窗口已持续最小化 {duration:.1f} 秒",
                    window_exists=True,
                    process_alive=True,
                    minimized=True,
                    minimized_duration_s=duration,
                    uipi_accessible=True,
                    window_info=info,
                )
            return ProcessHealthStatus(
                healthy=True,
                reason_code="minimized",
                message="目标游戏窗口暂处于最小化",
                window_exists=True,
                process_alive=True,
                minimized=True,
                minimized_duration_s=duration,
                uipi_accessible=True,
                window_info=info,
            )

        self._minimized_since = None
        return ProcessHealthStatus(
            healthy=True,
            reason_code="ok",
            message="目标窗口状态正常",
            window_exists=True,
            process_alive=True,
            minimized=False,
            minimized_duration_s=0.0,
            uipi_accessible=True,
            window_info=info,
        )


__all__ = ["ProcessHealthStatus", "ProcessMonitor"]
