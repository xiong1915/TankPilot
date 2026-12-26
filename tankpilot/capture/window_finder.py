"""Win32 window discovery, DPI/geometry inspection, and UIPI elevation checks."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from typing import Iterable, Sequence

import psutil

UIPI_ELEVATION_MESSAGE = (
    "目标窗口权限高于助手，请以普通权限运行游戏或匹配运行权限，禁止提权绕过"
)

MOCK_TITLE_PATTERNS: tuple[str, ...] = ("TankPilot Mock Game",)

REAL_TITLE_PATTERNS: tuple[str, ...] = (
    "巅峰坦克",
    "Peak Tank",
)

DEFAULT_TITLE_PATTERNS: tuple[str, ...] = (
    *MOCK_TITLE_PATTERNS,
    *REAL_TITLE_PATTERNS,
)


def title_patterns_for_source_mode(source_mode: str | None) -> tuple[str, ...]:
    """Return strict window title patterns for mock vs real source modes."""
    mode = str(source_mode or "").strip().lower()
    if mode == "mock":
        return MOCK_TITLE_PATTERNS
    if mode == "real":
        return REAL_TITLE_PATTERNS
    return DEFAULT_TITLE_PATTERNS

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_POPUP = 0x80000000
WS_EX_TOOLWINDOW = 0x00000080

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_INTEGRITY_LEVEL = 25
ERROR_ACCESS_DENIED = 5
ERROR_INSUFFICIENT_BUFFER = 122

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class _TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [("Label", _SID_AND_ATTRIBUTES)]


_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetDesktopWindow.argtypes = []
_user32.GetDesktopWindow.restype = wintypes.HWND
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
_user32.GetClientRect.restype = wintypes.BOOL
_user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(_POINT)]
_user32.ClientToScreen.restype = wintypes.BOOL
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
_user32.GetWindowRect.restype = wintypes.BOOL
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongW.restype = wintypes.LONG
_user32.GetDpiForWindow.argtypes = [wintypes.HWND]
_user32.GetDpiForWindow.restype = wintypes.UINT
_user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
_user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL

_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)


def enable_per_monitor_dpi_awareness() -> bool:
    """Enable Per-Monitor V2 DPI awareness so Win32 APIs return physical pixels."""
    try:
        return bool(_user32.SetProcessDpiAwarenessContext(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
    except Exception:
        return False


enable_per_monitor_dpi_awareness()

_dwmapi.DwmGetWindowAttribute.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
]
_dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.GetCurrentProcess.argtypes = []
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_advapi32.OpenProcessToken.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.HANDLE),
]
_advapi32.OpenProcessToken.restype = wintypes.BOOL
_advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_advapi32.GetTokenInformation.restype = wintypes.BOOL
_advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
_advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
_advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """Snapshot of a Win32 window's geometry, state, DPI, and UIPI accessibility."""

    hwnd: int
    title: str
    class_name: str
    process_id: int
    process_name: str
    exe_path: str
    exists: bool
    visible: bool
    minimized: bool
    is_foreground: bool
    client_width: int
    client_height: int
    client_left: int
    client_top: int
    window_rect: tuple[int, int, int, int]
    extended_bounds: tuple[int, int, int, int]
    is_borderless: bool
    dpi: int
    scaling: float
    uipi_accessible: bool
    uipi_error: str
    integrity_level: int = 0

    @property
    def client_box(self) -> tuple[int, int, int, int]:
        return (
            self.client_left,
            self.client_top,
            self.client_left + self.client_width,
            self.client_top + self.client_height,
        )


def _get_token_integrity_rid(process_handle: int) -> int | None:
    token_handle = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(process_handle, TOKEN_QUERY, ctypes.byref(token_handle)):
        return None
    try:
        needed = wintypes.DWORD(0)
        _advapi32.GetTokenInformation(token_handle, TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(needed))
        err = ctypes.get_last_error()
        if err != ERROR_INSUFFICIENT_BUFFER or needed.value == 0:
            return None
        buf = (ctypes.c_ubyte * needed.value)()
        if not _advapi32.GetTokenInformation(
            token_handle,
            TOKEN_INTEGRITY_LEVEL,
            ctypes.byref(buf),
            needed.value,
            ctypes.byref(needed),
        ):
            return None
        label = ctypes.cast(buf, ctypes.POINTER(_TOKEN_MANDATORY_LABEL)).contents
        sid_ptr = label.Label.Sid
        if not sid_ptr:
            return None
        count_ptr = _advapi32.GetSidSubAuthorityCount(sid_ptr)
        if not count_ptr or count_ptr[0] == 0:
            return None
        rid_ptr = _advapi32.GetSidSubAuthority(sid_ptr, count_ptr[0] - 1)
        return int(rid_ptr[0]) if rid_ptr else None
    finally:
        _kernel32.CloseHandle(token_handle)


def get_current_process_integrity() -> int:
    rid = _get_token_integrity_rid(_kernel32.GetCurrentProcess())
    return rid if rid is not None else 0x2000


def check_uipi_access(pid: int) -> tuple[bool, str, int]:
    """Check whether current process can interact with target PID without UIPI blocking.

    Returns (uipi_accessible, diagnostic_message, target_integrity_rid).
    """
    if pid <= 0:
        return True, "", 0
    ctypes.set_last_error(0)
    h_proc = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid))
    if not h_proc:
        err = ctypes.get_last_error()
        if err == ERROR_ACCESS_DENIED:
            return False, UIPI_ELEVATION_MESSAGE, 0
        return True, "", 0
    try:
        target_rid = _get_token_integrity_rid(h_proc)
        current_rid = get_current_process_integrity()
        if target_rid is not None and target_rid > current_rid:
            return False, UIPI_ELEVATION_MESSAGE, target_rid
        return True, "", target_rid or 0
    finally:
        _kernel32.CloseHandle(h_proc)


def get_window_title(hwnd: int) -> str:
    length = _user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(wintypes.HWND(hwnd), buf, length + 1)
    return buf.value


def get_window_class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    length = _user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
    return buf.value[:length] if length > 0 else ""


def get_window_dpi(hwnd: int) -> int:
    try:
        dpi = int(_user32.GetDpiForWindow(wintypes.HWND(hwnd)))
        return dpi if dpi > 0 else 96
    except Exception:
        return 96


def get_extended_frame_bounds(hwnd: int, fallback: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    rect = _RECT()
    hr = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if hr == 0:
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    return fallback


def is_window_cloaked(hwnd: int) -> bool:
    cloaked = wintypes.DWORD(0)
    hr = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_CLOAKED,
        ctypes.byref(cloaked),
        ctypes.sizeof(cloaked),
    )
    return hr == 0 and cloaked.value != 0


def _get_process_metadata(pid: int) -> tuple[str, str]:
    if pid <= 0:
        return "", ""
    try:
        proc = psutil.Process(pid)
        name = proc.name() or ""
        try:
            exe = proc.exe() or ""
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            exe = ""
        return name, exe
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
        return "", ""


def inspect_window(hwnd: int) -> WindowInfo | None:
    """Inspect a Win32 HWND and return WindowInfo, or None if the handle is invalid."""
    hwnd_int = int(hwnd)
    if hwnd_int <= 0 or not _user32.IsWindow(wintypes.HWND(hwnd_int)):
        return None

    title = get_window_title(hwnd_int)
    class_name = get_window_class_name(hwnd_int)
    visible = bool(_user32.IsWindowVisible(wintypes.HWND(hwnd_int)))
    minimized = bool(_user32.IsIconic(wintypes.HWND(hwnd_int)))
    fg = int(_user32.GetForegroundWindow() or 0)
    is_foreground = fg == hwnd_int

    pid_dw = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd_int), ctypes.byref(pid_dw))
    pid = int(pid_dw.value)
    proc_name, exe_path = _get_process_metadata(pid)

    win_rect = _RECT()
    _user32.GetWindowRect(wintypes.HWND(hwnd_int), ctypes.byref(win_rect))
    window_rect = (
        int(win_rect.left),
        int(win_rect.top),
        int(win_rect.right),
        int(win_rect.bottom),
    )
    extended_bounds = get_extended_frame_bounds(hwnd_int, window_rect)

    cli_rect = _RECT()
    _user32.GetClientRect(wintypes.HWND(hwnd_int), ctypes.byref(cli_rect))
    client_width = max(0, int(cli_rect.right - cli_rect.left))
    client_height = max(0, int(cli_rect.bottom - cli_rect.top))

    pt = _POINT(0, 0)
    if _user32.ClientToScreen(wintypes.HWND(hwnd_int), ctypes.byref(pt)):
        client_left = int(pt.x)
        client_top = int(pt.y)
    else:
        client_left = window_rect[0]
        client_top = window_rect[1]

    style = int(_user32.GetWindowLongW(wintypes.HWND(hwnd_int), GWL_STYLE))
    has_caption = bool(style & WS_CAPTION)
    is_borderless = (not has_caption) or (
        bool(style & WS_POPUP) and client_width == (window_rect[2] - window_rect[0])
    )

    dpi = get_window_dpi(hwnd_int)
    scaling = round(dpi / 96.0, 4)
    uipi_ok, uipi_err, integrity = check_uipi_access(pid)

    return WindowInfo(
        hwnd=hwnd_int,
        title=title,
        class_name=class_name,
        process_id=pid,
        process_name=proc_name,
        exe_path=exe_path,
        exists=True,
        visible=visible,
        minimized=minimized,
        is_foreground=is_foreground,
        client_width=client_width,
        client_height=client_height,
        client_left=client_left,
        client_top=client_top,
        window_rect=window_rect,
        extended_bounds=extended_bounds,
        is_borderless=is_borderless,
        dpi=dpi,
        scaling=scaling,
        uipi_accessible=uipi_ok,
        uipi_error=uipi_err,
        integrity_level=integrity,
    )


def list_windows(
    *,
    visible_only: bool = True,
    include_untitled: bool = False,
    min_width: int = 80,
    min_height: int = 80,
    skip_cloaked: bool = True,
) -> list[WindowInfo]:
    """Enumerate top-level Win32 windows matching visibility/size filters."""
    hwnds: list[int] = []

    def _callback(hwnd: int, _lparam: int) -> bool:
        h = int(hwnd)
        if visible_only and not _user32.IsWindowVisible(wintypes.HWND(h)):
            return True
        ex_style = int(_user32.GetWindowLongW(wintypes.HWND(h), GWL_EXSTYLE))
        if ex_style & WS_EX_TOOLWINDOW:
            return True
        if skip_cloaked and is_window_cloaked(h):
            return True
        hwnds.append(h)
        return True

    cb = _WNDENUMPROC(_callback)
    _user32.EnumWindows(cb, 0)

    results: list[WindowInfo] = []
    for h in hwnds:
        info = inspect_window(h)
        if info is None:
            continue
        if not include_untitled and not info.title.strip():
            continue
        if not info.minimized and (info.client_width < min_width or info.client_height < min_height):
            continue
        results.append(info)
    return results


_GENERIC_HOST_PROCESSES = frozenset(
    {
        "python.exe",
        "pythonw.exe",
        "pytest.exe",
        "explorer.exe",
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
    }
)


def is_assistant_window(title: str) -> bool:
    """Return True if the window title belongs to TankPilot's own assistant or capture UI."""
    title_l = title.strip().lower()
    return title_l.startswith(("tankpilot 巅峰坦克助手", "tankpilot capture"))


def find_game_window(
    title_patterns: Sequence[str] | Iterable[str] | None = None,
    process_patterns: Sequence[str] | Iterable[str] | None = None,
    *,
    visible_only: bool = True,
) -> WindowInfo | None:
    """Auto-discover target game window by title or process name patterns."""
    t_patterns = [p.lower() for p in (title_patterns or DEFAULT_TITLE_PATTERNS) if p and p.strip()]
    p_patterns = [p.lower() for p in (process_patterns or ()) if p and p.strip()]

    candidates = list_windows(visible_only=visible_only, include_untitled=False, min_width=100, min_height=100)
    scored: list[tuple[int, WindowInfo]] = []
    for win in candidates:
        title_l = win.title.lower()
        if win.minimized or is_assistant_window(win.title):
            continue
        proc_l = win.process_name.lower()
        score = 0
        for idx, pat in enumerate(t_patterns):
            if pat == title_l:
                score = max(score, 100 - idx)
            elif pat in title_l:
                score = max(score, 80 - idx)
        for idx, pat in enumerate(p_patterns):
            if pat == proc_l:
                score = max(score, 70 - idx)
            elif pat in proc_l:
                score = max(score, 50 - idx)
        if score > 0:
            if win.is_foreground:
                score += 5
            scored.append((score, win))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def rebind_window_target(
    last_hwnd: int,
    *,
    last_pid: int = 0,
    last_title: str = "",
    last_process_name: str = "",
    exclude_hwnd: int = 0,
    min_width: int = 100,
    min_height: int = 100,
) -> WindowInfo | None:
    """Re-locate the target game window after resolution switch or HWND recreation.

    Preserves strict isolation: never binds to TankPilot's own assistant/capture
    windows and avoids cross-binding unrelated windows hosted by generic processes
    such as ``python.exe``.
    """
    if last_hwnd > 0 and last_hwnd != exclude_hwnd:
        cur = inspect_window(last_hwnd)
        if (
            cur is not None
            and cur.exists
            and cur.visible
            and not cur.minimized
            and cur.client_width >= min_width
            and cur.client_height >= min_height
        ):
            return cur

    title_norm = last_title.strip().lower()
    proc_norm = last_process_name.strip().lower()
    is_generic_host = proc_norm in _GENERIC_HOST_PROCESSES

    candidates = list_windows(
        visible_only=True,
        include_untitled=True,
        min_width=min_width,
        min_height=min_height,
    )
    scored: list[tuple[tuple[int, int, int], WindowInfo]] = []
    for win in candidates:
        if win.hwnd == exclude_hwnd or win.minimized or is_assistant_window(win.title):
            continue
        win_title = win.title.strip().lower()
        win_proc = win.process_name.strip().lower()

        same_pid = last_pid > 0 and win.process_id == last_pid
        same_proc = bool(proc_norm) and win_proc == proc_norm
        exact_title = bool(title_norm) and win_title == title_norm
        partial_title = bool(title_norm) and bool(win_title) and (
            title_norm in win_title or win_title in title_norm
        )

        score = 0
        if same_pid:
            if exact_title:
                score = 120
            elif partial_title:
                score = 105
            elif not is_generic_host and (not title_norm or not win_title):
                score = 95
            elif not is_generic_host and not title_norm:
                score = 90
        elif same_proc and not is_generic_host:
            if exact_title:
                score = 88
            elif partial_title:
                score = 82
            elif not title_norm or not win_title:
                score = 78
        elif exact_title:
            score = 75

        if score > 0:
            fg_bonus = 1 if win.is_foreground else 0
            area = win.client_width * win.client_height
            scored.append(((score, fg_bonus, area), win))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def is_window_supported_mode(info: WindowInfo) -> tuple[bool, str]:
    """Check whether the window resolution/aspect ratio matches supported 16:9 modes."""
    if not info.exists:
        return False, "目标窗口不存在或已关闭"
    if info.minimized:
        return False, "目标窗口处于最小化状态"
    if info.client_width <= 0 or info.client_height <= 0:
        return False, "目标窗口客户区尺寸无效"
    ratio = info.client_width / float(info.client_height)
    expected_16_9 = 16.0 / 9.0
    if abs(ratio - expected_16_9) > 0.03:
        return False, (
            f"不支持的窗口比例 {info.client_width}x{info.client_height}（仅支持 16:9 窗口化或无边框窗口）"
        )
    return True, "supported"


__all__ = [
    "DEFAULT_TITLE_PATTERNS",
    "UIPI_ELEVATION_MESSAGE",
    "WindowInfo",
    "check_uipi_access",
    "enable_per_monitor_dpi_awareness",
    "find_game_window",
    "get_current_process_integrity",
    "get_extended_frame_bounds",
    "get_window_class_name",
    "get_window_dpi",
    "get_window_title",
    "inspect_window",
    "is_assistant_window",
    "is_window_cloaked",
    "is_window_supported_mode",
    "list_windows",
    "rebind_window_target",
]
