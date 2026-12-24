"""Dual ALAS-pattern Timer and in-memory session-only ScheduledStartController."""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta
from typing import Callable

_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class Timer:
    """Dual-constraint timer requiring BOTH elapsed >= limit_seconds AND checks >= min_checks.

    Adopted from AzurLaneAutoScript (`module/base/timer.py`) to prevent slow devices
    from timing out after only a single frame check.
    """

    def __init__(
        self,
        limit_seconds: float,
        min_checks: int = 0,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.limit_seconds = max(0.0, float(limit_seconds))
        self.min_checks = max(0, int(min_checks))
        self._clock: Callable[[], float] = clock or time.monotonic
        self._start_time: float | None = None
        self._check_count: int = 0

    @property
    def check_count(self) -> int:
        return self._check_count

    def started(self) -> bool:
        return self._start_time is not None

    def start(self) -> Timer:
        if self._start_time is None:
            self._start_time = self._clock()
            self._check_count = 0
        return self

    def reset(self) -> Timer:
        self._start_time = self._clock()
        self._check_count = 0
        return self

    def clear(self) -> Timer:
        self._start_time = None
        self._check_count = 0
        return self

    def elapsed(self) -> float:
        if self._start_time is None:
            return 0.0
        return max(0.0, self._clock() - self._start_time)

    def remaining(self) -> float:
        if self._start_time is None:
            return self.limit_seconds
        return max(0.0, self.limit_seconds - self.elapsed())

    def current(self) -> float:
        return self.elapsed()

    def reached(self) -> bool:
        """Record one check and return True iff elapsed >= limit_seconds AND checks >= min_checks."""
        if self._start_time is None:
            self.start()
        self._check_count += 1
        return self.elapsed() >= self.limit_seconds and self._check_count >= self.min_checks

    def reached_and_reset(self) -> bool:
        if self.reached():
            self.reset()
            return True
        return False


class ScheduledStartController:
    """Purely in-memory session-only scheduled start controller.

    Only operates while TankPilot is actively running in memory; NEVER creates
    Windows Task Scheduler tasks, registry autostart entries, or background services.
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        target_time_hhmm: str = "08:00",
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._now_fn: Callable[[], datetime] = now_fn or datetime.now
        self._enabled: bool = False
        self._target_time_hhmm: str = "08:00"
        self._target_datetime: datetime | None = None
        self.configure(enabled=enabled, target_time_hhmm=target_time_hhmm)

    @staticmethod
    def validate_hhmm(value: str) -> str:
        cleaned = str(value).strip()
        if not _HHMM_RE.match(cleaned):
            raise ValueError(f"target_time_hhmm must be HH:MM (00:00-23:59), got {value!r}")
        return cleaned

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    @property
    def target_time_hhmm(self) -> str:
        with self._lock:
            return self._target_time_hhmm

    @property
    def target_datetime(self) -> datetime | None:
        with self._lock:
            return self._target_datetime

    def configure(self, *, enabled: bool, target_time_hhmm: str) -> None:
        validated = self.validate_hhmm(target_time_hhmm)
        with self._lock:
            self._enabled = bool(enabled)
            self._target_time_hhmm = validated
            self._target_datetime = None

    def arm(self, now: datetime | None = None) -> datetime | None:
        """Compute and lock the next in-memory target timestamp for this session."""
        with self._lock:
            if not self._enabled:
                self._target_datetime = None
                return None
            cur = now or self._now_fn()
            hour_s, min_s = self._target_time_hhmm.split(":")
            candidate = cur.replace(hour=int(hour_s), minute=int(min_s), second=0, microsecond=0)
            # If user targets the current HH:MM minute, fire immediately; if earlier today, schedule tomorrow.
            if candidate < cur.replace(second=0, microsecond=0):
                candidate += timedelta(days=1)
            self._target_datetime = candidate
            return candidate

    def cancel(self) -> None:
        with self._lock:
            self._target_datetime = None

    def is_due(self, now: datetime | None = None) -> bool:
        with self._lock:
            if not self._enabled:
                return True
            if self._target_datetime is None:
                return False
            cur = now or self._now_fn()
            return cur >= self._target_datetime

    def seconds_until_trigger(self, now: datetime | None = None) -> float:
        with self._lock:
            if not self._enabled:
                return 0.0
            if self._target_datetime is None:
                return 0.0
            cur = now or self._now_fn()
            return max(0.0, (self._target_datetime - cur).total_seconds())

    def wait_until_due(
        self,
        abort_event: threading.Event,
        *,
        poll_interval_s: float = 0.2,
        on_wait_tick: Callable[[float], None] | None = None,
    ) -> bool:
        """Wait in memory until scheduled time arrives or `abort_event` is set.

        Returns True when ready to run, False if cancelled/aborted.
        """
        if not self.enabled:
            return True
        if self.target_datetime is None:
            self.arm()

        step = max(0.02, float(poll_interval_s))
        while not abort_event.is_set():
            if self.is_due():
                return True
            rem = self.seconds_until_trigger()
            if on_wait_tick is not None:
                on_wait_tick(rem)
            abort_event.wait(timeout=min(step, max(0.02, rem)))
        return False


__all__ = ["ScheduledStartController", "Timer"]
