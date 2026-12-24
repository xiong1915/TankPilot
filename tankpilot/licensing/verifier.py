"""Ed25519 license credential verification, anti-rollback gate, and 15-minute poller."""

from __future__ import annotations

import inspect
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import httpx

from tankpilot import __version__
from tankpilot.core.crypto import load_public_keys, verify_canonical_json
from tankpilot.core.db import TankPilotDB
from tankpilot.core.dpapi import (
    DpapiError,
    check_and_advance_clock_state,
    load_clock_state,
    save_clock_state,
)
from tankpilot.core.license_gate import (
    LicenseCheckError,
    LicenseCheckResult,
    set_license_gate,
)
from tankpilot.core.models import LocalLicenseCache
from tankpilot.core.paths import get_paths
from tankpilot.licensing.device_identity import DeviceIdentity

if TYPE_CHECKING:
    from tankpilot.licensing.client import LicensingClient

logger = logging.getLogger(__name__)

MAX_OFFLINE_GRACE_HOURS = 24
DEFAULT_CLOCK_TOLERANCE_SECONDS = 60
DEFAULT_POLL_INTERVAL_SECONDS = 15 * 60

REMOTE_REVOCATION_CODES = frozenset(
    {
        "LICENSE_REVOKED",
        "LICENSE_DISABLED",
        "LICENSE_EXPIRED",
        "DEVICE_REBOUND",
        "DEVICE_REVOKED",
        "DEVICE_NOT_REGISTERED",
        "LICENSE_NOT_ACTIVE",
        "LICENSE_NOT_FOUND",
    }
)


def _parse_utc(ts: str) -> datetime:
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError("Empty UTC timestamp")
    dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _invoke_callback(cb: Callable[..., Any], code: str, message: str) -> None:
    try:
        sig = inspect.signature(cb)
        positional = [
            p
            for p in sig.parameters.values()
            if p.kind
            in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]
        has_varargs = any(
            p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values()
        )
        if has_varargs or len(positional) >= 2:
            cb(code, message)
        elif len(positional) == 1:
            cb(code)
        else:
            cb()
    except Exception:
        logger.exception("Safe-stop callback raised an error during %s", code)


class SignedLicenseGate:
    """Fail-closed LicenseGate backed by Ed25519 credentials and DPAPI clock state."""

    def __init__(
        self,
        *,
        identity: DeviceIdentity,
        db: TankPilotDB,
        license_public_key_b64: str | None = None,
        expected_env: str | None = None,
        clock_state_path: Path | None = None,
        clock_tolerance_seconds: int = DEFAULT_CLOCK_TOLERANCE_SECONDS,
        clock_fn: Callable[[], datetime] | None = None,
        register: bool = True,
        on_stop: Callable[..., Any] | None = None,
    ) -> None:
        bundle = load_public_keys(env=expected_env)
        self.expected_env = bundle.env
        self.license_public_key_b64 = (
            license_public_key_b64 or bundle.license_public_key_b64
        ).strip()
        if not self.license_public_key_b64:
            raise LicenseCheckError(
                "未配置授权验签公钥 (LICENSE_PUBLIC_KEY_B64)",
                code="MISSING_LICENSE_PUBLIC_KEY",
            )

        self.identity = identity
        self.db = db
        self.clock_state_path = (
            Path(clock_state_path)
            if clock_state_path is not None
            else get_paths().clock_state_dpapi_file
        )
        self.clock_tolerance_seconds = max(0, int(clock_tolerance_seconds))
        self._clock_fn = clock_fn or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._callback_guard = threading.local()
        self._stop_callbacks: list[Callable[..., Any]] = []
        if on_stop is not None:
            self._stop_callbacks.append(on_stop)
        self._revoked_state: tuple[str, str] | None = None

        if register:
            set_license_gate(self)

    def register_stop_callback(self, callback: Callable[..., Any]) -> None:
        with self._lock:
            if callback not in self._stop_callbacks:
                self._stop_callbacks.append(callback)

    def unregister_stop_callback(self, callback: Callable[..., Any]) -> None:
        with self._lock:
            self._stop_callbacks = [cb for cb in self._stop_callbacks if cb is not callback]

    def _trigger_stop_callbacks(self, code: str, message: str) -> None:
        if getattr(self._callback_guard, "active", False):
            return
        with self._lock:
            callbacks = list(self._stop_callbacks)
        self._callback_guard.active = True
        try:
            for cb in callbacks:
                _invoke_callback(cb, code, message)
        finally:
            self._callback_guard.active = False

    def _now_utc(self, now_utc: datetime | None = None) -> datetime:
        dt = now_utc if now_utc is not None else self._clock_fn()
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def _verify_credential_structure_and_sig(
        self,
        credential: dict[str, Any],
    ) -> tuple[dict[str, Any], datetime, datetime, datetime | None, datetime]:
        if not isinstance(credential, dict):
            raise LicenseCheckError("授权凭证格式无效", code="INVALID_CREDENTIAL")
        payload = credential.get("payload")
        signature_b64 = credential.get("signature_b64")
        if not isinstance(payload, dict) or not isinstance(signature_b64, str) or not signature_b64:
            raise LicenseCheckError("授权凭证缺少 payload 或签名", code="INVALID_CREDENTIAL")

        if not verify_canonical_json(self.license_public_key_b64, payload, signature_b64):
            raise LicenseCheckError("授权凭证 Ed25519 签名验证失败", code="INVALID_SIGNATURE")

        if payload.get("schema_version") != 1:
            raise LicenseCheckError("不支持的授权凭证版本", code="UNSUPPORTED_SCHEMA")

        cred_env = str(payload.get("env", "")).strip().lower()
        if cred_env != self.expected_env:
            raise LicenseCheckError(
                f"授权环境不匹配: expected={self.expected_env}, got={cred_env}",
                code="ENV_MISMATCH",
            )

        if str(payload.get("device_id", "")).strip() != self.identity.device_id:
            raise LicenseCheckError("授权凭证绑定的 device_id 与本机不匹配", code="DEVICE_MISMATCH")

        if (
            str(payload.get("device_public_key_sha256", "")).strip().lower()
            != self.identity.public_key_sha256.lower()
        ):
            raise LicenseCheckError("授权凭证设备公钥摘要不匹配", code="DEVICE_KEY_MISMATCH")

        status = str(payload.get("status", "")).strip().lower()
        if status != "active":
            code_map = {
                "revoked": "LICENSE_REVOKED",
                "disabled": "LICENSE_DISABLED",
                "expired": "LICENSE_EXPIRED",
            }
            raise LicenseCheckError(
                f"授权状态不可用: {status}",
                code=code_map.get(status, "LICENSE_NOT_ACTIVE"),
            )

        try:
            _issued_at = _parse_utc(str(payload["issued_at"]))
            server_time = _parse_utc(str(payload["server_time"]))
            offline_grace_until = _parse_utc(str(payload["offline_grace_until"]))
            raw_exp = payload.get("expires_at")
            expires_at = _parse_utc(str(raw_exp)) if raw_exp is not None else None
        except Exception as exc:
            raise LicenseCheckError(
                f"授权凭证时间戳字段无效: {exc}", code="INVALID_CREDENTIAL_TIME"
            ) from exc

        max_grace = server_time + timedelta(hours=MAX_OFFLINE_GRACE_HOURS)
        if expires_at is not None and expires_at < max_grace:
            max_grace = expires_at
        if offline_grace_until > max_grace:
            raise LicenseCheckError(
                "授权凭证离线宽限期超过 24 小时或到期时间上限",
                code="INVALID_OFFLINE_GRACE",
            )

        license_id = str(payload.get("license_id", "")).strip()
        license_version = payload.get("license_version")
        if not license_id or not isinstance(license_version, int) or license_version < 1:
            raise LicenseCheckError("授权凭证缺少合法 license_id 或版本号", code="INVALID_CREDENTIAL")

        return payload, server_time, offline_grace_until, expires_at, _issued_at

    def _check_and_advance_monotonic_clock(
        self,
        now_dt: datetime,
        cache: LocalLicenseCache | None,
    ) -> str:
        try:
            clock_res = check_and_advance_clock_state(
                now_utc=now_dt,
                tolerance_seconds=self.clock_tolerance_seconds,
                path=self.clock_state_path,
            )
        except DpapiError as exc:
            raise LicenseCheckError(
                f"本地时钟防回拨状态损坏或无法解密: {exc}",
                code="CLOCK_STATE_CORRUPTED",
            ) from exc

        if not clock_res.ok or clock_res.rollback_detected:
            raise LicenseCheckError(
                f"检测到系统时钟回拨，已锁定核心功能: {clock_res.message}",
                code="CLOCK_ROLLBACK_DETECTED",
            )

        if cache is not None and cache.last_seen_utc:
            try:
                cache_last = _parse_utc(cache.last_seen_utc)
            except Exception as exc:
                raise LicenseCheckError(
                    "本地授权缓存时钟记录损坏", code="CACHE_CORRUPTED"
                ) from exc
            if now_dt < cache_last - timedelta(seconds=self.clock_tolerance_seconds):
                raise LicenseCheckError(
                    "检测到系统时钟回拨（低于本地缓存记录），已锁定核心功能",
                    code="CLOCK_ROLLBACK_DETECTED",
                )
            if now_dt > cache_last:
                self.db.update_license_last_seen(_format_utc(now_dt))

        return clock_res.last_seen_utc

    def verify_and_store_credential(
        self,
        credential: dict[str, Any],
        *,
        now_utc: datetime | None = None,
    ) -> LicenseCheckResult:
        """Verify an online/received credential, check clock state, and persist locally."""
        with self._lock:
            now_dt = self._now_utc(now_utc)
            try:
                payload, server_time, offline_grace_until, expires_at, _ = (
                    self._verify_credential_structure_and_sig(credential)
                )
                existing = self.db.get_license_cache()
                if (
                    existing is not None
                    and existing.license_id == str(payload["license_id"])
                    and int(payload["license_version"]) < existing.license_version
                ):
                    raise LicenseCheckError(
                        "拒绝旧版本授权凭证回滚",
                        code="LICENSE_VERSION_ROLLBACK",
                    )

                if expires_at is not None and now_dt > expires_at:
                    raise LicenseCheckError("授权已过期", code="LICENSE_EXPIRED")
                if now_dt > offline_grace_until:
                    raise LicenseCheckError(
                        "授权离线宽限期已过期，请联网刷新", code="OFFLINE_GRACE_EXPIRED"
                    )

                last_seen_str = self._check_and_advance_monotonic_clock(now_dt, existing)
                if load_clock_state(path=self.clock_state_path) is None:
                    save_clock_state(now_dt, path=self.clock_state_path)
                    last_seen_str = _format_utc(now_dt)

                canonical_cred_json = json.dumps(
                    credential, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                )
                now_str = _format_utc(now_dt)
                cache = LocalLicenseCache(
                    license_id=str(payload["license_id"]),
                    device_id=self.identity.device_id,
                    license_type=str(payload.get("license_type", "unknown")),
                    credential_json=canonical_cred_json,
                    last_verified_server_at=_format_utc(server_time),
                    last_seen_utc=last_seen_str,
                    offline_grace_until=_format_utc(offline_grace_until),
                    expires_at=_format_utc(expires_at) if expires_at is not None else None,
                    license_version=int(payload["license_version"]),
                    updated_at=now_str,
                )
                self.db.save_license_cache(cache)
                self._revoked_state = None
            except LicenseCheckError as exc:
                self._trigger_stop_callbacks(exc.code, str(exc))
                raise

            return LicenseCheckResult(
                allowed=True,
                code="LICENSE_VALID",
                message="授权验证通过",
                license_id=cache.license_id,
                license_type=cache.license_type,
                expires_at=cache.expires_at,
                offline_grace_until=cache.offline_grace_until,
                offline_mode=False,
                checked_at=_format_utc(now_dt),
            )

    def invalidate(self, code: str, message: str, *, clear_cache: bool = True) -> None:
        """Immediately lock gate, optionally clear local cache, and notify stop callbacks."""
        with self._lock:
            self._revoked_state = (code, message)
            if clear_cache:
                self.db.clear_license_cache()
        self._trigger_stop_callbacks(code, message)

    def current_license_id(self) -> str | None:
        with self._lock:
            cache = self.db.get_license_cache()
            return cache.license_id if cache is not None else None

    def _evaluate_validity(
        self,
        *,
        now_utc: datetime | None = None,
        trigger_callbacks: bool = True,
    ) -> LicenseCheckResult:
        with self._lock:
            now_dt = self._now_utc(now_utc)
            if self._revoked_state is not None:
                code, msg = self._revoked_state
                if trigger_callbacks:
                    self._trigger_stop_callbacks(code, msg)
                raise LicenseCheckError(msg, code=code)

            cache = self.db.get_license_cache()
            if cache is None:
                msg = "软件尚未激活，请先输入有效激活码完成绑定"
                if trigger_callbacks:
                    self._trigger_stop_callbacks("UNLICENSED", msg)
                raise LicenseCheckError(msg, code="UNLICENSED")

            try:
                credential = json.loads(cache.credential_json)
                payload, server_time, offline_grace_until, expires_at, _ = (
                    self._verify_credential_structure_and_sig(credential)
                )
                self._check_and_advance_monotonic_clock(now_dt, cache)

                if expires_at is not None and now_dt > expires_at:
                    raise LicenseCheckError("授权已过期，核心功能已安全停止", code="LICENSE_EXPIRED")

                if now_dt > offline_grace_until:
                    raise LicenseCheckError(
                        "已超过 24 小时离线宽限期，请联网验证授权",
                        code="OFFLINE_GRACE_EXPIRED",
                    )

                offline_mode = (now_dt - server_time) > timedelta(minutes=20)
                return LicenseCheckResult(
                    allowed=True,
                    code="LICENSE_VALID",
                    message="授权有效（离线宽限中）" if offline_mode else "授权有效",
                    license_id=str(payload["license_id"]),
                    license_type=str(payload.get("license_type", cache.license_type)),
                    expires_at=_format_utc(expires_at) if expires_at is not None else None,
                    offline_grace_until=_format_utc(offline_grace_until),
                    offline_mode=offline_mode,
                    checked_at=_format_utc(now_dt),
                )
            except LicenseCheckError as exc:
                if trigger_callbacks:
                    self._trigger_stop_callbacks(exc.code, str(exc))
                raise
            except Exception as exc:
                err = LicenseCheckError(f"本地授权缓存损坏: {exc}", code="CACHE_CORRUPTED")
                if trigger_callbacks:
                    self._trigger_stop_callbacks(err.code, str(err))
                raise err from exc

    def require_valid(self, *, now_utc: datetime | None = None) -> LicenseCheckResult:
        return self._evaluate_validity(now_utc=now_utc, trigger_callbacks=True)

    def is_valid(self) -> bool:
        try:
            self._evaluate_validity(trigger_callbacks=False)
            return True
        except LicenseCheckError:
            return False

    def status_summary(self) -> dict[str, Any]:
        try:
            res = self._evaluate_validity(trigger_callbacks=False)
            return {
                "valid": True,
                "code": res.code,
                "message": res.message,
                "license_id": res.license_id,
                "license_type": res.license_type,
                "expires_at": res.expires_at,
                "offline_grace_until": res.offline_grace_until,
                "offline_mode": res.offline_mode,
                "checked_at": res.checked_at,
            }
        except LicenseCheckError as exc:
            return {
                "valid": False,
                "code": exc.code,
                "message": str(exc),
                "offline_mode": False,
                "checked_at": _format_utc(self._now_utc()),
            }


class LicensePoller:
    """Background 15-minute online heartbeat polling service."""

    def __init__(
        self,
        client: LicensingClient,
        gate: SignedLicenseGate,
        *,
        interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
        app_version: str = __version__,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be > 0")
        self.client = client
        self.gate = gate
        self.interval_seconds = float(interval_seconds)
        self.app_version = app_version
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="tankpilot-license-poller",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        with self._lock:
            self._stop_event.set()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
        with self._lock:
            if self._thread is thread and not thread.is_alive():
                self._thread = None

    def poll_once(self) -> LicenseCheckResult | None:
        from tankpilot.licensing.client import LicensingApiError

        license_id = self.gate.current_license_id()
        if not license_id:
            return None

        try:
            credential = self.client.heartbeat(
                license_id, app_version=self.app_version
            )
            return self.gate.verify_and_store_credential(credential)
        except LicensingApiError as exc:
            if exc.status_code == 403 or exc.code in REMOTE_REVOCATION_CODES:
                logger.warning("License rejected by server heartbeat: %s", exc.code)
                self.gate.invalidate(exc.code, exc.message)
                return None
            logger.warning(
                "License heartbeat API error (status=%s code=%s); keeping offline grace",
                exc.status_code,
                exc.code,
            )
            return None
        except LicenseCheckError as exc:
            logger.warning("Server returned invalid credential on heartbeat: %s", exc.code)
            self.gate.invalidate(exc.code, str(exc))
            return None
        except httpx.HTTPError as exc:
            logger.warning("License heartbeat network failure (%s); using offline grace", exc)
            return None

    def _run_loop(self) -> None:
        while not self._stop_event.wait(self.interval_seconds):
            self.poll_once()


__all__ = [
    "DEFAULT_CLOCK_TOLERANCE_SECONDS",
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "LicensePoller",
    "MAX_OFFLINE_GRACE_HOURS",
    "REMOTE_REVOCATION_CODES",
    "SignedLicenseGate",
]
