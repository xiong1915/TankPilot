"""Windows Graphics Capture (WGC) backend using PyWinRT + D3D11 interop."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
import uuid
from ctypes import wintypes
from typing import Any

import numpy as np
import winrt._winrt as wr
import winrt.windows.graphics.capture as wgc
import winrt.windows.graphics.directx as dx
import winrt.windows.graphics.directx.direct3d11 as d3d11

from tankpilot.capture.base import (
    CaptureAccessDeniedError,
    CaptureBackend,
    CaptureError,
    CaptureIneligibleError,
    FramePacket,
)
from tankpilot.capture.bitblt_backend import is_pure_color
from tankpilot.capture.window_finder import UIPI_ELEVATION_MESSAGE, inspect_window

WGC_NO_BORDER_MIN_BUILD = 20348
D3D_DRIVER_TYPE_HARDWARE = 1
D3D_DRIVER_TYPE_WARP = 5
D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
D3D11_SDK_VERSION = 7
D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1
DXGI_FORMAT_B8G8R8A8_UNORM = 87

_IID_IDXGIDevice = uuid.UUID("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
_IID_IGraphicsCaptureItemInterop = uuid.UUID("3628e81b-3cac-4c60-b7f4-23ce0e0c3356")
_IID_IGraphicsCaptureItem = uuid.UUID("79c3f95b-31f7-4ec2-a464-632ef5d30760")
_IID_IDirect3DDxgiInterfaceAccess = uuid.UUID("a9b3d012-3df2-4ee3-b8d1-8695f457d3c1")
_IID_ID3D11Texture2D = uuid.UUID("6f15aaf2-d208-4e89-9ab4-489535d34f9c")


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_uuid(cls, value: uuid.UUID) -> _GUID:
        guid = cls()
        guid.Data1 = value.time_low
        guid.Data2 = value.time_mid
        guid.Data3 = value.time_hi_version
        for idx, b in enumerate(value.bytes[8:]):
            guid.Data4[idx] = b
        return guid


class _D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [
        ("Width", wintypes.UINT),
        ("Height", wintypes.UINT),
        ("MipLevels", wintypes.UINT),
        ("ArraySize", wintypes.UINT),
        ("Format", wintypes.UINT),
        ("SampleDesc_Count", wintypes.UINT),
        ("SampleDesc_Quality", wintypes.UINT),
        ("Usage", wintypes.UINT),
        ("BindFlags", wintypes.UINT),
        ("CPUAccessFlags", wintypes.UINT),
        ("MiscFlags", wintypes.UINT),
    ]


class _D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [
        ("pData", ctypes.c_void_p),
        ("RowPitch", wintypes.UINT),
        ("DepthPitch", wintypes.UINT),
    ]


_PyCapsule_GetName = ctypes.pythonapi.PyCapsule_GetName
_PyCapsule_GetName.restype = ctypes.c_char_p
_PyCapsule_GetName.argtypes = [ctypes.py_object]

_PyCapsule_GetPointer = ctypes.pythonapi.PyCapsule_GetPointer
_PyCapsule_GetPointer.restype = ctypes.c_void_p
_PyCapsule_GetPointer.argtypes = [ctypes.py_object, ctypes.c_char_p]

_PyCapsule_New = ctypes.pythonapi.PyCapsule_New
_PyCapsule_New.restype = ctypes.py_object
_PyCapsule_New.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]

_d3d11 = ctypes.WinDLL("d3d11", use_last_error=True)


def _com_vtbl(ptr: int | ctypes.c_void_p) -> ctypes.POINTER(ctypes.c_void_p):
    addr = ptr.value if isinstance(ptr, ctypes.c_void_p) else int(ptr)
    return ctypes.cast(addr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents


def _com_release(ptr: int | ctypes.c_void_p | None) -> None:
    if not ptr:
        return
    addr = ptr.value if isinstance(ptr, ctypes.c_void_p) else int(ptr)
    if not addr:
        return
    vtbl = _com_vtbl(addr)
    release_fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    release_fn(addr)


def _com_qi(ptr: int | ctypes.c_void_p, iid: uuid.UUID) -> int:
    addr = ptr.value if isinstance(ptr, ctypes.c_void_p) else int(ptr)
    vtbl = _com_vtbl(addr)
    qi_fn = ctypes.WINFUNCTYPE(
        ctypes.c_long,
        ctypes.c_void_p,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    )(vtbl[0])
    out = ctypes.c_void_p()
    guid = _GUID.from_uuid(iid)
    hr = qi_fn(addr, ctypes.byref(guid), ctypes.byref(out))
    if hr != 0 or not out.value:
        raise CaptureError(f"QueryInterface({iid}) failed: 0x{hr & 0xFFFFFFFF:08X}")
    return int(out.value)


def _ensure_mta() -> None:
    try:
        wr.init_apartment(wr.MTA)
    except OSError:
        # Apartment already initialized in current thread (e.g. Qt STA on main thread).
        pass


def _create_capture_item_for_window(hwnd: int) -> wgc.GraphicsCaptureItem:
    _ensure_mta()
    cap = wr.get_activation_factory(wgc.GraphicsCaptureItem, _IID_IGraphicsCaptureItemInterop)
    cap_name = _PyCapsule_GetName(cap)
    interop_ptr = _PyCapsule_GetPointer(cap, cap_name)
    if not interop_ptr:
        raise CaptureIneligibleError("IGraphicsCaptureItemInterop pointer unavailable")

    vtbl = _com_vtbl(interop_ptr)
    create_for_window = ctypes.WINFUNCTYPE(
        ctypes.c_long,
        ctypes.c_void_p,
        wintypes.HWND,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    )(vtbl[3])

    raw_item = ctypes.c_void_p()
    iid_item = _GUID.from_uuid(_IID_IGraphicsCaptureItem)
    hr = create_for_window(interop_ptr, wintypes.HWND(hwnd), ctypes.byref(iid_item), ctypes.byref(raw_item))
    if hr != 0 or not raw_item.value:
        raise CaptureIneligibleError(
            f"CreateForWindow failed for hwnd={hwnd}: 0x{hr & 0xFFFFFFFF:08X}"
        )

    try:
        item_cap = _PyCapsule_New(raw_item.value, b"winrt.interface", None)
        return wr.wrap_interface(item_cap, wgc.GraphicsCaptureItem)
    finally:
        # wrap_interface performs AddRef internally; drop our initial ref.
        _com_release(raw_item.value)


def _create_d3d11_device() -> tuple[int, int, d3d11.IDirect3DDevice]:
    _ensure_mta()
    d3d_dev = ctypes.c_void_p()
    d3d_ctx = ctypes.c_void_p()
    hr = -1
    for driver_type in (D3D_DRIVER_TYPE_HARDWARE, D3D_DRIVER_TYPE_WARP):
        hr = _d3d11.D3D11CreateDevice(
            None,
            driver_type,
            None,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            None,
            0,
            D3D11_SDK_VERSION,
            ctypes.byref(d3d_dev),
            None,
            ctypes.byref(d3d_ctx),
        )
        if hr == 0 and d3d_dev.value and d3d_ctx.value:
            break
    if hr != 0 or not d3d_dev.value or not d3d_ctx.value:
        raise CaptureError(f"D3D11CreateDevice failed: 0x{hr & 0xFFFFFFFF:08X}")

    dxgi_dev = 0
    inspectable = ctypes.c_void_p()
    try:
        dxgi_dev = _com_qi(d3d_dev.value, _IID_IDXGIDevice)
        hr2 = _d3d11.CreateDirect3D11DeviceFromDXGIDevice(
            ctypes.c_void_p(dxgi_dev), ctypes.byref(inspectable)
        )
        if hr2 != 0 or not inspectable.value:
            raise CaptureError(
                f"CreateDirect3D11DeviceFromDXGIDevice failed: 0x{hr2 & 0xFFFFFFFF:08X}"
            )
        dev_cap = _PyCapsule_New(inspectable.value, b"winrt.interface", None)
        winrt_dev = wr.wrap_interface(dev_cap, d3d11.IDirect3DDevice)
        return int(d3d_dev.value), int(d3d_ctx.value), winrt_dev
    except Exception:
        _com_release(d3d_ctx.value)
        _com_release(d3d_dev.value)
        raise
    finally:
        _com_release(inspectable.value)
        _com_release(dxgi_dev)


class WgcCaptureBackend(CaptureBackend):
    """Windows Graphics Capture backend with free-threaded frame pool and self-healing."""

    name: str = "wgc"

    def __init__(
        self,
        *,
        frame_timeout_s: float = 0.6,
        retry_cooldown_s: float = 5.0,
    ) -> None:
        self._lock = threading.RLock()
        self._frame_event = threading.Event()
        self._frame_timeout_s = max(0.05, float(frame_timeout_s))
        self._retry_cooldown_s = max(0.5, float(retry_cooldown_s))
        self._retry_at: float = 0.0

        self._hwnd: int = 0
        self._generation: int = 0
        self._closed: bool = False
        self._item_closed: bool = False

        self._d3d_dev: int = 0
        self._d3d_ctx: int = 0
        self._winrt_dev: d3d11.IDirect3DDevice | None = None
        self._staging_tex: int = 0
        self._staging_w: int = 0
        self._staging_h: int = 0
        self._staging_fmt: int = 0

        self._item: wgc.GraphicsCaptureItem | None = None
        self._item_closed_token: Any = None
        self._frame_pool: wgc.Direct3D11CaptureFramePool | None = None
        self._frame_arrived_token: Any = None
        self._session: wgc.GraphicsCaptureSession | None = None
        self._pool_size: tuple[int, int] = (0, 0)
        self._latest_bgr: np.ndarray | None = None
        self._latest_generation: int = -1
        self._latest_content_size: tuple[int, int] = (0, 0)
        self._last_window_geom: tuple[int, int, int, int] | None = None

    def is_available(self) -> bool:
        if time.monotonic() < self._retry_at:
            return False
        try:
            return bool(wgc.GraphicsCaptureSession.is_supported())
        except Exception:
            return False

    def _mark_cooldown(self) -> None:
        self._retry_at = time.monotonic() + self._retry_cooldown_s

    def attach(self, hwnd: int) -> None:
        with self._lock:
            target = int(hwnd)
            if self._hwnd == target and self._session is not None and not self._item_closed:
                return
            self._teardown_session()
            self._closed = False
            self._item_closed = False
            self._hwnd = target
            self._generation += 1
            self._latest_bgr = None
            self._latest_content_size = (0, 0)
            self._last_window_geom = None
            self._frame_event.clear()

            info = inspect_window(target)
            if info is None or not info.exists:
                raise CaptureIneligibleError("Target window does not exist")
            if not info.uipi_accessible:
                raise CaptureAccessDeniedError(info.uipi_error or UIPI_ELEVATION_MESSAGE)
            if not info.visible or info.minimized or info.client_width <= 0 or info.client_height <= 0:
                raise CaptureIneligibleError("Target window is hidden, minimized, or empty")

            self._start_session(target)

    def _start_session(self, hwnd: int) -> None:
        if not self._d3d_dev or not self._d3d_ctx or self._winrt_dev is None:
            self._d3d_dev, self._d3d_ctx, self._winrt_dev = _create_d3d11_device()

        item = _create_capture_item_for_window(hwnd)
        size = item.size
        if size.width <= 0 or size.height <= 0:
            raise CaptureIneligibleError(f"GraphicsCaptureItem has invalid size {size.width}x{size.height}")

        pool = wgc.Direct3D11CaptureFramePool.create_free_threaded(
            self._winrt_dev,
            dx.DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED,
            2,
            size,
        )
        gen = self._generation
        self._item = item
        self._frame_pool = pool
        self._pool_size = (int(size.width), int(size.height))

        self._item_closed_token = item.add_closed(lambda _sender, _args: self._on_item_closed(gen))
        self._frame_arrived_token = pool.add_frame_arrived(
            lambda sender, _args: self._on_frame_arrived(sender, gen)
        )

        session = pool.create_capture_session(item)
        try:
            session.is_cursor_capture_enabled = False
        except Exception:
            pass
        if sys.getwindowsversion().build >= WGC_NO_BORDER_MIN_BUILD:
            try:
                session.is_border_required = False
            except Exception:
                pass
        session.start_capture()
        self._session = session

    def _on_item_closed(self, generation: int) -> None:
        with self._lock:
            if generation != self._generation or self._closed:
                return
            self._item_closed = True
            self._frame_event.set()

    def _on_frame_arrived(self, sender: wgc.Direct3D11CaptureFramePool, generation: int) -> None:
        with self._lock:
            if self._closed or generation != self._generation or self._frame_pool is None:
                return
            frame = None
            try:
                frame = sender.try_get_next_frame()
                if frame is None:
                    return
                content_size = frame.content_size
                cw, ch = int(content_size.width), int(content_size.height)
                if cw <= 0 or ch <= 0:
                    return
                if (cw, ch) != self._pool_size and self._winrt_dev is not None:
                    sender.recreate(
                        self._winrt_dev,
                        dx.DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED,
                        2,
                        content_size,
                    )
                    self._pool_size = (cw, ch)

                bgr = self._surface_to_bgr(frame.surface, expected_size=(cw, ch))
                if bgr is not None:
                    self._latest_bgr = bgr
                    self._latest_content_size = (cw, ch)
                    self._latest_generation = generation
                    self._frame_event.set()
            except Exception:
                pass
            finally:
                if frame is not None:
                    try:
                        frame.close()
                    except Exception:
                        pass

    def _ensure_staging_texture(self, width: int, height: int, fmt: int) -> int:
        if (
            self._staging_tex
            and self._staging_w == width
            and self._staging_h == height
            and self._staging_fmt == fmt
        ):
            return self._staging_tex
        if self._staging_tex:
            _com_release(self._staging_tex)
            self._staging_tex = 0
        desc = _D3D11_TEXTURE2D_DESC(
            Width=width,
            Height=height,
            MipLevels=1,
            ArraySize=1,
            Format=fmt,
            SampleDesc_Count=1,
            SampleDesc_Quality=0,
            Usage=D3D11_USAGE_STAGING,
            BindFlags=0,
            CPUAccessFlags=D3D11_CPU_ACCESS_READ,
            MiscFlags=0,
        )
        dev_vtbl = _com_vtbl(self._d3d_dev)
        create_tex2d = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.POINTER(_D3D11_TEXTURE2D_DESC),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )(dev_vtbl[5])
        tex = ctypes.c_void_p()
        hr = create_tex2d(self._d3d_dev, ctypes.byref(desc), None, ctypes.byref(tex))
        if hr != 0 or not tex.value:
            raise CaptureError(f"CreateTexture2D staging failed: 0x{hr & 0xFFFFFFFF:08X}")
        self._staging_tex = int(tex.value)
        self._staging_w = width
        self._staging_h = height
        self._staging_fmt = fmt
        return self._staging_tex

    def _surface_to_bgr(
        self,
        surface: d3d11.IDirect3DSurface,
        *,
        expected_size: tuple[int, int] | None = None,
    ) -> np.ndarray | None:
        raw_surf = wr.interface_pointer(surface)
        if not raw_surf:
            return None
        access_ptr = 0
        src_tex_ptr = 0
        try:
            access_ptr = _com_qi(raw_surf, _IID_IDirect3DDxgiInterfaceAccess)
            access_vtbl = _com_vtbl(access_ptr)
            get_iface = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            )(access_vtbl[3])
            src_tex = ctypes.c_void_p()
            iid_tex = _GUID.from_uuid(_IID_ID3D11Texture2D)
            hr = get_iface(access_ptr, ctypes.byref(iid_tex), ctypes.byref(src_tex))
            if hr != 0 or not src_tex.value:
                return None
            src_tex_ptr = int(src_tex.value)

            tex_vtbl = _com_vtbl(src_tex_ptr)
            get_desc = ctypes.WINFUNCTYPE(
                None,
                ctypes.c_void_p,
                ctypes.POINTER(_D3D11_TEXTURE2D_DESC),
            )(tex_vtbl[10])
            desc = _D3D11_TEXTURE2D_DESC()
            get_desc(src_tex_ptr, ctypes.byref(desc))
            w, h = int(desc.Width), int(desc.Height)
            if w <= 0 or h <= 0:
                return None
            if expected_size is not None:
                exp_w, exp_h = int(expected_size[0]), int(expected_size[1])
                if exp_w > 0 and exp_h > 0 and (w < exp_w or h < exp_h):
                    # Discard truncated transitional frame while frame pool is expanding
                    # (e.g., 2625x1470 -> 3840x2160) so caller waits for full-sized texture.
                    return None

            stg_ptr = self._ensure_staging_texture(w, h, int(desc.Format) or DXGI_FORMAT_B8G8R8A8_UNORM)
            ctx_vtbl = _com_vtbl(self._d3d_ctx)
            copy_res = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
                ctx_vtbl[47]
            )
            map_fn = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.UINT,
                wintypes.UINT,
                wintypes.UINT,
                ctypes.POINTER(_D3D11_MAPPED_SUBRESOURCE),
            )(ctx_vtbl[14])
            unmap_fn = ctypes.WINFUNCTYPE(
                None, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT
            )(ctx_vtbl[15])

            copy_res(self._d3d_ctx, stg_ptr, src_tex_ptr)
            mapped = _D3D11_MAPPED_SUBRESOURCE()
            hr_map = map_fn(self._d3d_ctx, stg_ptr, 0, D3D11_MAP_READ, 0, ctypes.byref(mapped))
            if hr_map != 0 or not mapped.pData:
                return None
            try:
                pitch = int(mapped.RowPitch)
                total_bytes = pitch * h
                raw_buf = (ctypes.c_ubyte * total_bytes).from_address(int(mapped.pData))
                view = np.frombuffer(raw_buf, dtype=np.uint8).reshape((h, pitch))
                bgra = view[:, : w * 4].reshape((h, w, 4))
                bgr = bgra[:, :, :3]
                if expected_size is not None:
                    exp_w, exp_h = int(expected_size[0]), int(expected_size[1])
                    if exp_w > 0 and exp_h > 0 and (exp_w < w or exp_h < h):
                        # Clamp oversized shrinking pool textures (e.g., 3840x2160 -> 2625x1470)
                        # to the valid WGC ContentSize region to strip stale right/bottom padding.
                        bgr = bgr[:exp_h, :exp_w]
                return np.ascontiguousarray(bgr)
            finally:
                unmap_fn(self._d3d_ctx, stg_ptr, 0)
        finally:
            _com_release(src_tex_ptr)
            _com_release(access_ptr)

    def _crop_to_client(self, bgr: np.ndarray, info: Any) -> np.ndarray:
        tex_h, tex_w = bgr.shape[:2]
        cw, ch = info.client_width, info.client_height
        if cw <= 0 or ch <= 0:
            return bgr
        if tex_w == cw and tex_h == ch:
            return bgr
        offset_x = max(0, info.client_left - info.extended_bounds[0])
        offset_y = max(0, info.client_top - info.extended_bounds[1])
        if offset_x + cw <= tex_w and offset_y + ch <= tex_h:
            return np.ascontiguousarray(bgr[offset_y : offset_y + ch, offset_x : offset_x + cw])
        # Fallback: center-bottom alignment for standard framed windows
        crop_w = min(cw, tex_w)
        crop_h = min(ch, tex_h)
        start_x = max(0, (tex_w - crop_w) // 2)
        start_y = max(0, tex_h - crop_h)
        return np.ascontiguousarray(bgr[start_y : start_y + crop_h, start_x : start_x + crop_w])

    def capture_frame(self) -> FramePacket | None:
        with self._lock:
            if self._closed or self._hwnd <= 0:
                return None
            if time.monotonic() < self._retry_at:
                raise CaptureIneligibleError("WGC backend in retry cooldown")
            hwnd = self._hwnd
            info = inspect_window(hwnd)
            if info is None or not info.exists:
                raise CaptureIneligibleError("Target window no longer exists")
            if not info.uipi_accessible:
                raise CaptureAccessDeniedError(info.uipi_error or UIPI_ELEVATION_MESSAGE)
            if not info.visible or info.minimized or info.client_width <= 0 or info.client_height <= 0:
                raise CaptureIneligibleError("Target window is hidden or minimized")

            if self._session is None or self._item_closed:
                try:
                    self._teardown_session()
                    self._item_closed = False
                    self._generation += 1
                    self._start_session(hwnd)
                except CaptureError:
                    self._mark_cooldown()
                    raise
                except Exception as exc:
                    self._mark_cooldown()
                    raise CaptureError(f"WGC session restart failed: {exc}") from exc

            ext_w = max(0, info.extended_bounds[2] - info.extended_bounds[0])
            ext_h = max(0, info.extended_bounds[3] - info.extended_bounds[1])
            cur_geom = (info.client_width, info.client_height, ext_w, ext_h)
            geom_changed = self._last_window_geom is not None and cur_geom != self._last_window_geom
            self._last_window_geom = cur_geom

            expected_gen = self._generation
            cached = self._latest_bgr if self._latest_generation == expected_gen else None
            if cached is not None:
                ch, cw = cached.shape[:2]
                if geom_changed or cw < info.client_width or ch < info.client_height:
                    # Window resized (e.g. 2625x1470 <-> 3840x2160): drop stale cached texture
                    # and wait for a fresh frame matching the new geometry.
                    self._latest_bgr = None
                    self._frame_event.clear()
                    cached = None

        # Wait briefly outside lock so WinRT frame_arrived callback can acquire self._lock
        if cached is None:
            self._frame_event.wait(timeout=self._frame_timeout_s)
        else:
            # Give a tiny window for a fresher frame if one just arrived, otherwise return latest
            self._frame_event.wait(timeout=0.02)

        with self._lock:
            if self._closed or self._item_closed or self._generation != expected_gen:
                raise CaptureIneligibleError("WGC capture session invalidated or closed")
            info_now = inspect_window(hwnd)
            if info_now is None or not info_now.exists:
                raise CaptureIneligibleError("Target window no longer exists")
            if not info_now.uipi_accessible:
                raise CaptureAccessDeniedError(info_now.uipi_error or UIPI_ELEVATION_MESSAGE)
            if (
                not info_now.visible
                or info_now.minimized
                or info_now.client_width <= 0
                or info_now.client_height <= 0
            ):
                raise CaptureIneligibleError("Target window is hidden or minimized")

            bgr = self._latest_bgr if self._latest_generation == expected_gen else None
            if bgr is None:
                self._mark_cooldown()
                raise CaptureError("WGC timed out waiting for frame")
            self._frame_event.clear()
            cropped = self._crop_to_client(bgr, info_now)
            h, w = cropped.shape[:2]
            pure = is_pure_color(cropped)
            return FramePacket(
                image=cropped,
                timestamp=time.time(),
                width=w,
                height=h,
                dpi=info_now.dpi,
                scaling=info_now.scaling,
                backend=self.name,
                generation=expected_gen,
                is_pure_color=pure,
            )

    def _teardown_session(self) -> None:
        if self._item is not None and self._item_closed_token is not None:
            try:
                self._item.remove_closed(self._item_closed_token)
            except Exception:
                pass
        self._item_closed_token = None

        if self._frame_pool is not None and self._frame_arrived_token is not None:
            try:
                self._frame_pool.remove_frame_arrived(self._frame_arrived_token)
            except Exception:
                pass
        self._frame_arrived_token = None

        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
        self._session = None

        if self._frame_pool is not None:
            try:
                self._frame_pool.close()
            except Exception:
                pass
        self._frame_pool = None
        self._item = None
        self._pool_size = (0, 0)
        self._latest_bgr = None
        self._latest_content_size = (0, 0)
        self._last_window_geom = None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._frame_event.set()
            self._teardown_session()
            if self._staging_tex:
                _com_release(self._staging_tex)
                self._staging_tex = 0
            self._staging_w = 0
            self._staging_h = 0
            self._staging_fmt = 0
            self._winrt_dev = None
            if self._d3d_ctx:
                _com_release(self._d3d_ctx)
                self._d3d_ctx = 0
            if self._d3d_dev:
                _com_release(self._d3d_dev)
                self._d3d_dev = 0
            self._hwnd = 0


__all__ = ["WGC_NO_BORDER_MIN_BUILD", "WgcCaptureBackend"]
