"""Per-Monitor V2 DPI -> VirtualDesktop SendInput controller with UIPI, SafetyGuard, LicenseGate, and emergency abort."""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes
from typing import Any, Callable, Protocol, Sequence, runtime_checkable

import numpy as np

from tankpilot.capture.window_finder import (
    UIPI_ELEVATION_MESSAGE,
    check_uipi_access,
    inspect_window,
)
from tankpilot.core.license_gate import get_license_gate
from tankpilot.vision.safety_guard import SafetyCheckResult, SafetyGuard
from tankpilot.vision.scaler import ResolutionScaler

logger = logging.getLogger(__name__)

# Win32 constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_KEYUP = 0x0002

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

ERROR_ACCESS_DENIED = 5

# Strict whitelist of allowed named keys (adopted from ok-script VALID_NAMED_KEYS; no credential strings)
VALID_NAMED_KEYS: dict[str, int] = {
    "enter": 0x0D,
    "return": 0x0D,
    "space": 0x20,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "backspace": 0x08,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "w": 0x57,
    "a": 0x41,
    "s": 0x53,
    "d": 0x44,
    "q": 0x51,
    "e": 0x45,
    "r": 0x52,
    "f": 0x46,
    "c": 0x43,
    "x": 0x58,
    "z": 0x5A,
    "0": 0x30,
    "1": 0x31,
    "2": 0x32,
    "3": 0x33,
    "4": 0x34,
    "5": 0x35,
    "6": 0x36,
    "7": 0x37,
    "8": 0x38,
    "9": 0x39,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}


class InputControlError(RuntimeError):
    """Base error for input execution."""


class UipiBlockedError(InputControlError):
    """Raised when UIPI blocks input to an elevated target window."""

    def __init__(self, message: str = UIPI_ELEVATION_MESSAGE) -> None:
        super().__init__(message)


class SafetyBlockedError(InputControlError):
    """Raised when SafetyGuard blocks a dangerous click/input target."""

    def __init__(self, check_result: SafetyCheckResult) -> None:
        super().__init__(f"SafetyGuard blocked action: {check_result.reason}")
        self.check_result = check_result


class EmergencyAbortedError(InputControlError):
    """Raised when emergency stop interrupts an active or pending input action."""


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.GetSystemMetrics.restype = ctypes.c_int
_user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(_POINT)]
_user32.ClientToScreen.restype = wintypes.BOOL
_user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
_user32.SendInput.restype = wintypes.UINT


def get_virtual_desktop_bounds() -> tuple[int, int, int, int]:
    """Return (vx, vy, vw, vh) for the entire Windows virtual desktop."""
    vx = int(_user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    vy = int(_user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    vw = max(1, int(_user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)))
    vh = max(1, int(_user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)))
    return (vx, vy, vw, vh)


def client_to_screen_point(hwnd: int, client_x: int, client_y: int) -> tuple[int, int]:
    """Convert physical client pixel coordinates to virtual-screen physical pixels via Win32 ClientToScreen."""
    if hwnd <= 0:
        return (int(client_x), int(client_y))
    pt = _POINT(int(client_x), int(client_y))
    if not _user32.ClientToScreen(wintypes.HWND(int(hwnd)), ctypes.byref(pt)):
        raise InputControlError(f"ClientToScreen failed for hwnd={hwnd}")
    return (int(pt.x), int(pt.y))


def normalize_virtual_desktop_coords(
    screen_x: int,
    screen_y: int,
    virtual_bounds: tuple[int, int, int, int] | None = None,
) -> tuple[int, int]:
    """Normalize physical screen coordinates onto [0, 65535] across the multi-monitor virtual desktop."""
    vx, vy, vw, vh = virtual_bounds or get_virtual_desktop_bounds()
    denom_x = max(1, vw - 1)
    denom_y = max(1, vh - 1)
    nx = int(round(((int(screen_x) - vx) * 65535.0) / denom_x))
    ny = int(round(((int(screen_y) - vy) * 65535.0) / denom_y))
    return (max(0, min(65535, nx)), max(0, min(65535, ny)))


@runtime_checkable
class InputAdapter(Protocol):
    """Pluggable low-level input dispatch backend."""

    def mouse_move_client(self, hwnd: int, client_x: int, client_y: int) -> None:
        ...

    def mouse_down_client(self, hwnd: int, client_x: int, client_y: int, button: str = "left") -> None:
        ...

    def mouse_up_client(self, hwnd: int, client_x: int, client_y: int, button: str = "left") -> None:
        ...

    def key_down(self, hwnd: int, vk: int, key_name: str) -> None:
        ...

    def key_up(self, hwnd: int, vk: int, key_name: str) -> None:
        ...


class Win32SendInputAdapter:
    """Real Win32 ClientToScreen -> VirtualDesktop SendInput adapter with UIPI diagnostics."""

    def __init__(
        self,
        *,
        send_input_fn: Callable[[int, Any, int], int] | None = None,
        get_last_error_fn: Callable[[], int] | None = None,
        client_to_screen_fn: Callable[[int, int, int], tuple[int, int]] | None = None,
        virtual_bounds_fn: Callable[[], tuple[int, int, int, int]] | None = None,
        uipi_check_fn: Callable[[int], tuple[bool, str]] | None = None,
    ) -> None:
        self._send_input_fn = send_input_fn
        self._get_last_error_fn = get_last_error_fn or ctypes.get_last_error
        self._client_to_screen_fn = client_to_screen_fn or client_to_screen_point
        self._virtual_bounds_fn = virtual_bounds_fn or get_virtual_desktop_bounds
        self._uipi_check_fn = uipi_check_fn

    def _assert_window_uipi_accessible(self, hwnd: int) -> None:
        if hwnd <= 0:
            return
        if self._uipi_check_fn is not None:
            ok, msg = self._uipi_check_fn(hwnd)
            if not ok:
                raise UipiBlockedError(msg or UIPI_ELEVATION_MESSAGE)
            return
        info = inspect_window(hwnd)
        if info is not None and not info.uipi_accessible:
            raise UipiBlockedError(info.uipi_error or UIPI_ELEVATION_MESSAGE)

    def _dispatch_inputs(self, inputs: list[_INPUT], hwnd: int = 0) -> None:
        if not inputs:
            return
        arr = (_INPUT * len(inputs))(*inputs)
        if self._send_input_fn is not None:
            sent = int(self._send_input_fn(len(inputs), arr, ctypes.sizeof(_INPUT)))
            err = int(self._get_last_error_fn())
        else:
            ctypes.set_last_error(0)
            sent = int(_user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT)))
            err = int(ctypes.get_last_error())

        if sent == 0:
            if err == ERROR_ACCESS_DENIED or err == 0:
                raise UipiBlockedError(UIPI_ELEVATION_MESSAGE)
            if hwnd > 0:
                info = inspect_window(hwnd)
                if info is not None:
                    ok, msg, _ = check_uipi_access(info.process_id)
                    if not ok:
                        raise UipiBlockedError(msg or UIPI_ELEVATION_MESSAGE)
            raise InputControlError(f"SendInput failed (sent=0, GetLastError={err})")

    def _make_mouse_input(self, hwnd: int, client_x: int, client_y: int, flags: int) -> _INPUT:
        sx, sy = self._client_to_screen_fn(hwnd, client_x, client_y)
        bounds = self._virtual_bounds_fn()
        nx, ny = normalize_virtual_desktop_coords(sx, sy, bounds)
        inp = _INPUT()
        inp.type = INPUT_MOUSE
        inp.union.mi = _MOUSEINPUT(
            dx=nx,
            dy=ny,
            mouseData=0,
            dwFlags=flags | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
            time=0,
            dwExtraInfo=0,
        )
        return inp

    def mouse_move_client(self, hwnd: int, client_x: int, client_y: int) -> None:
        get_license_gate().require_valid()
        self._assert_window_uipi_accessible(hwnd)
        inp = self._make_mouse_input(hwnd, client_x, client_y, MOUSEEVENTF_MOVE)
        self._dispatch_inputs([inp], hwnd=hwnd)

    def mouse_down_client(self, hwnd: int, client_x: int, client_y: int, button: str = "left") -> None:
        get_license_gate().require_valid()
        self._assert_window_uipi_accessible(hwnd)
        btn_flag = MOUSEEVENTF_RIGHTDOWN if button == "right" else MOUSEEVENTF_LEFTDOWN
        inp = self._make_mouse_input(hwnd, client_x, client_y, MOUSEEVENTF_MOVE | btn_flag)
        self._dispatch_inputs([inp], hwnd=hwnd)

    def mouse_up_client(self, hwnd: int, client_x: int, client_y: int, button: str = "left") -> None:
        btn_flag = MOUSEEVENTF_RIGHTUP if button == "right" else MOUSEEVENTF_LEFTUP
        inp = self._make_mouse_input(hwnd, client_x, client_y, MOUSEEVENTF_MOVE | btn_flag)
        self._dispatch_inputs([inp], hwnd=hwnd)

    def key_down(self, hwnd: int, vk: int, key_name: str) -> None:
        get_license_gate().require_valid()
        self._assert_window_uipi_accessible(hwnd)
        inp = _INPUT()
        inp.type = INPUT_KEYBOARD
        inp.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
        self._dispatch_inputs([inp], hwnd=hwnd)

    def key_up(self, hwnd: int, vk: int, key_name: str) -> None:
        inp = _INPUT()
        inp.type = INPUT_KEYBOARD
        inp.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
        self._dispatch_inputs([inp], hwnd=hwnd)


class MockWindowInputAdapter:
    """Thread-safe offscreen/Qt adapter dispatching clicks & keys directly to MockGameWindow."""

    def __init__(self, window: Any) -> None:
        self._window = window
        self.recorded_events: list[tuple[str, Any]] = []

    def _window_size(self) -> tuple[int, int]:
        w = max(1, int(self._window.width()))
        h = max(1, int(self._window.height()))
        return w, h

    def mouse_move_client(self, hwnd: int, client_x: int, client_y: int) -> None:
        get_license_gate().require_valid()
        self.recorded_events.append(("move", (client_x, client_y)))

    def mouse_down_client(self, hwnd: int, client_x: int, client_y: int, button: str = "left") -> None:
        get_license_gate().require_valid()
        self.recorded_events.append(("mouse_down", (client_x, client_y, button)))
        if button != "left":
            return
        w, h = self._window_size()
        nx = max(0.0, min(1.0, float(client_x) / float(w)))
        ny = max(0.0, min(1.0, float(client_y) / float(h)))
        try:
            from PySide6.QtCore import QCoreApplication, QPointF, Qt
            from PySide6.QtGui import QMouseEvent

            pos = QPointF(float(client_x), float(client_y))
            evt = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                pos,
                pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            app = QCoreApplication.instance()
            if app is not None:
                QCoreApplication.postEvent(self._window, evt)
                return
        except Exception:
            pass
        self._window.handle_normalized_click(nx, ny)

    def mouse_up_client(self, hwnd: int, client_x: int, client_y: int, button: str = "left") -> None:
        self.recorded_events.append(("mouse_up", (client_x, client_y, button)))

    def key_down(self, hwnd: int, vk: int, key_name: str) -> None:
        get_license_gate().require_valid()
        self.recorded_events.append(("key_down", key_name))
        try:
            from PySide6.QtCore import QCoreApplication, Qt
            from PySide6.QtGui import QKeyEvent

            qt_key_map = {
                "enter": Qt.Key.Key_Return,
                "return": Qt.Key.Key_Return,
                "space": Qt.Key.Key_Space,
                "esc": Qt.Key.Key_Escape,
                "escape": Qt.Key.Key_Escape,
                "f5": Qt.Key.Key_F5,
                "f6": Qt.Key.Key_F6,
                "f7": Qt.Key.Key_F7,
                "f8": Qt.Key.Key_F8,
                "f9": Qt.Key.Key_F9,
                "f10": Qt.Key.Key_F10,
                "f11": Qt.Key.Key_F11,
            }
            qt_key = qt_key_map.get(key_name.lower())
            if qt_key is not None:
                evt = QKeyEvent(QKeyEvent.Type.KeyPress, int(qt_key), Qt.KeyboardModifier.NoModifier)
                app = QCoreApplication.instance()
                if app is not None:
                    QCoreApplication.postEvent(self._window, evt)
        except Exception:
            pass

    def key_up(self, hwnd: int, vk: int, key_name: str) -> None:
        self.recorded_events.append(("key_up", key_name))


class InputController:
    """Safety-guarded, license-gated, abortable input executor."""

    def __init__(
        self,
        *,
        hwnd: int = 0,
        safety_guard: SafetyGuard | None = None,
        scaler: ResolutionScaler | None = None,
        adapter: InputAdapter | None = None,
        click_hold_seconds: float = 0.03,
        key_hold_seconds: float = 0.03,
    ) -> None:
        self._lock = threading.RLock()
        self._hwnd = int(hwnd)
        self._safety_guard = safety_guard or SafetyGuard()
        self._scaler = scaler or ResolutionScaler(allow_mock_scaled=True)
        self._adapter: InputAdapter = adapter or Win32SendInputAdapter()
        self._click_hold_seconds = max(0.0, float(click_hold_seconds))
        self._key_hold_seconds = max(0.0, float(key_hold_seconds))

        self._abort_event = threading.Event()
        self._held_vks: dict[int, str] = {}
        self._held_mouse_buttons: dict[str, tuple[int, int]] = {}

    @property
    def hwnd(self) -> int:
        with self._lock:
            return self._hwnd

    def set_hwnd(self, hwnd: int) -> None:
        with self._lock:
            self._hwnd = int(hwnd)

    def set_safety_guard(self, guard: SafetyGuard) -> None:
        with self._lock:
            self._safety_guard = guard

    def set_adapter(self, adapter: InputAdapter) -> None:
        with self._lock:
            self._adapter = adapter

    @property
    def is_aborted(self) -> bool:
        return self._abort_event.is_set()

    def reset_abort(self) -> None:
        self._abort_event.clear()

    def interruptible_sleep(self, seconds: float) -> None:
        """Sleep up to `seconds`, waking immediately if emergency_abort() is triggered."""
        if seconds <= 0.0:
            if self._abort_event.is_set():
                raise EmergencyAbortedError("Action aborted by emergency stop")
            return
        if self._abort_event.wait(timeout=float(seconds)):
            raise EmergencyAbortedError("Action aborted by emergency stop")

    def _preflight_checks(self) -> None:
        if self._abort_event.is_set():
            raise EmergencyAbortedError("Action aborted by emergency stop")
        get_license_gate().require_valid()

    def _check_click_safety(
        self,
        *,
        frame_bgr: np.ndarray | None,
        roi: Sequence[float] | None,
        target_name: str | None,
    ) -> SafetyCheckResult:
        res = self._safety_guard.check_click_target(
            frame_bgr,
            roi=roi,
            target_name=target_name,
        )
        if not res.allowed:
            logger.warning("InputController blocked unsafe click: %s", res.reason)
            raise SafetyBlockedError(res)
        return res

    def click_physical(
        self,
        client_x: int,
        client_y: int,
        *,
        frame_bgr: np.ndarray | None = None,
        frame_size: tuple[int, int] | None = None,
        roi: Sequence[float] | None = None,
        target_name: str | None = None,
        button: str = "left",
        hold_seconds: float | None = None,
    ) -> tuple[int, int]:
        """Click physical client pixel coordinates after LicenseGate and SafetyGuard checks."""
        self._preflight_checks()

        eff_roi = roi
        if eff_roi is None and frame_bgr is not None and frame_bgr.size > 0:
            fh, fw = frame_bgr.shape[:2]
            nx = float(client_x) / float(max(1, fw))
            ny = float(client_y) / float(max(1, fh))
            eff_roi = (
                max(0.0, nx - 0.03),
                max(0.0, ny - 0.025),
                min(1.0, nx + 0.03),
                min(1.0, ny + 0.025),
            )
        elif eff_roi is None and frame_size is not None and frame_size[0] > 0 and frame_size[1] > 0:
            nx = float(client_x) / float(frame_size[0])
            ny = float(client_y) / float(frame_size[1])
            eff_roi = (
                max(0.0, nx - 0.03),
                max(0.0, ny - 0.025),
                min(1.0, nx + 0.03),
                min(1.0, ny + 0.025),
            )

        self._check_click_safety(frame_bgr=frame_bgr, roi=eff_roi, target_name=target_name)

        px, py = int(client_x), int(client_y)
        hold = self._click_hold_seconds if hold_seconds is None else max(0.0, float(hold_seconds))

        with self._lock:
            self._preflight_checks()
            hwnd = self._hwnd
            self._adapter.mouse_down_client(hwnd, px, py, button=button)
            self._held_mouse_buttons[button] = (px, py)
        try:
            self.interruptible_sleep(hold)
        finally:
            with self._lock:
                if button in self._held_mouse_buttons:
                    try:
                        self._adapter.mouse_up_client(hwnd, px, py, button=button)
                    finally:
                        self._held_mouse_buttons.pop(button, None)

        return (px, py)

    def click_roi(
        self,
        roi: Sequence[float],
        *,
        frame_size: tuple[int, int],
        frame_bgr: np.ndarray | None = None,
        target_name: str | None = None,
        button: str = "left",
        hold_seconds: float | None = None,
    ) -> tuple[int, int]:
        """Click the center of a normalized [0, 1] ROI after LicenseGate and SafetyGuard checks."""
        self._preflight_checks()
        self._check_click_safety(frame_bgr=frame_bgr, roi=roi, target_name=target_name)
        fw, fh = int(frame_size[0]), int(frame_size[1])
        px, py = self._scaler.roi_center_pixels(roi, fw, fh)
        return self.click_physical(
            px,
            py,
            frame_bgr=frame_bgr,
            frame_size=(fw, fh),
            roi=roi,
            target_name=target_name,
            button=button,
            hold_seconds=hold_seconds,
        )

    def press_key(
        self,
        key_name: str,
        *,
        hold_seconds: float | None = None,
        field_name: str | None = None,
    ) -> str:
        """Press a whitelisted named key after LicenseGate and SafetyGuard checks."""
        self._preflight_checks()
        cleaned = str(key_name).strip().lower()
        if cleaned not in VALID_NAMED_KEYS:
            raise ValueError(f"Key {key_name!r} is not in VALID_NAMED_KEYS whitelist")

        safety = self._safety_guard.check_text_input(cleaned, field_name=field_name)
        if not safety.allowed:
            raise SafetyBlockedError(safety)

        vk = VALID_NAMED_KEYS[cleaned]
        hold = self._key_hold_seconds if hold_seconds is None else max(0.0, float(hold_seconds))

        with self._lock:
            self._preflight_checks()
            hwnd = self._hwnd
            self._adapter.key_down(hwnd, vk, cleaned)
            self._held_vks[vk] = cleaned
        try:
            self.interruptible_sleep(hold)
        finally:
            with self._lock:
                if vk in self._held_vks:
                    try:
                        self._adapter.key_up(hwnd, vk, cleaned)
                    finally:
                        self._held_vks.pop(vk, None)

        return cleaned

    def release_held_inputs(self) -> dict[str, int]:
        """Safely release any currently held keys/mouse buttons without setting abort state."""
        released_keys = 0
        released_buttons = 0
        with self._lock:
            hwnd = self._hwnd
            for vk, kname in list(self._held_vks.items()):
                try:
                    self._adapter.key_up(hwnd, vk, kname)
                    released_keys += 1
                except Exception as exc:
                    logger.debug("Ignoring error releasing key %s: %s", kname, exc)
                finally:
                    self._held_vks.pop(vk, None)

            for button, (px, py) in list(self._held_mouse_buttons.items()):
                try:
                    self._adapter.mouse_up_client(hwnd, px, py, button=button)
                    released_buttons += 1
                except Exception as exc:
                    logger.debug("Ignoring error releasing mouse %s: %s", button, exc)
                finally:
                    self._held_mouse_buttons.pop(button, None)

        return {"released_keys": released_keys, "released_buttons": released_buttons}

    def emergency_abort(self) -> dict[str, int]:
        """Immediately cancel pending waits/actions and release any held keys or mouse buttons."""
        self._abort_event.set()
        return self.release_held_inputs()


__all__ = [
    "EmergencyAbortedError",
    "InputAdapter",
    "InputControlError",
    "InputController",
    "MockWindowInputAdapter",
    "SafetyBlockedError",
    "UipiBlockedError",
    "VALID_NAMED_KEYS",
    "Win32SendInputAdapter",
    "client_to_screen_point",
    "get_virtual_desktop_bounds",
    "normalize_virtual_desktop_coords",
]
