"""Win32 PrintWindow / BitBlt capture backend with GDI handle safety and pure-color checks."""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

import numpy as np

from tankpilot.capture.base import (
    CaptureAccessDeniedError,
    CaptureBackend,
    CaptureError,
    CaptureIneligibleError,
    FramePacket,
)
from tankpilot.capture.window_finder import UIPI_ELEVATION_MESSAGE, inspect_window

PW_CLIENTONLY = 0x00000001
PW_RENDERFULLCONTENT = 0x00000002
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
DIB_RGB_COLORS = 0
BI_RGB = 0

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _RGBQUAD(ctypes.Structure):
    _fields_ = [
        ("rgbBlue", ctypes.c_ubyte),
        ("rgbGreen", ctypes.c_ubyte),
        ("rgbRed", ctypes.c_ubyte),
        ("rgbReserved", ctypes.c_ubyte),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", _RGBQUAD * 1),
    ]


_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.ReleaseDC.restype = ctypes.c_int
_user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
_user32.PrintWindow.restype = wintypes.BOOL

_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.DeleteDC.restype = wintypes.BOOL
_gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(_BITMAPINFO),
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.DWORD,
]
_gdi32.CreateDIBSection.restype = wintypes.HBITMAP
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteObject.restype = wintypes.BOOL
_gdi32.BitBlt.argtypes = [
    wintypes.HDC,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HDC,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.DWORD,
]
_gdi32.BitBlt.restype = wintypes.BOOL


def is_pure_color(image: np.ndarray, std_threshold: float = 1.0) -> bool:
    """Return True if the image is empty, solid black, or nearly uniform solid color."""
    if image is None or image.size == 0:
        return True
    sample = image[::4, ::4] if image.shape[0] >= 16 and image.shape[1] >= 16 else image
    ptp = int(sample.max()) - int(sample.min())
    if ptp <= 2:
        return True
    return float(sample.std()) <= std_threshold


class BitBltCaptureBackend(CaptureBackend):
    """Win32 PrintWindow / BitBlt client-area capture backend with GDI cleanup lock."""

    name: str = "bitblt"

    def __init__(self, *, allow_bitblt_fallback: bool = True) -> None:
        self._lock = threading.RLock()
        self._hwnd: int = 0
        self._generation: int = 0
        self._allow_bitblt_fallback = allow_bitblt_fallback
        self._hdc_mem: int = 0
        self._hbitmap: int = 0
        self._old_obj: int = 0
        self._bits_ptr: int = 0
        self._alloc_width: int = 0
        self._alloc_height: int = 0
        self._closed: bool = False

    def is_available(self) -> bool:
        return True

    def attach(self, hwnd: int) -> None:
        with self._lock:
            self._closed = False
            if self._hwnd != int(hwnd):
                self._release_gdi()
                self._hwnd = int(hwnd)
                self._generation += 1

    def _release_gdi(self) -> None:
        if self._hdc_mem and self._old_obj:
            try:
                _gdi32.SelectObject(wintypes.HDC(self._hdc_mem), wintypes.HGDIOBJ(self._old_obj))
            except Exception:
                pass
            self._old_obj = 0
        if self._hbitmap:
            try:
                _gdi32.DeleteObject(wintypes.HGDIOBJ(self._hbitmap))
            except Exception:
                pass
            self._hbitmap = 0
        if self._hdc_mem:
            try:
                _gdi32.DeleteDC(wintypes.HDC(self._hdc_mem))
            except Exception:
                pass
            self._hdc_mem = 0
        self._bits_ptr = 0
        self._alloc_width = 0
        self._alloc_height = 0

    def _ensure_dib(self, width: int, height: int) -> None:
        if (
            self._hdc_mem
            and self._hbitmap
            and self._bits_ptr
            and self._alloc_width == width
            and self._alloc_height == height
        ):
            return
        self._release_gdi()
        screen_dc = _user32.GetDC(None)
        try:
            hdc_mem = _gdi32.CreateCompatibleDC(screen_dc)
            if not hdc_mem:
                raise CaptureError("CreateCompatibleDC failed")
            bmi = _BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = width
            bmi.bmiHeader.biHeight = -height  # top-down DIB
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB
            bits = ctypes.c_void_p()
            hbitmap = _gdi32.CreateDIBSection(
                screen_dc,
                ctypes.byref(bmi),
                DIB_RGB_COLORS,
                ctypes.byref(bits),
                None,
                0,
            )
            if not hbitmap or not bits.value:
                _gdi32.DeleteDC(hdc_mem)
                raise CaptureError("CreateDIBSection failed")
            old_obj = _gdi32.SelectObject(hdc_mem, hbitmap)
            self._hdc_mem = int(hdc_mem)
            self._hbitmap = int(hbitmap)
            self._old_obj = int(old_obj or 0)
            self._bits_ptr = int(bits.value)
            self._alloc_width = width
            self._alloc_height = height
        finally:
            if screen_dc:
                _user32.ReleaseDC(None, screen_dc)

    def capture_frame(self) -> FramePacket | None:
        with self._lock:
            if self._closed or self._hwnd <= 0:
                return None

            info = inspect_window(self._hwnd)
            if info is None or not info.exists:
                raise CaptureIneligibleError("Target window no longer exists")
            if not info.uipi_accessible:
                raise CaptureAccessDeniedError(info.uipi_error or UIPI_ELEVATION_MESSAGE)
            if not info.visible or info.minimized:
                raise CaptureIneligibleError("Target window is hidden or minimized")
            if info.client_width <= 0 or info.client_height <= 0:
                raise CaptureIneligibleError("Target window client area is empty")

            width = info.client_width
            height = info.client_height
            self._ensure_dib(width, height)

            ok = bool(
                _user32.PrintWindow(
                    wintypes.HWND(self._hwnd),
                    wintypes.HDC(self._hdc_mem),
                    PW_CLIENTONLY | PW_RENDERFULLCONTENT,
                )
            )
            byte_size = width * height * 4
            buf = (ctypes.c_ubyte * byte_size).from_address(self._bits_ptr)
            bgra = np.frombuffer(buf, dtype=np.uint8).reshape((height, width, 4))

            if not ok or is_pure_color(bgra[:, :, :3]):
                ok_client = bool(
                    _user32.PrintWindow(
                        wintypes.HWND(self._hwnd),
                        wintypes.HDC(self._hdc_mem),
                        PW_CLIENTONLY,
                    )
                )
                ok = ok or ok_client

            if not ok and self._allow_bitblt_fallback:
                win_dc = _user32.GetDC(wintypes.HWND(self._hwnd))
                if win_dc:
                    try:
                        ok = bool(
                            _gdi32.BitBlt(
                                wintypes.HDC(self._hdc_mem),
                                0,
                                0,
                                width,
                                height,
                                win_dc,
                                0,
                                0,
                                SRCCOPY | CAPTUREBLT,
                            )
                        )
                    finally:
                        _user32.ReleaseDC(wintypes.HWND(self._hwnd), win_dc)

            if not ok:
                raise CaptureError("PrintWindow and BitBlt both failed")

            bgr = np.ascontiguousarray(bgra[:, :, :3])
            pure = is_pure_color(bgr)

            return FramePacket(
                image=bgr,
                timestamp=time.time(),
                width=width,
                height=height,
                dpi=info.dpi,
                scaling=info.scaling,
                backend=self.name,
                generation=self._generation,
                is_pure_color=pure,
            )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._release_gdi()
            self._hwnd = 0


__all__ = ["BitBltCaptureBackend", "is_pure_color"]
