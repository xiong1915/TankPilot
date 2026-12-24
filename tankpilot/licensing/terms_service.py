"""Remote signed Terms of Service fetcher, verifier, local cache, and consent logger."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from tankpilot import __version__
from tankpilot.core.crypto import load_public_keys, sha256_hex, verify_canonical_json
from tankpilot.core.db import TankPilotDB
from tankpilot.core.models import ConsentRecord, ConsentSource, TermsCache
from tankpilot.core.paths import get_bundle_root

if TYPE_CHECKING:
    from tankpilot.licensing.client import LicensingClient

logger = logging.getLogger(__name__)

DEFAULT_TERMS_TITLE = "《TankPilot 用户服务协议与全面免责声明》"
DEFAULT_TERMS_VERSION = "1.0.0-default"


class TermsVerificationError(ValueError):
    """Raised when a remote or cached terms manifest fails cryptographic or policy checks."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class TermsDocument:
    version: str
    version_code: int
    title: str
    content_text: str
    content_sha256: str
    effective_at: str
    source: ConsentSource
    published_at: str | None = None
    verified_at: str | None = None


def _parse_utc(ts: str) -> datetime:
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError("Empty UTC timestamp")
    dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TermsService:
    """Manages remote Ed25519 terms verification, SQLite caching, and local consent."""

    def __init__(
        self,
        db: TankPilotDB,
        terms_public_key_b64: str | None = None,
        *,
        client: LicensingClient | None = None,
        expected_env: str | None = None,
        default_terms_path: Path | None = None,
        clock_fn: Callable[[], datetime] | None = None,
    ) -> None:
        bundle = load_public_keys(env=expected_env)
        self.terms_public_key_b64 = (
            terms_public_key_b64 or bundle.terms_public_key_b64
        ).strip()
        if not self.terms_public_key_b64:
            raise TermsVerificationError(
                "MISSING_TERMS_PUBLIC_KEY",
                "未配置条款验签公钥 (TERMS_PUBLIC_KEY_B64)",
            )
        self.db = db
        self.client = client
        self.default_terms_path = (
            Path(default_terms_path)
            if default_terms_path is not None
            else (get_bundle_root() / "assets" / "TERMS_DEFAULT.md")
        )
        self._clock_fn = clock_fn or (lambda: datetime.now(timezone.utc))

    def _verify_manifest_payload(
        self,
        manifest: dict[str, Any],
        *,
        server_time_utc: datetime | str | None = None,
        check_rollback: bool = True,
    ) -> tuple[dict[str, Any], datetime, datetime]:
        if not isinstance(manifest, dict):
            raise TermsVerificationError("TERMS_INVALID_FORMAT", "条款清单格式无效")
        payload = manifest.get("payload")
        signature_b64 = manifest.get("signature_b64")
        if not isinstance(payload, dict) or not isinstance(signature_b64, str) or not signature_b64:
            raise TermsVerificationError("TERMS_INVALID_FORMAT", "条款清单缺少 payload 或签名")

        if not verify_canonical_json(self.terms_public_key_b64, payload, signature_b64):
            raise TermsVerificationError("TERMS_INVALID_SIGNATURE", "条款 Ed25519 签名校验失败")

        if payload.get("schema_version") != 1:
            raise TermsVerificationError("TERMS_UNSUPPORTED_SCHEMA", "不支持的条款清单版本")

        version = str(payload.get("version", "")).strip()
        version_code = payload.get("version_code")
        title = str(payload.get("title", "")).strip()
        content_text = payload.get("content_text")
        content_sha256 = str(payload.get("content_sha256", "")).strip().lower()

        if (
            not version
            or not isinstance(version_code, int)
            or version_code < 1
            or not title
            or not isinstance(content_text, str)
            or not content_text
        ):
            raise TermsVerificationError("TERMS_INVALID_FIELDS", "条款清单字段不完整")

        actual_sha256 = sha256_hex(content_text)
        if actual_sha256 != content_sha256:
            raise TermsVerificationError("TERMS_SHA256_MISMATCH", "条款正文 SHA-256 校验不匹配")

        try:
            effective_dt = _parse_utc(str(payload["effective_at"]))
            published_dt = _parse_utc(str(payload["published_at"]))
        except Exception as exc:
            raise TermsVerificationError(
                "TERMS_INVALID_TIME", f"条款时间字段无效: {exc}"
            ) from exc

        if server_time_utc is not None:
            resolved_server_dt = (
                _parse_utc(server_time_utc)
                if isinstance(server_time_utc, str)
                else server_time_utc.astimezone(timezone.utc)
            )
        else:
            resolved_server_dt = published_dt

        if effective_dt > resolved_server_dt:
            raise TermsVerificationError(
                "TERMS_NOT_EFFECTIVE_YET",
                f"条款尚未生效 (effective_at={payload['effective_at']}, server_time={_format_utc(resolved_server_dt)})",
            )

        if check_rollback:
            cached = self.db.get_terms_cache()
            if cached is not None and version_code < cached.version_code:
                raise TermsVerificationError(
                    "TERMS_VERSION_ROLLBACK",
                    f"拒绝条款版本回滚: remote={version_code} < cached={cached.version_code}",
                )

        return payload, effective_dt, published_dt

    def verify_and_cache_manifest(
        self,
        manifest: dict[str, Any],
        *,
        server_time_utc: datetime | str | None = None,
    ) -> TermsDocument:
        """Verify remote signed terms manifest, persist in SQLite cache, and return plain text."""
        payload, _effective_dt, _published_dt = self._verify_manifest_payload(
            manifest,
            server_time_utc=server_time_utc,
            check_rollback=True,
        )
        verified_at = _format_utc(self._clock_fn())
        canonical_manifest_json = json.dumps(
            manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        cache = TermsCache(
            version=str(payload["version"]).strip(),
            version_code=int(payload["version_code"]),
            title=str(payload["title"]).strip(),
            content_text=str(payload["content_text"]),
            content_sha256=str(payload["content_sha256"]).strip().lower(),
            effective_at=str(payload["effective_at"]).strip(),
            manifest_json=canonical_manifest_json,
            verified_at=verified_at,
        )
        self.db.save_terms_cache(cache)

        return TermsDocument(
            version=cache.version,
            version_code=cache.version_code,
            title=cache.title,
            content_text=cache.content_text,
            content_sha256=cache.content_sha256,
            effective_at=cache.effective_at,
            source="remote_verified",
            published_at=str(payload["published_at"]).strip(),
            verified_at=verified_at,
        )

    def load_cached_terms(self) -> TermsDocument | None:
        """Load and re-verify cached terms from local SQLite."""
        cached = self.db.get_terms_cache()
        if cached is None:
            return None
        try:
            manifest = json.loads(cached.manifest_json)
            payload, _, _ = self._verify_manifest_payload(
                manifest,
                server_time_utc=None,
                check_rollback=False,
            )
            if sha256_hex(cached.content_text) != str(payload["content_sha256"]).lower():
                raise TermsVerificationError("TERMS_SHA256_MISMATCH", "缓存正文摘要不一致")
            return TermsDocument(
                version=cached.version,
                version_code=cached.version_code,
                title=cached.title,
                content_text=cached.content_text,
                content_sha256=cached.content_sha256,
                effective_at=cached.effective_at,
                source="cached_verified",
                published_at=str(payload.get("published_at", "")),
                verified_at=cached.verified_at,
            )
        except Exception as exc:
            logger.warning("Local terms_cache failed verification and will be ignored: %s", exc)
            return None

    def load_embedded_default_terms(self) -> TermsDocument:
        """Load built-in plain-text fallback terms from assets/TERMS_DEFAULT.md."""
        if not self.default_terms_path.exists():
            raise FileNotFoundError(
                f"Embedded default terms file not found: {self.default_terms_path}"
            )
        content_text = self.default_terms_path.read_text(encoding="utf-8")
        content_sha256 = sha256_hex(content_text)
        return TermsDocument(
            version=DEFAULT_TERMS_VERSION,
            version_code=0,
            title=DEFAULT_TERMS_TITLE,
            content_text=content_text,
            content_sha256=content_sha256,
            effective_at="2026-01-01T00:00:00Z",
            source="embedded_default",
            published_at=None,
            verified_at=None,
        )

    def get_latest_terms(self, *, timeout: float = 3.0) -> TermsDocument:
        """Fetch and verify remote terms, falling back cleanly to cache then embedded default."""
        if self.client is not None:
            try:
                if hasattr(self.client, "fetch_latest_terms_with_server_time"):
                    manifest, server_dt = self.client.fetch_latest_terms_with_server_time(
                        timeout=timeout
                    )
                else:
                    manifest = self.client.fetch_latest_terms(timeout=timeout)
                    server_dt = None
                # HTTP Date header is quantized to 1-second precision (subsecond truncated).
                if server_dt is not None and server_dt.microsecond == 0:
                    server_dt = server_dt + timedelta(milliseconds=999)
                return self.verify_and_cache_manifest(
                    manifest,
                    server_time_utc=server_dt,
                )
            except Exception as exc:
                logger.warning(
                    "Remote terms fetch/verification failed (%s); falling back to local cache",
                    exc,
                )

        cached_doc = self.load_cached_terms()
        if cached_doc is not None:
            return cached_doc

        return self.load_embedded_default_terms()

    def record_user_consent(
        self,
        terms: TermsDocument,
        *,
        app_version: str = __version__,
    ) -> ConsentRecord:
        """Persist user acceptance strictly in local SQLite `consent_records` (never uploaded)."""
        return self.db.record_consent(
            terms_version=terms.version,
            terms_sha256=terms.content_sha256,
            source=terms.source,
            app_version=app_version,
        )


__all__ = [
    "DEFAULT_TERMS_TITLE",
    "DEFAULT_TERMS_VERSION",
    "TermsDocument",
    "TermsService",
    "TermsVerificationError",
]
