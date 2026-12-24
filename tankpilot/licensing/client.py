"""HTTPS client for TankPilot licensing, terms, and update manifest endpoints."""

from __future__ import annotations

import email.utils
import json
import logging
import os
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import httpx

from tankpilot import __version__
from tankpilot.core.crypto import canonical_json_bytes
from tankpilot.core.db import TankPilotDB
from tankpilot.licensing.device_identity import DeviceIdentity

if TYPE_CHECKING:
    from tankpilot.licensing.verifier import SignedLicenseGate

logger = logging.getLogger(__name__)

_LOCALHOST_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class InsecureTransportError(ValueError):
    """Raised when a non-HTTPS URL is used without explicit localhost test allowance."""


class LicensingApiError(RuntimeError):
    """Raised when the licensing backend returns a non-2xx API error response."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(f"[{status_code}] {code}: {message}")
        self.status_code = status_code
        self.code = code
        self.message = message


def is_localhost_http_allowed(override: bool | None = None) -> bool:
    if override is not None:
        return bool(override)
    return os.environ.get("TANKPILOT_ALLOW_LOCALHOST_HTTP", "0").strip() == "1"


def validate_endpoint_url(
    url: str,
    *,
    allow_localhost_http: bool | None = None,
) -> str:
    """Enforce HTTPS for all endpoints; allow http://127.0.0.1|localhost only in test mode."""
    cleaned = url.strip() if isinstance(url, str) else ""
    if not cleaned:
        raise InsecureTransportError("服务端 URL 不能为空")
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not host:
        raise InsecureTransportError(f"无效的 URL 主机名: {cleaned}")

    if scheme == "https":
        return cleaned.rstrip("/")

    if scheme == "http":
        if host in _LOCALHOST_HOSTS and is_localhost_http_allowed(allow_localhost_http):
            return cleaned.rstrip("/")
        raise InsecureTransportError(
            f"安全策略拒绝非 HTTPS 连接 ({cleaned})；仅本地测试显式设置 "
            "TANKPILOT_ALLOW_LOCALHOST_HTTP=1 时允许 localhost HTTP"
        )

    raise InsecureTransportError(f"不支持的 URL 协议: {scheme}")


def _parse_http_date_header(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


class LicensingClient:
    """HTTPS + PoP client for `/api/v1/client/*` endpoints."""

    def __init__(
        self,
        base_url: str,
        identity: DeviceIdentity,
        verifier: SignedLicenseGate | None = None,
        db: TankPilotDB | None = None,
        *,
        timeout: float = 10.0,
        allow_localhost_http: bool | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = validate_endpoint_url(
            base_url, allow_localhost_http=allow_localhost_http
        )
        self.identity = identity
        self.verifier = verifier
        self.db = db
        self.timeout = float(timeout)
        self._allow_localhost_http = allow_localhost_http
        self._http = httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> LicensingClient:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    @staticmethod
    def _raise_for_error_response(res: httpx.Response) -> None:
        if 200 <= res.status_code < 300:
            return
        code = f"HTTP_{res.status_code}"
        message = res.text[:200] if res.text else res.reason_phrase
        try:
            data = res.json()
            if isinstance(data, dict):
                code = str(data.get("code") or code)
                message = str(data.get("message") or message)
        except Exception:
            pass
        raise LicensingApiError(res.status_code, code, message)

    def activate(
        self,
        activation_code: str,
        *,
        app_version: str = __version__,
        device_label: str | None = None,
    ) -> dict[str, Any]:
        """Activate or recover a license on this device using PoP-signed request."""
        if not isinstance(activation_code, str) or not activation_code.strip():
            raise ValueError("激活码不能为空")

        body_obj = {
            "activation_code": activation_code.strip(),
            "device_fingerprint_hash": self.identity.fingerprint_hash,
            "device_label": (
                device_label.strip()[:120]
                if device_label is not None
                else self.identity.device_label
            ),
            "app_version": app_version,
        }
        raw_body = canonical_json_bytes(body_obj)
        path = "/api/v1/client/activate"
        headers = self.identity.build_pop_headers("POST", path, raw_body)

        logger.info("Sending license activation request for device %s", self.identity.device_id)
        res = self._http.post(path, content=raw_body, headers=headers)
        self._raise_for_error_response(res)

        data = res.json()
        credential = data.get("credential") if isinstance(data, dict) else None
        if not isinstance(credential, dict):
            raise LicensingApiError(502, "INVALID_RESPONSE", "服务端未返回合法授权凭证")

        if self.verifier is not None:
            self.verifier.verify_and_store_credential(credential)

        return credential

    def heartbeat(
        self,
        license_id: str | None = None,
        *,
        app_version: str = __version__,
    ) -> dict[str, Any]:
        """Send PoP-signed heartbeat for the active license and refresh credential."""
        resolved_license_id = license_id
        if not resolved_license_id and self.verifier is not None:
            resolved_license_id = self.verifier.current_license_id()
        if not resolved_license_id and self.db is not None:
            cache = self.db.get_license_cache()
            if cache is not None:
                resolved_license_id = cache.license_id
        if not resolved_license_id:
            raise ValueError("未找到已激活的 license_id，无法执行心跳校验")

        body_obj = {
            "license_id": resolved_license_id,
            "app_version": app_version,
        }
        raw_body = canonical_json_bytes(body_obj)
        path = "/api/v1/client/heartbeat"
        headers = self.identity.build_pop_headers("POST", path, raw_body)

        res = self._http.post(path, content=raw_body, headers=headers)
        self._raise_for_error_response(res)

        data = res.json()
        credential = data.get("credential") if isinstance(data, dict) else None
        if not isinstance(credential, dict):
            raise LicensingApiError(502, "INVALID_RESPONSE", "服务端心跳未返回合法授权凭证")

        if self.verifier is not None:
            self.verifier.verify_and_store_credential(credential)

        return credential

    def fetch_latest_terms_with_server_time(
        self,
        *,
        timeout: float = 3.0,
    ) -> tuple[dict[str, Any], datetime | None]:
        """Fetch latest published terms manifest along with HTTP Date header."""
        path = "/api/v1/client/terms/latest"
        res = self._http.get(path, timeout=float(timeout))
        self._raise_for_error_response(res)

        data = res.json()
        manifest = data.get("terms_manifest") if isinstance(data, dict) else None
        if not isinstance(manifest, dict):
            raise LicensingApiError(502, "INVALID_RESPONSE", "服务端未返回 terms_manifest")

        server_time = _parse_http_date_header(res.headers.get("Date"))
        return manifest, server_time

    def fetch_latest_terms(self, *, timeout: float = 3.0) -> dict[str, Any]:
        """Fetch latest published terms manifest JSON."""
        manifest, _ = self.fetch_latest_terms_with_server_time(timeout=timeout)
        return manifest

    def fetch_update_manifest(
        self,
        channel: str = "stable",
        *,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """Fetch latest published update manifest for the specified release channel."""
        cleaned_channel = channel.strip().lower()
        if cleaned_channel not in ("stable", "beta"):
            raise ValueError(f"Unsupported update channel: {channel!r}")

        path = "/api/v1/client/updates/manifest"
        res = self._http.get(
            path,
            params={"channel": cleaned_channel},
            timeout=float(timeout),
        )
        self._raise_for_error_response(res)

        data = res.json()
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("payload"), dict)
            or not isinstance(data.get("signature_b64"), str)
        ):
            raise LicensingApiError(502, "INVALID_RESPONSE", "服务端未返回合法更新清单")
        return {
            "payload": data["payload"],
            "signature_b64": data["signature_b64"],
        }


__all__ = [
    "InsecureTransportError",
    "LicensingApiError",
    "LicensingClient",
    "is_localhost_http_allowed",
    "validate_endpoint_url",
]
