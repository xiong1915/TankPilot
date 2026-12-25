"""Base abstractions, data structures, and exceptions for screen capture."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np


class CaptureError(RuntimeError):
    """Base error raised by capture backends."""


class CaptureIneligibleError(CaptureError):
    """Target window is ineligible for this capture backend (e.g., hidden/minimized/unsupported)."""


class CaptureAccessDeniedError(CaptureError):
    """UIPI or OS access denied while accessing the target window."""


@dataclass(slots=True)
class FramePacket:
    """Single captured client-area frame in BGR uint8 format."""

    image: np.ndarray
    timestamp: float
    width: int
    height: int
    dpi: int
    scaling: float
    backend: str
    generation: int = 0
    is_pure_color: bool = False


@dataclass(slots=True)
class CaptureStats:
    """Mutable capture telemetry exposed to engine and UI."""

    fps: float = 0.0
    avg_latency_ms: float = 0.0
    last_latency_ms: float = 0.0
    frames_captured: int = 0
    failure_count: int = 0
    pure_color_count: int = 0
    dropped_duplicates: int = 0
    active_backend: str = "none"
    recovery_count: int = 0
    rebind_count: int = 0
    last_error: str = ""


class CaptureBackend(ABC):
    """Abstract base class for window capture backends (WGC, BitBlt)."""

    name: str = "base"

    @abstractmethod
    def attach(self, hwnd: int) -> None:
        """Bind the backend to a target window handle."""

    @abstractmethod
    def capture_frame(self) -> FramePacket | None:
        """Capture a single BGR client-area frame or return None if unavailable."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this backend is usable on the current OS/session."""

    @abstractmethod
    def close(self) -> None:
        """Release all native GPU/GDI resources safely."""

    def __enter__(self) -> CaptureBackend:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


__all__ = [
    "CaptureAccessDeniedError",
    "CaptureBackend",
    "CaptureError",
    "CaptureIneligibleError",
    "CaptureStats",
    "FramePacket",
]
