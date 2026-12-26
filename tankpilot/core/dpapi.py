"""Windows DPAPI sealed storage, clock rollback detection, and device fingerprint."""

from __future__ import annotations

import ctypes
import json
import os
import platform
import sys
import threading
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tankpilot.core.crypto import sha256_hex
from tankpilot.core.paths import get_paths

CRYPTPROTECT_UI_FORBIDDEN = 0x01
_DEVICE_DPAPI_ENTROPY = b"TankPilot:DPAPI:Device:v1"
_CLOCK_DPAPI_ENTROPY = b"TankPilot:DPAPI:Clock:v1"
_DPAPI_IO_LOCK = threading.RLock()
_WIN_RETRY_ERRNOS = frozenset({5, 32, 33})


class DpapiError(RuntimeError):
    """Raised when Windows DPAPI protection or unprotection fails."""


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _setup_win32_dpapi():
    if sys.platform != "win32":
        raise DpapiError("Windows DPAPI is only supported on win32")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL

    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL

    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32


def _make_blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array[ctypes.c_ubyte] | None]:
    if not data:
        return _DATA_BLOB(0, None), None
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    return _DATA_BLOB(len(data), buf), buf


def dpapi_protect(
    plaintext: bytes,
    *,
    description: str = "TankPilot",
    entropy: bytes | None = None,
) -> bytes:
    """Encrypt bytes using Windows DPAPI (current user + machine scope, UI forbidden)."""
    if not isinstance(plaintext, (bytes, bytearray)):
        raise TypeError("plaintext must be bytes")
    crypt32, kernel32 = _setup_win32_dpapi()

    in_blob, _in_buf = _make_blob(bytes(plaintext))
    ent_blob_ptr = None
    _ent_buf = None
    if entropy is not None:
        ent_blob, _ent_buf = _make_blob(entropy)
        ent_blob_ptr = ctypes.byref(ent_blob)

    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        description,
        ent_blob_ptr,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise DpapiError(f"CryptProtectData failed with Win32 error {err}")
    try:
        return b"" if out_blob.cbData == 0 else ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def dpapi_unprotect(
    ciphertext: bytes,
    *,
    entropy: bytes | None = None,
) -> bytes:
    """Decrypt bytes sealed by Windows DPAPI; raises DpapiError on tamper or mismatch."""
    if not isinstance(ciphertext, (bytes, bytearray)) or len(ciphertext) == 0:
        raise DpapiError("Empty or invalid DPAPI ciphertext")
    crypt32, kernel32 = _setup_win32_dpapi()

    in_blob, _in_buf = _make_blob(bytes(ciphertext))
    ent_blob_ptr = None
    _ent_buf = None
    if entropy is not None:
        ent_blob, _ent_buf = _make_blob(entropy)
        ent_blob_ptr = ctypes.byref(ent_blob)

    out_blob = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ent_blob_ptr,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise DpapiError(f"CryptUnprotectData failed with Win32 error {err}")
    try:
        return b"" if out_blob.cbData == 0 else ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def _is_transient_win_io_error(exc: OSError) -> bool:
    if isinstance(exc, PermissionError):
        return True
    winerr = getattr(exc, "winerror", None)
    return winerr in _WIN_RETRY_ERRNOS


def _read_bytes_with_retry(path: Path, attempts: int = 8) -> bytes:
    last_exc: OSError | None = None
    for idx in range(attempts):
        try:
            return path.read_bytes()
        except OSError as exc:
            if not _is_transient_win_io_error(exc) or idx == attempts - 1:
                raise
            last_exc = exc
            time.sleep(0.015 * (idx + 1))
    assert last_exc is not None
    raise last_exc


def _atomic_write_bytes(path: Path, data: bytes, attempts: int = 8) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(
        f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}"
    )
    try:
        tmp_path.write_bytes(data)
        for idx in range(attempts):
            try:
                os.replace(tmp_path, path)
                return
            except OSError as exc:
                if not _is_transient_win_io_error(exc) or idx == attempts - 1:
                    raise
                time.sleep(0.015 * (idx + 1))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


@dataclass(frozen=True)
class DeviceIdentityRecord:
    device_id: str
    private_pkcs8_b64u: str
    public_raw_b64u: str
    created_at: str


def save_device_identity(
    record: DeviceIdentityRecord,
    path: Path | None = None,
) -> Path:
    target = path or get_paths().device_dpapi_file
    payload = json.dumps(
        {
            "schema_version": 1,
            "device_id": record.device_id,
            "private_pkcs8_b64u": record.private_pkcs8_b64u,
            "public_raw_b64u": record.public_raw_b64u,
            "created_at": record.created_at,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    sealed = dpapi_protect(
        payload,
        description="TankPilot Device Identity",
        entropy=_DEVICE_DPAPI_ENTROPY,
    )
    _atomic_write_bytes(target, sealed)
    return target


def load_device_identity(path: Path | None = None) -> DeviceIdentityRecord | None:
    target = path or get_paths().device_dpapi_file
    with _DPAPI_IO_LOCK:
        if not target.exists():
            return None
        raw = _read_bytes_with_retry(target)
    plaintext = dpapi_unprotect(raw, entropy=_DEVICE_DPAPI_ENTROPY)
    try:
        data = json.loads(plaintext.decode("utf-8"))
        return DeviceIdentityRecord(
            device_id=str(data["device_id"]),
            private_pkcs8_b64u=str(data["private_pkcs8_b64u"]),
            public_raw_b64u=str(data["public_raw_b64u"]),
            created_at=str(data["created_at"]),
        )
    except Exception as exc:
        raise DpapiError(f"Corrupted device.dpapi payload: {exc}") from exc


def _parse_utc(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class ClockStateRecord:
    last_seen_utc: str
    updated_at: str


@dataclass(frozen=True)
class ClockCheckResult:
    ok: bool
    rollback_detected: bool
    current_utc: str
    last_seen_utc: str
    delta_seconds: float
    message: str


def save_clock_state(
    last_seen_utc: datetime | str,
    path: Path | None = None,
) -> ClockStateRecord:
    target = path or get_paths().clock_state_dpapi_file
    last_dt = _parse_utc(last_seen_utc) if isinstance(last_seen_utc, str) else last_seen_utc.astimezone(timezone.utc)
    now_str = _format_utc(datetime.now(timezone.utc))
    last_str = _format_utc(last_dt)
    payload = json.dumps(
        {
            "schema_version": 1,
            "last_seen_utc": last_str,
            "updated_at": now_str,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    sealed = dpapi_protect(
        payload,
        description="TankPilot Clock State",
        entropy=_CLOCK_DPAPI_ENTROPY,
    )
    with _DPAPI_IO_LOCK:
        _atomic_write_bytes(target, sealed)
    return ClockStateRecord(last_seen_utc=last_str, updated_at=now_str)


def load_clock_state(path: Path | None = None) -> ClockStateRecord | None:
    target = path or get_paths().clock_state_dpapi_file
    with _DPAPI_IO_LOCK:
        if not target.exists():
            return None
        raw = _read_bytes_with_retry(target)
    plaintext = dpapi_unprotect(raw, entropy=_CLOCK_DPAPI_ENTROPY)
    try:
        data = json.loads(plaintext.decode("utf-8"))
        last_str = str(data["last_seen_utc"])
        _parse_utc(last_str)
        return ClockStateRecord(
            last_seen_utc=last_str,
            updated_at=str(data.get("updated_at", last_str)),
        )
    except Exception as exc:
        raise DpapiError(f"Corrupted clock_state.dpapi payload: {exc}") from exc


def check_and_advance_clock_state(
    now_utc: datetime | None = None,
    *,
    tolerance_seconds: int = 60,
    path: Path | None = None,
) -> ClockCheckResult:
    """Verify system clock has not rolled back past sealed monotonic state."""
    current_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    current_str = _format_utc(current_dt)
    with _DPAPI_IO_LOCK:
        existing = load_clock_state(path=path)
        if existing is None:
            save_clock_state(current_dt, path=path)
            return ClockCheckResult(
                ok=True,
                rollback_detected=False,
                current_utc=current_str,
                last_seen_utc=current_str,
                delta_seconds=0.0,
                message="Clock state initialized",
            )

        last_dt = _parse_utc(existing.last_seen_utc)
        delta = (current_dt - last_dt).total_seconds()
        if current_dt < last_dt - timedelta(seconds=tolerance_seconds):
            return ClockCheckResult(
                ok=False,
                rollback_detected=True,
                current_utc=current_str,
                last_seen_utc=existing.last_seen_utc,
                delta_seconds=delta,
                message=(
                    f"Detected system clock rollback of {abs(delta):.0f}s "
                    f"(current={current_str}, last_seen={existing.last_seen_utc})"
                ),
            )

        advanced_dt = current_dt if current_dt > last_dt else last_dt
        advanced_str = _format_utc(advanced_dt)
        if advanced_str != existing.last_seen_utc:
            try:
                save_clock_state(advanced_dt, path=path)
            except OSError as exc:
                # If another local TankPilot process is concurrently advancing the
                # monotonic clock file on Windows, rollback verification has already
                # passed against the sealed on-disk state; avoid false corruption faults.
                if not _is_transient_win_io_error(exc):
                    raise
        return ClockCheckResult(
            ok=True,
            rollback_detected=False,
            current_utc=current_str,
            last_seen_utc=advanced_str,
            delta_seconds=delta,
            message="Clock state valid",
        )


def _read_windows_machine_guid() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            access,
        ) as key:
            value, _reg_type = winreg.QueryValueEx(key, "MachineGuid")
            cleaned = str(value).strip()
            return cleaned or None
    except OSError:
        return None


def compute_device_fingerprint_hash() -> str:
    """Compute a non-sensitive, irreversible SHA-256 device fingerprint hash.

    Never returns or transmits raw MachineGuid or hardware serials.
    """
    machine_guid = _read_windows_machine_guid()
    local_id = machine_guid if machine_guid else f"node:{uuid.getnode()}"
    local_id_hash = sha256_hex(local_id)
    plat_machine = platform.machine() or "unknown"
    cpu_arch = platform.architecture()[0] or "unknown"
    return sha256_hex(f"TankPilot:v1:{plat_machine}:{cpu_arch}:{local_id_hash}")


__all__ = [
    "CRYPTPROTECT_UI_FORBIDDEN",
    "ClockCheckResult",
    "ClockStateRecord",
    "DeviceIdentityRecord",
    "DpapiError",
    "check_and_advance_clock_state",
    "compute_device_fingerprint_hash",
    "dpapi_protect",
    "dpapi_unprotect",
    "load_clock_state",
    "load_device_identity",
    "save_clock_state",
    "save_device_identity",
]
