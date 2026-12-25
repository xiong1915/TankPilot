"""TankPilot screen capture package."""

from tankpilot.capture.base import (
    CaptureAccessDeniedError,
    CaptureBackend,
    CaptureError,
    CaptureIneligibleError,
    CaptureStats,
    FramePacket,
)
from tankpilot.capture.bitblt_backend import BitBltCaptureBackend, is_pure_color
from tankpilot.capture.manager import (
    BackendMode,
    CaptureManager,
    DynamicFPSController,
    compute_dhash,
    hamming_distance,
)
from tankpilot.capture.process_monitor import ProcessHealthStatus, ProcessMonitor
from tankpilot.capture.wgc_backend import WgcCaptureBackend
from tankpilot.capture.window_finder import (
    DEFAULT_TITLE_PATTERNS,
    UIPI_ELEVATION_MESSAGE,
    WindowInfo,
    check_uipi_access,
    find_game_window,
    inspect_window,
    is_assistant_window,
    is_window_supported_mode,
    list_windows,
    rebind_window_target,
)

__all__ = [
    "BackendMode",
    "BitBltCaptureBackend",
    "CaptureAccessDeniedError",
    "CaptureBackend",
    "CaptureError",
    "CaptureIneligibleError",
    "CaptureManager",
    "CaptureStats",
    "DEFAULT_TITLE_PATTERNS",
    "DynamicFPSController",
    "FramePacket",
    "ProcessHealthStatus",
    "ProcessMonitor",
    "UIPI_ELEVATION_MESSAGE",
    "WgcCaptureBackend",
    "WindowInfo",
    "check_uipi_access",
    "compute_dhash",
    "find_game_window",
    "hamming_distance",
    "inspect_window",
    "is_assistant_window",
    "is_pure_color",
    "is_window_supported_mode",
    "list_windows",
    "rebind_window_target",
]
