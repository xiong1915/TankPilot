"""Unit tests for tankpilot.capture and tankpilot.capture_tool (M2A)."""

from __future__ import annotations

import ctypes
import dataclasses
import json
import logging
import subprocess
import sys
import time
import zipfile
from ctypes import wintypes
from pathlib import Path

import cv2
import numpy as np
import pytest

from tankpilot.capture import (
    BitBltCaptureBackend,
    CaptureAccessDeniedError,
    CaptureBackend,
    CaptureError,
    CaptureIneligibleError,
    CaptureManager,
    DynamicFPSController,
    FramePacket,
    ProcessMonitor,
    UIPI_ELEVATION_MESSAGE,
    WgcCaptureBackend,
    WindowInfo,
    check_uipi_access,
    compute_dhash,
    find_game_window,
    hamming_distance,
    inspect_window,
    is_pure_color,
    is_window_supported_mode,
    list_windows,
    rebind_window_target,
)
from tankpilot.capture_tool import CAPTURE_CATEGORIES, CaptureService, CaptureWindow
from tankpilot.core.logging_setup import setup_logging


# ---------------------------------------------------------------------------
# Lightweight real Win32 test window (works even when Qt uses QT_QPA_PLATFORM=offscreen)
# ---------------------------------------------------------------------------

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class _PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_ubyte * 32),
    ]


_user32.DefWindowProcW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
_user32.DefWindowProcW.restype = ctypes.c_ssize_t
_user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
_user32.RegisterClassExW.restype = wintypes.ATOM
_user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
_user32.UnregisterClassW.restype = wintypes.BOOL
_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    wintypes.LPVOID,
]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.DestroyWindow.restype = wintypes.BOOL
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL
_user32.UpdateWindow.argtypes = [wintypes.HWND]
_user32.UpdateWindow.restype = wintypes.BOOL
_user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(_PAINTSTRUCT)]
_user32.BeginPaint.restype = wintypes.HDC
_user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(_PAINTSTRUCT)]
_user32.EndPaint.restype = wintypes.BOOL
_user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
_user32.FillRect.restype = ctypes.c_int
_user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
    wintypes.UINT,
]
_user32.PeekMessageW.restype = wintypes.BOOL
_user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
_gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
_gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class _NativeWin32Window:
    """Context manager creating a real painted Win32 window on the desktop."""

    def __init__(self, title: str = "TankPilot Mock Game [TEST]", width: int = 320, height: int = 180) -> None:
        self.title = title
        self.width = width
        self.height = height
        self.hwnd: int = 0
        self._class_name = f"TankPilotTestWnd_{time.time_ns()}"
        self._hinst = _kernel32.GetModuleHandleW(None)
        self._wndproc_ref = _WNDPROC(self._wndproc)

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == 0x000F:  # WM_PAINT
            ps = _PAINTSTRUCT()
            hdc = _user32.BeginPaint(hwnd, ctypes.byref(ps))
            if hdc:
                b1 = _gdi32.CreateSolidBrush(0x003366CC)
                b2 = _gdi32.CreateSolidBrush(0x00CC9922)
                r1 = wintypes.RECT(0, 0, self.width // 2, self.height)
                r2 = wintypes.RECT(self.width // 2, 0, self.width, self.height)
                _user32.FillRect(hdc, ctypes.byref(r1), b1)
                _user32.FillRect(hdc, ctypes.byref(r2), b2)
                _gdi32.DeleteObject(b1)
                _gdi32.DeleteObject(b2)
                _user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    def pump_messages(self) -> None:
        msg = wintypes.MSG()
        while _user32.PeekMessageW(ctypes.byref(msg), self.hwnd, 0, 0, 1):
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))

    def __enter__(self) -> _NativeWin32Window:
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.style = 0x0003  # CS_HREDRAW | CS_VREDRAW
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = self._hinst
        wc.lpszClassName = self._class_name
        atom = _user32.RegisterClassExW(ctypes.byref(wc))
        assert atom != 0

        # WS_OVERLAPPEDWINDOW = 0x00CF0000
        style = 0x00CF0000
        rect = wintypes.RECT(0, 0, self.width, self.height)
        _user32.AdjustWindowRectEx(ctypes.byref(rect), style, False, 0)
        win_w = rect.right - rect.left
        win_h = rect.bottom - rect.top
        self.hwnd = int(
            _user32.CreateWindowExW(
                0,
                self._class_name,
                self.title,
                style,
                40,
                40,
                win_w,
                win_h,
                None,
                None,
                self._hinst,
                None,
            )
        )
        assert self.hwnd > 0
        _user32.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
        _user32.UpdateWindow(self.hwnd)
        self.pump_messages()
        time.sleep(0.05)
        self.pump_messages()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self.hwnd:
            _user32.DestroyWindow(self.hwnd)
            self.hwnd = 0
        _user32.UnregisterClassW(self._class_name, self._hinst)


def _pattern_image(width: int = 320, height: int = 180, offset: int = 0) -> np.ndarray:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    cv2.rectangle(img, (10 + offset, 10), (140 + offset, 90), (40, 200, 100), -1)
    cv2.circle(img, (220, 90 + offset), 36, (220, 120, 50), -1)
    cv2.putText(img, f"FRAME-{offset}", (24, 150), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (240, 240, 240), 2)
    return img


# ---------------------------------------------------------------------------
# 1. Window Finder & UIPI Tests
# ---------------------------------------------------------------------------


def test_window_finder_inspect_and_discover() -> None:
    with _NativeWin32Window(title="TankPilot Mock Game [UNIT]", width=320, height=180) as wnd:
        info = inspect_window(wnd.hwnd)
        assert info is not None
        assert info.exists is True
        assert info.visible is True
        assert info.minimized is False
        assert info.title == "TankPilot Mock Game [UNIT]"
        assert info.client_width == 320
        assert info.client_height == 180
        assert info.dpi >= 96
        assert info.scaling >= 1.0
        assert info.uipi_accessible is True

        supported, reason = is_window_supported_mode(info)
        assert supported is True, reason

        discovered = find_game_window(["TankPilot Mock Game [UNIT]"])
        assert discovered is not None
        assert discovered.hwnd == wnd.hwnd

        all_wins = list_windows(visible_only=True, min_width=100, min_height=100)
        assert any(w.hwnd == wnd.hwnd for w in all_wins)


def test_window_finder_uipi_and_unsupported_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    ok, msg, rid = check_uipi_access(os.getpid())
    assert ok is True
    assert msg == ""
    assert rid > 0

    # Simulate ERROR_ACCESS_DENIED (5) on OpenProcess
    monkeypatch.setattr("tankpilot.capture.window_finder._kernel32.OpenProcess", lambda *_args: 0)
    monkeypatch.setattr("ctypes.get_last_error", lambda: 5)
    ok_denied, msg_denied, _ = check_uipi_access(99999)
    assert ok_denied is False
    assert msg_denied == UIPI_ELEVATION_MESSAGE

    bad_ratio = WindowInfo(
        hwnd=1,
        title="OddWindow",
        class_name="Test",
        process_id=1,
        process_name="test.exe",
        exe_path="",
        exists=True,
        visible=True,
        minimized=False,
        is_foreground=False,
        client_width=800,
        client_height=800,
        client_left=0,
        client_top=0,
        window_rect=(0, 0, 800, 800),
        extended_bounds=(0, 0, 800, 800),
        is_borderless=False,
        dpi=96,
        scaling=1.0,
        uipi_accessible=True,
        uipi_error="",
    )
    supported, reason = is_window_supported_mode(bad_ratio)
    assert supported is False
    assert "16:9" in reason


# ---------------------------------------------------------------------------
# 2. BitBlt & WGC Real Capture + Pure-Color Detection
# ---------------------------------------------------------------------------


def test_pure_color_detection() -> None:
    black = np.zeros((100, 160, 3), dtype=np.uint8)
    white = np.full((100, 160, 3), 255, dtype=np.uint8)
    patterned = _pattern_image(160, 100)
    assert is_pure_color(black) is True
    assert is_pure_color(white) is True
    assert is_pure_color(patterned) is False


def test_bitblt_real_window_capture() -> None:
    with _NativeWin32Window(title="TankPilot BitBlt Probe", width=320, height=180) as wnd:
        with BitBltCaptureBackend() as backend:
            assert backend.is_available() is True
            backend.attach(wnd.hwnd)
            pkt = backend.capture_frame()
            assert pkt is not None
            assert pkt.backend == "bitblt"
            assert pkt.width == 320
            assert pkt.height == 180
            assert pkt.image.shape == (180, 320, 3)
            assert pkt.image.dtype == np.uint8
            assert pkt.is_pure_color is False
            # Left half painted (R=0xCC, G=0x66, B=0x33), right half (R=0x22, G=0x99, B=0xCC)
            assert not np.array_equal(pkt.image[:, 40, :], pkt.image[:, 260, :])


def test_wgc_real_window_probe_or_clean_fallback() -> None:
    with _NativeWin32Window(title="TankPilot WGC Probe", width=320, height=180) as wnd:
        wgc = WgcCaptureBackend(frame_timeout_s=0.4, retry_cooldown_s=1.0)
        try:
            if wgc.is_available():
                try:
                    wgc.attach(wnd.hwnd)
                    wnd.pump_messages()
                    pkt = wgc.capture_frame()
                    assert pkt is not None
                    assert pkt.backend == "wgc"
                    assert pkt.image.shape == (180, 320, 3)
                    assert pkt.is_pure_color is False
                    assert not np.array_equal(pkt.image[90, 40], pkt.image[90, 260])
                except CaptureError:
                    # Headless/session without compositor frame arrival must fail cleanly for BitBlt fallback
                    pass
        finally:
            wgc.close()

        # Verify CaptureManager always delivers a real frame via auto fallback (WGC -> BitBlt)
        with CaptureManager(backend_mode="auto") as mgr:
            mgr.attach(wnd.hwnd)
            wnd.pump_messages()
            pkt = mgr.capture_frame()
            assert pkt is not None
            assert pkt.backend in ("wgc", "bitblt")
            assert pkt.image.shape == (180, 320, 3)


# ---------------------------------------------------------------------------
# 3. CaptureManager: Dynamic FPS, dHash Dedup & Fallback
# ---------------------------------------------------------------------------


class _FailingBackend(CaptureBackend):
    name = "wgc"

    def is_available(self) -> bool:
        return True

    def attach(self, hwnd: int) -> None:
        return

    def capture_frame(self) -> FramePacket | None:
        raise CaptureError("simulated WGC failure")

    def close(self) -> None:
        return


class _FakeBitBltBackend(CaptureBackend):
    name = "bitblt"

    def __init__(self, frames: list[np.ndarray]) -> None:
        self._frames = list(frames)
        self._idx = 0

    def is_available(self) -> bool:
        return True

    def attach(self, hwnd: int) -> None:
        return

    def capture_frame(self) -> FramePacket | None:
        img = self._frames[min(self._idx, len(self._frames) - 1)]
        self._idx += 1
        return FramePacket(
            image=img,
            timestamp=time.time(),
            width=img.shape[1],
            height=img.shape[0],
            dpi=96,
            scaling=1.0,
            backend=self.name,
            generation=1,
            is_pure_color=is_pure_color(img),
        )

    def close(self) -> None:
        return


def test_dynamic_fps_and_dhash_dedup() -> None:
    fps = DynamicFPSController(fps_idle=2.0, fps_active=15.0, fps_low_resource=5.0, low_resource_mode=False)
    assert fps.target_fps == 2.0
    fps.scene_state = "IN_BATTLE"
    assert fps.target_fps == 15.0
    fps.low_resource_mode = True
    assert fps.target_fps == 5.0

    img1 = _pattern_image(320, 180, offset=0)
    img1_copy = img1.copy()
    img2 = _pattern_image(320, 180, offset=65)
    assert hamming_distance(compute_dhash(img1), compute_dhash(img1_copy)) == 0
    assert hamming_distance(compute_dhash(img1), compute_dhash(img2)) > 4

    with _NativeWin32Window(title="TankPilot Mgr Test", width=320, height=180) as wnd:
        fake_bitblt = _FakeBitBltBackend([img1, img1_copy, img2])
        mgr = CaptureManager(
            backend_mode="auto",
            dedup_enabled=True,
            dedup_threshold=3,
            wgc_backend=_FailingBackend(),
            bitblt_backend=fake_bitblt,
        )
        try:
            mgr.attach(wnd.hwnd)
            # First capture: WGC fails -> falls back to BitBlt and returns img1
            p1 = mgr.capture_frame()
            assert p1 is not None and p1.backend == "bitblt"
            assert mgr.stats.recovery_count >= 1

            # Second capture: duplicate img1_copy -> dropped
            p2 = mgr.capture_frame()
            assert p2 is None
            assert mgr.stats.dropped_duplicates == 1

            # Third capture: distinct img2 -> accepted
            p3 = mgr.capture_frame()
            assert p3 is not None
            assert mgr.stats.frames_captured == 2
        finally:
            mgr.close()


# ---------------------------------------------------------------------------
# 4. ProcessMonitor Tests
# ---------------------------------------------------------------------------


def test_process_monitor_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    with _NativeWin32Window(title="TankPilot Monitor Test", width=320, height=180) as wnd:
        mon = ProcessMonitor(minimized_grace_seconds=2.0)
        mon.attach(wnd.hwnd)
        st = mon.check(now=100.0)
        assert st.healthy is True
        assert st.reason_code == "ok"

        # Simulate prolonged minimization
        normal_info = inspect_window(wnd.hwnd)
        assert normal_info is not None
        min_info = dataclasses.replace(normal_info, minimized=True)
        monkeypatch.setattr("tankpilot.capture.process_monitor.inspect_window", lambda _h: min_info)
        st_min1 = mon.check(now=100.0)
        assert st_min1.healthy is True and st_min1.reason_code == "minimized"
        st_min2 = mon.check(now=103.0)
        assert st_min2.healthy is False and st_min2.reason_code == "prolonged_minimized"

    # After window exited context, window_lost is reported
    monkeypatch.undo()
    st_lost = mon.check()
    assert st_lost.healthy is False
    assert st_lost.reason_code == "window_lost"

    # Check exited child process detection
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=5)
    mon2 = ProcessMonitor()
    mon2.attach(999999, pid=proc.pid)
    st_exit = mon2.check()
    assert st_exit.healthy is False
    assert st_exit.reason_code == "process_exited"


# ---------------------------------------------------------------------------
# 5. CaptureService: Unicode PNG, Metadata, Dedup, Diagnostics Export
# ---------------------------------------------------------------------------


def test_capture_service_unicode_png_metadata_dedup_and_diagnostics(tmp_path: Path) -> None:
    setup_logging(level="INFO", log_dir=tmp_path / "logs")
    logging.getLogger("tankpilot.test").info(
        "sensitive check activation_code=TP-ABCDE-12345-FGHIJ-67890-KLMNO-12 password=supersecret raw=TP-XYZ12-99999"
    )

    unicode_dir = tmp_path / "中文采集目录" / "测试样本"
    service = CaptureService(output_dir=unicode_dir)

    img_a = _pattern_image(640, 360, offset=0)
    pkt_a = FramePacket(
        image=img_a,
        timestamp=time.time(),
        width=640,
        height=360,
        dpi=120,
        scaling=1.25,
        backend="bitblt",
    )
    res_a = service.save_frame(
        pkt_a,
        category="LOBBY",
        tags=["1080p", "静态按钮"],
        window_title="TankPilot Mock Game [MOCK]",
        source_mode="mock",
        dedup_enabled=True,
    )
    assert res_a.saved is True
    assert res_a.image_path is not None and res_a.image_path.exists()
    assert res_a.metadata_path is not None and res_a.metadata_path.exists()

    # Verify original-resolution lossless PNG via cv2.imdecode
    decoded = cv2.imdecode(np.frombuffer(res_a.image_path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None
    assert decoded.shape == (360, 640, 3)
    assert np.array_equal(decoded, img_a)

    meta = json.loads(res_a.metadata_path.read_text(encoding="utf-8"))
    assert meta["category"] == "LOBBY"
    assert meta["tags"] == ["1080p", "静态按钮"]
    assert meta["resolution"] == [640, 360]
    assert meta["dpi"] == 120
    assert meta["source_mode"] == "mock"

    # Duplicate frame skipped
    res_dup = service.save_frame(pkt_a, category="LOBBY", dedup_enabled=True)
    assert res_dup.saved is False
    assert res_dup.skipped_reason == "duplicate"
    assert service.stats.skipped_duplicates == 1

    # Pure color frame skipped
    pkt_black = FramePacket(
        image=np.zeros((180, 320, 3), dtype=np.uint8),
        timestamp=time.time(),
        width=320,
        height=180,
        dpi=96,
        scaling=1.0,
        backend="bitblt",
        is_pure_color=True,
    )
    res_black = service.save_frame(pkt_black, category="IN_BATTLE")
    assert res_black.saved is False
    assert res_black.skipped_reason == "pure_color"
    assert service.stats.pure_color_count == 1

    # Diagnostic bundle export (strictly local & redacted)
    diag_zip = service.export_diagnostics(tmp_path / "diag.zip")
    assert diag_zip.exists()
    with zipfile.ZipFile(diag_zip, "r") as zf:
        names = set(zf.namelist())
        assert {"capture_stats.json", "environment.json", "recent_logs.txt"} <= names
        logs_text = zf.read("recent_logs.txt").decode("utf-8")
        assert "TP-ABCDE" not in logs_text
        assert "TP-XYZ12" not in logs_text
        assert "supersecret" not in logs_text
        assert "[REDACTED]" in logs_text
        assert "TP-****" in logs_text


# ---------------------------------------------------------------------------
# 6. CaptureWindow PySide6 UI Tests
# ---------------------------------------------------------------------------


def test_capture_window_controls_and_save(qapp: object, tmp_path: Path) -> None:
    img = _pattern_image(320, 180, offset=12)
    fake_mgr = CaptureManager(
        backend_mode="bitblt",
        bitblt_backend=_FakeBitBltBackend([img]),
    )
    service = CaptureService(output_dir=tmp_path / "ui_captures")
    win = CaptureWindow(service=service, manager=fake_mgr, auto_refresh_windows=False)
    try:
        assert [win.category_combo.itemText(i) for i in range(win.category_combo.count())] == list(
            CAPTURE_CATEGORIES
        )

        # Inject a known window into combo selection
        with _NativeWin32Window(title="TankPilot UI Test", width=320, height=180) as native_wnd:
            info = inspect_window(native_wnd.hwnd)
            assert info is not None
            win._windows = [info]
            win.window_combo.blockSignals(True)
            win.window_combo.clear()
            win.window_combo.addItem(info.title, info.hwnd)
            win.window_combo.setCurrentIndex(0)
            win.window_combo.blockSignals(False)
            win._on_window_selected(0)

            win.category_combo.setCurrentText("IN_BATTLE")
            win.tags_edit.setText("mock, 单元测试")
            res = win.capture_once()
            assert res is not None and res.saved is True
            assert win.stat_saved_val.text() == "1"

            win.toggle_theme()
            assert "浅色" not in win.theme_btn.text()  # now light theme -> button says "切换深色"
            win.toggle_theme()
            assert "浅色" in win.theme_btn.text()

            win.start_timed_capture()
            assert win._timed_capture_timer.isActive() is True
            win.stop_timed_capture()
            assert win._timed_capture_timer.isActive() is False

            bundle = win.export_diagnostics_bundle()
            assert bundle is not None and bundle.exists()
    finally:
        win.close()


def test_auto_discovery_rejects_assistant_and_minimized_game(monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    with _NativeWin32Window(title="巅峰坦克", width=320, height=180) as wnd:
        game = inspect_window(wnd.hwnd)
        assert game is not None
        assistant = replace(game, title="TankPilot 巅峰坦克助手 v0.1.0")
        candidates = [assistant, replace(game, minimized=True)]
        monkeypatch.setattr("tankpilot.capture.window_finder.list_windows", lambda **kw: candidates)
        assert find_game_window() is None
        candidates.append(game)
        assert find_game_window() == game


# ---------------------------------------------------------------------------
# 7. Cross-Resolution Resize & HWND Rebinding Tests (2625x1470 <-> 3840x2160)
# ---------------------------------------------------------------------------


def _resize_native_window_client(wnd: _NativeWin32Window, width: int, height: int) -> None:
    wnd.width = width
    wnd.height = height
    style = 0x00CF0000
    rect = wintypes.RECT(0, 0, width, height)
    _user32.AdjustWindowRectEx(ctypes.byref(rect), style, False, 0)
    win_w = rect.right - rect.left
    win_h = rect.bottom - rect.top
    # SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE = 0x0016
    _user32.SetWindowPos(wintypes.HWND(wnd.hwnd), None, 0, 0, win_w, win_h, 0x0016)
    _user32.InvalidateRect(wintypes.HWND(wnd.hwnd), None, True)
    _user32.UpdateWindow(wintypes.HWND(wnd.hwnd))
    wnd.pump_messages()
    time.sleep(0.05)
    wnd.pump_messages()


def test_real_win32_resize_and_dedup_bypass_across_resolutions() -> None:
    """Real Win32 window resize (320x180 -> 640x360 -> 320x180) must never drop post-resize frames."""
    with _NativeWin32Window(title="TankPilot Resize Probe", width=320, height=180) as wnd:
        with CaptureManager(backend_mode="auto", dedup_enabled=True, dedup_threshold=8) as mgr:
            mgr.attach(wnd.hwnd)
            wnd.pump_messages()
            p1 = mgr.capture_frame()
            assert p1 is not None
            assert (p1.width, p1.height) == (320, 180)

            _resize_native_window_client(wnd, 640, 360)
            p2 = mgr.capture_frame()
            assert p2 is not None
            assert (p2.width, p2.height) == (640, 360)
            assert p2.is_pure_color is False

            _resize_native_window_client(wnd, 320, 180)
            p3 = mgr.capture_frame()
            assert p3 is not None
            assert (p3.width, p3.height) == (320, 180)
            assert p3.is_pure_color is False


def test_real_win32_hwnd_rebind_on_window_recreation(qapp: object, tmp_path: Path) -> None:
    """Destroying old HWND and creating a replacement window with same PID+title triggers seamless rebind."""
    title = "TankPilot Rebind Probe"
    mgr = CaptureManager(backend_mode="bitblt", dedup_enabled=True)
    mon = ProcessMonitor()
    service = CaptureService(output_dir=tmp_path / "rebind_captures")
    ui_win = CaptureWindow(service=service, manager=mgr, auto_refresh_windows=False)
    try:
        wnd1 = _NativeWin32Window(title=title, width=320, height=180)
        wnd1.__enter__()
        old_hwnd = wnd1.hwnd
        try:
            mgr.attach(old_hwnd)
            mon.attach(old_hwnd)
            p1 = mgr.capture_frame()
            assert p1 is not None
            assert (p1.width, p1.height) == (320, 180)
            ui_win._on_frame_ready(p1, mgr.stats)
            assert "320x180" in ui_win.stat_res_val.text()
        finally:
            # Close old HWND (simulating fullscreen/borderless recreation)
            wnd1.__exit__(None, None, None)

        with _NativeWin32Window(title=title, width=640, height=360) as wnd2:
            assert wnd2.hwnd != old_hwnd

            rebound = rebind_window_target(
                old_hwnd,
                last_pid=mon.pid,
                last_title=title,
                last_process_name="python.exe",
                exclude_hwnd=old_hwnd,
            )
            assert rebound is not None
            assert rebound.hwnd == wnd2.hwnd

            health = mon.check()
            assert health.healthy is True
            assert health.rebound is True
            assert health.reason_code == "rebound"
            assert health.previous_hwnd == old_hwnd
            assert mon.hwnd == wnd2.hwnd

            p2 = mgr.capture_frame()
            assert p2 is not None
            assert mgr.hwnd == wnd2.hwnd
            assert mgr.stats.rebind_count == 1
            assert (p2.width, p2.height) == (640, 360)

            ui_win._on_frame_ready(p2, mgr.stats)
            assert "640x360" in ui_win.stat_res_val.text()
            assert ui_win._selected_window is not None
            assert ui_win._selected_window.hwnd == wnd2.hwnd
    finally:
        ui_win.close()


def test_cross_resolution_2625_to_4k_to_2625_replay_and_dedup(tmp_path: Path) -> None:
    """Verify 2625x1470 -> 3840x2160 -> 2625x1470 resolution switching never drops boundary frames."""
    from tankpilot.vision.scaler import ResolutionScaler

    scaler = ResolutionScaler(allow_mock_scaled=False)
    # Identical visual pattern scaled across real-game resolutions: dHash is identical (hamming=0),
    # so resolution-aware dedup MUST still keep every frame where resolution changes!
    base = _pattern_image(640, 360, offset=5)
    f_lobby_a = cv2.resize(base, (2625, 1470), interpolation=cv2.INTER_LINEAR)
    f_battle_4k = cv2.resize(base, (3840, 2160), interpolation=cv2.INTER_LINEAR)
    f_lobby_b = cv2.resize(base, (2625, 1470), interpolation=cv2.INTER_LINEAR)
    assert hamming_distance(compute_dhash(f_lobby_a), compute_dhash(f_battle_4k)) <= 2

    service = CaptureService(output_dir=tmp_path / "cross_res_service")
    for idx, (frame, dpi, scale) in enumerate(
        (
            (f_lobby_a, 168, 1.75),
            (f_battle_4k, 168, 1.75),
            (f_lobby_b, 168, 1.75),
        )
    ):
        h, w = frame.shape[:2]
        chk = scaler.check_resolution(w, h, dpi_percent=int(round(scale * 100)), source_mode="real")
        assert chk.supported is True and chk.is_verified is True

        pkt = FramePacket(
            image=frame,
            timestamp=time.time() + idx,
            width=w,
            height=h,
            dpi=dpi,
            scaling=scale,
            backend="wgc",
        )
        res = service.save_frame(
            pkt,
            category="CUSTOM",
            source_mode="real",
            dedup_enabled=True,
            dedup_threshold=8,
        )
        assert res.saved is True, f"Boundary frame {idx} ({w}x{h}) unexpectedly skipped: {res.skipped_reason}"

    assert service.stats.saved_count == 3

    # Also replay local 44+ real-game CUSTOM captures if present on this developer machine
    import os

    local_custom = Path(os.environ.get("LOCALAPPDATA", "")) / "TankPilot" / "data" / "captures" / "CUSTOM"
    if local_custom.is_dir():
        pngs = sorted(local_custom.glob("*.png"))
        if len(pngs) >= 20:
            resolutions: list[tuple[int, int]] = []
            for p in pngs:
                img = cv2.imdecode(np.frombuffer(p.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
                assert img is not None
                h, w = img.shape[:2]
                chk = scaler.check_resolution(w, h, dpi_percent=175, source_mode="real")
                assert chk.supported is True, f"Local real capture {p.name} ({w}x{h}) rejected: {chk.reason}"
                resolutions.append((w, h))
            assert (2625, 1470) in resolutions
            assert (3840, 2160) in resolutions
            # Verify transitions 2625x1470 -> 3840x2160 and 3840x2160 -> 2625x1470 both exist
            transitions = [
                (resolutions[i], resolutions[i + 1])
                for i in range(len(resolutions) - 1)
                if resolutions[i] != resolutions[i + 1]
            ]
            assert ((2625, 1470), (3840, 2160)) in transitions
            assert ((3840, 2160), (2625, 1470)) in transitions
