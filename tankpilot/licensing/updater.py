"""Ed25519-verified software update manager and staged zip installer."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from tankpilot import VERSION_CODE, __version__
from tankpilot.core.crypto import load_public_keys, verify_canonical_json
from tankpilot.core.paths import get_paths
from tankpilot.licensing.client import InsecureTransportError, validate_endpoint_url

logger = logging.getLogger(__name__)

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")


class UpdateError(RuntimeError):
    """Base error for software update verification and staging."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class UpdateVerificationError(UpdateError):
    """Raised when an update manifest fails signature, channel, URL, or version checks."""


class UpdateIntegrityError(UpdateError):
    """Raised when downloaded package fails size_bytes, SHA-256, or zip safety checks."""


class UpdateConsentRequiredError(UpdateError):
    """Raised if attempting to apply an update without explicit user confirmation."""


@dataclass(frozen=True)
class UpdateManifest:
    schema_version: int
    channel: str
    version: str
    version_code: int
    min_supported_version_code: int
    download_url: str
    sha256: str
    size_bytes: int
    changelog_md: str
    published_at: str
    raw_manifest: dict[str, Any]


@dataclass(frozen=True)
class StagedUpdate:
    manifest: UpdateManifest
    zip_path: Path
    staged_app_dir: Path
    staging_root: Path


def _sanitize_version_dirname(version: str) -> str:
    cleaned = version.strip()
    if not cleaned or not _SAFE_VERSION_RE.match(cleaned) or ".." in cleaned:
        raise UpdateVerificationError("UPDATE_INVALID_VERSION", f"非法版本号: {version!r}")
    return cleaned


def _safe_extract_zip(zip_path: Path, target_dir: Path) -> None:
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    resolved_target = target_dir.resolve()

    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            member_path = Path(member.filename)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise UpdateIntegrityError(
                    "UPDATE_ZIP_TRAVERSAL",
                    f"更新包包含非法路径条目: {member.filename}",
                )
            dest_path = (resolved_target / member_path).resolve()
            try:
                dest_path.relative_to(resolved_target)
            except ValueError as exc:
                raise UpdateIntegrityError(
                    "UPDATE_ZIP_TRAVERSAL",
                    f"更新包路径越界: {member.filename}",
                ) from exc

            if member.is_dir():
                dest_path.mkdir(parents=True, exist_ok=True)
            else:
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src, dest_path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)


class UpdateManager:
    """Verifies independent Ed25519 update manifests, downloads, verifies SHA-256, and stages updates."""

    def __init__(
        self,
        update_public_key_b64: str | None = None,
        *,
        current_version_code: int = VERSION_CODE,
        current_version: str = __version__,
        channel: str = "stable",
        expected_env: str | None = None,
        updates_dir: Path | None = None,
        allow_localhost_http: bool | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        bundle = load_public_keys(env=expected_env)
        self.update_public_key_b64 = (
            update_public_key_b64 or bundle.update_public_key_b64
        ).strip()
        if not self.update_public_key_b64:
            raise UpdateVerificationError(
                "MISSING_UPDATE_PUBLIC_KEY",
                "未配置更新验签公钥 (UPDATE_PUBLIC_KEY_B64)",
            )

        cleaned_channel = channel.strip().lower()
        if cleaned_channel not in ("stable", "beta"):
            raise ValueError(f"Unsupported update channel: {channel!r}")
        self.channel = cleaned_channel
        self.current_version_code = int(current_version_code)
        self.current_version = str(current_version)
        self.updates_dir = Path(updates_dir) if updates_dir is not None else get_paths().updates_dir
        self.staging_dir = self.updates_dir / "staging"
        self._allow_localhost_http = allow_localhost_http
        self._transport = transport

    def verify_manifest(self, manifest: dict[str, Any]) -> UpdateManifest:
        """Verify Ed25519 signature (independent update key), channel, HTTPS URL, and anti-downgrade."""
        if not isinstance(manifest, dict):
            raise UpdateVerificationError("UPDATE_INVALID_MANIFEST", "更新清单格式无效")
        payload = manifest.get("payload")
        signature_b64 = manifest.get("signature_b64")
        if not isinstance(payload, dict) or not isinstance(signature_b64, str) or not signature_b64:
            raise UpdateVerificationError("UPDATE_INVALID_MANIFEST", "更新清单缺少 payload 或签名")

        if not verify_canonical_json(self.update_public_key_b64, payload, signature_b64):
            raise UpdateVerificationError(
                "UPDATE_INVALID_SIGNATURE",
                "更新清单 Ed25519 签名验证失败（或使用了非更新专用密钥）",
            )

        if payload.get("schema_version") != 1:
            raise UpdateVerificationError("UPDATE_UNSUPPORTED_SCHEMA", "不支持的更新清单版本")

        channel = str(payload.get("channel", "")).strip().lower()
        if channel != self.channel:
            raise UpdateVerificationError(
                "UPDATE_CHANNEL_MISMATCH",
                f"更新渠道不匹配: expected={self.channel}, got={channel}",
            )

        version = _sanitize_version_dirname(str(payload.get("version", "")))
        version_code = payload.get("version_code")
        min_supported = payload.get("min_supported_version_code", 1)
        if not isinstance(version_code, int) or version_code < 1:
            raise UpdateVerificationError("UPDATE_INVALID_VERSION", "version_code 必须为正整数")
        if not isinstance(min_supported, int) or min_supported < 1:
            raise UpdateVerificationError(
                "UPDATE_INVALID_MIN_SUPPORTED",
                "min_supported_version_code 无效",
            )

        if version_code < self.current_version_code:
            raise UpdateVerificationError(
                "UPDATE_DOWNGRADE_REJECTED",
                f"拒绝版本降级: remote={version_code} < current={self.current_version_code}",
            )

        if self.current_version_code < min_supported:
            raise UpdateVerificationError(
                "UPDATE_VERSION_UNSUPPORTED",
                f"当前版本 ({self.current_version_code}) 低于最低支持版本 ({min_supported})，需手动下载完整包",
            )

        raw_url = str(payload.get("download_url", "")).strip()
        try:
            validated_url = validate_endpoint_url(
                raw_url, allow_localhost_http=self._allow_localhost_http
            )
        except InsecureTransportError as exc:
            raise UpdateVerificationError("UPDATE_INSECURE_URL", str(exc)) from exc

        sha256_val = str(payload.get("sha256", "")).strip().lower()
        if not _HEX64_RE.match(sha256_val):
            raise UpdateVerificationError("UPDATE_INVALID_SHA256", "更新包 sha256 格式无效")

        size_bytes = payload.get("size_bytes")
        if not isinstance(size_bytes, int) or size_bytes <= 0:
            raise UpdateVerificationError("UPDATE_INVALID_SIZE", "更新包 size_bytes 无效")

        return UpdateManifest(
            schema_version=1,
            channel=channel,
            version=version,
            version_code=version_code,
            min_supported_version_code=min_supported,
            download_url=validated_url,
            sha256=sha256_val,
            size_bytes=size_bytes,
            changelog_md=str(payload.get("changelog_md", "")),
            published_at=str(payload.get("published_at", "")),
            raw_manifest=manifest,
        )

    def has_update(self, manifest: UpdateManifest | dict[str, Any]) -> bool:
        verified = (
            manifest
            if isinstance(manifest, UpdateManifest)
            else self.verify_manifest(manifest)
        )
        return verified.version_code > self.current_version_code

    def download_and_stage(
        self,
        manifest: UpdateManifest | dict[str, Any],
        *,
        timeout: float = 60.0,
    ) -> StagedUpdate:
        """Download update zip, verify exact size_bytes + SHA-256 BEFORE extracting, then extract."""
        verified = (
            manifest
            if isinstance(manifest, UpdateManifest)
            else self.verify_manifest(manifest)
        )
        if verified.version_code <= self.current_version_code:
            raise UpdateVerificationError(
                "UPDATE_NOT_NEWER",
                f"远端版本 ({verified.version_code}) 不高于当前版本 ({self.current_version_code})",
            )

        version_staging = self.staging_dir / verified.version
        version_staging.mkdir(parents=True, exist_ok=True)
        zip_path = version_staging / f"TankPilot-{verified.version}.zip"
        tmp_zip = version_staging / f".TankPilot-{verified.version}.zip.part"
        app_extract_dir = version_staging / "app"

        target_url = verified.download_url
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            transport=self._transport,
        ) as client:
            for _hop in range(5):
                validate_endpoint_url(
                    target_url, allow_localhost_http=self._allow_localhost_http
                )
                with client.stream("GET", target_url) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("Location", "").strip()
                        if not loc:
                            raise UpdateIntegrityError(
                                "UPDATE_DOWNLOAD_FAILED",
                                "更新下载重定向缺少 Location",
                            )
                        target_url = str(resp.url.join(loc))
                        continue
                    if resp.status_code != 200:
                        raise UpdateIntegrityError(
                            "UPDATE_DOWNLOAD_FAILED",
                            f"更新包下载失败: HTTP {resp.status_code}",
                        )

                    hasher = hashlib.sha256()
                    total_bytes = 0
                    with tmp_zip.open("wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            total_bytes += len(chunk)
                            if total_bytes > verified.size_bytes:
                                raise UpdateIntegrityError(
                                    "UPDATE_SIZE_MISMATCH",
                                    f"下载大小超过清单声明 ({verified.size_bytes} bytes)",
                                )
                            hasher.update(chunk)
                            fh.write(chunk)
                    break
            else:
                raise UpdateIntegrityError("UPDATE_DOWNLOAD_FAILED", "更新下载重定向次数过多")

        actual_sha256 = hasher.hexdigest().lower()
        if total_bytes != verified.size_bytes:
            tmp_zip.unlink(missing_ok=True)
            raise UpdateIntegrityError(
                "UPDATE_SIZE_MISMATCH",
                f"更新包大小不匹配: expected={verified.size_bytes}, actual={total_bytes}",
            )
        if actual_sha256 != verified.sha256:
            tmp_zip.unlink(missing_ok=True)
            raise UpdateIntegrityError(
                "UPDATE_SHA256_MISMATCH",
                f"更新包 SHA-256 校验失败: expected={verified.sha256}, actual={actual_sha256}",
            )

        os.replace(tmp_zip, zip_path)

        # Extract ONLY after exact size + SHA-256 verification passed
        _safe_extract_zip(zip_path, app_extract_dir)

        entries = list(app_extract_dir.iterdir())
        staged_app_dir = app_extract_dir
        if len(entries) == 1 and entries[0].is_dir():
            staged_app_dir = entries[0]

        return StagedUpdate(
            manifest=verified,
            zip_path=zip_path,
            staged_app_dir=staged_app_dir,
            staging_root=version_staging,
        )

    def apply_staged_update(
        self,
        staged: StagedUpdate,
        *,
        install_dir: Path,
        target_exe: Path,
        user_confirmed: bool,
        parent_pid: int | None = None,
        health_timeout_seconds: float = 15.0,
        helper_script: Path | None = None,
    ) -> subprocess.Popen[bytes]:
        """Spawn detached windowless update_helper ONLY after explicit user confirmation."""
        if not user_confirmed:
            raise UpdateConsentRequiredError(
                "UPDATE_CONSENT_REQUIRED",
                "必须由用户明确确认后才能启动自动更新换包流程",
            )
        if not staged.staged_app_dir.exists():
            raise UpdateIntegrityError(
                "UPDATE_STAGING_MISSING",
                f"待应用更新目录不存在: {staged.staged_app_dir}",
            )

        resolved_install = Path(install_dir).resolve()
        resolved_backup = resolved_install.parent / f"backup_{_sanitize_version_dirname(self.current_version)}"
        self.updates_dir.mkdir(parents=True, exist_ok=True)
        health_file = self.updates_dir / f"health_{staged.manifest.version}.ok"
        log_file = self.updates_dir / "update_helper.log"

        common_args = [
            "--parent-pid",
            str(os.getpid() if parent_pid is None else int(parent_pid)),
            "--install-dir",
            str(resolved_install),
            "--staged-dir",
            str(staged.staged_app_dir.resolve()),
            "--backup-dir",
            str(resolved_backup),
            "--target-exe",
            str(Path(target_exe).resolve()),
            "--new-version",
            staged.manifest.version,
            "--health-file",
            str(health_file),
            "--health-timeout",
            str(float(health_timeout_seconds)),
            "--log-file",
            str(log_file),
        ]

        if helper_script is None and getattr(sys, "frozen", False):
            candidates = [
                Path(sys.executable).resolve().parent / "TankPilotUpdateHelper.exe",
            ]
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                candidates.append(Path(meipass).resolve() / "TankPilotUpdateHelper.exe")

            bundled_helper = next((p for p in candidates if p.exists() and p.is_file()), None)
            if bundled_helper is None:
                raise UpdateIntegrityError(
                    "UPDATE_HELPER_MISSING",
                    "未找到独立更新换包程序 TankPilotUpdateHelper.exe",
                )

            copied_helper_exe = self.updates_dir / "TankPilotUpdateHelper.exe"
            shutil.copy2(bundled_helper, copied_helper_exe)
            cmd = [str(copied_helper_exe), *common_args]
        else:
            helper_path = (
                Path(helper_script).resolve()
                if helper_script is not None
                else (Path(__file__).resolve().parent / "update_helper.py")
            )
            cmd = [sys.executable, str(helper_path), *common_args]

        creationflags = 0
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "DETACHED_PROCESS", 0
            )

        logger.info(
            "Spawning detached update_helper for version %s",
            staged.manifest.version,
        )
        return subprocess.Popen(
            cmd,
            cwd=str(self.updates_dir),
            creationflags=creationflags,
            close_fds=True,
        )


__all__ = [
    "StagedUpdate",
    "UpdateConsentRequiredError",
    "UpdateError",
    "UpdateIntegrityError",
    "UpdateManager",
    "UpdateVerificationError",
]
