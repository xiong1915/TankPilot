"""DPAPI-sealed Ed25519 device identity and Proof-of-Possession (PoP) signer."""

from __future__ import annotations

import platform
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from tankpilot.core.crypto import (
    device_public_key_sha256,
    ed25519_sign_b64u,
    generate_ed25519_keypair,
    private_key_from_pkcs8_b64,
    private_key_to_pkcs8_b64u,
    public_key_from_b64u,
    public_key_to_b64u,
    sha256_hex,
)
from tankpilot.core.dpapi import (
    DeviceIdentityRecord,
    DpapiError,
    compute_device_fingerprint_hash,
    load_device_identity,
    save_device_identity,
)
from tankpilot.core.paths import get_paths


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_device_label() -> str:
    release = platform.release() or "win"
    machine = platform.machine() or "x64"
    return f"Windows-{release}-{machine}"[:120]


class DeviceIdentityCorruptedError(RuntimeError):
    """Raised when device.dpapi cannot be decrypted or fails integrity validation."""


@dataclass(frozen=True)
class DeviceIdentity:
    """Device-bound Ed25519 identity sealed with Windows DPAPI."""

    device_id: str
    private_key: Ed25519PrivateKey
    public_key: Ed25519PublicKey
    public_key_b64u: str
    public_key_sha256: str
    fingerprint_hash: str
    device_label: str
    created_at: str
    storage_path: Path

    @classmethod
    def load_or_create(
        cls,
        path: Path | None = None,
        *,
        device_label: str | None = None,
        fingerprint_hash: str | None = None,
    ) -> DeviceIdentity:
        """Load DPAPI-sealed device identity or generate a new one if absent.

        If `device.dpapi` exists but cannot be decrypted (e.g., copied from
        another Windows user/machine or tampered), raises
        `DeviceIdentityCorruptedError` and never falls back to unencrypted keys.
        """
        target = Path(path) if path is not None else get_paths().device_dpapi_file
        resolved_fp = fingerprint_hash or compute_device_fingerprint_hash()
        resolved_label = (
            device_label.strip()[:120]
            if device_label is not None
            else _default_device_label()
        )

        if target.exists():
            try:
                record = load_device_identity(path=target)
            except DpapiError as exc:
                raise DeviceIdentityCorruptedError(
                    "设备身份密钥解密失败（可能被篡改或从其他用户/机器复制），拒绝加载"
                ) from exc
            if record is None or not record.device_id.strip():
                raise DeviceIdentityCorruptedError("设备身份记录为空或缺失 device_id")

            try:
                priv = private_key_from_pkcs8_b64(record.private_pkcs8_b64u)
                pub = public_key_from_b64u(record.public_raw_b64u)
                derived_pub_b64u = public_key_to_b64u(priv.public_key())
                if derived_pub_b64u != record.public_raw_b64u:
                    raise ValueError("Ed25519 private/public keypair mismatch")
            except Exception as exc:
                raise DeviceIdentityCorruptedError(
                    f"设备身份密钥格式损坏: {exc}"
                ) from exc

            return cls(
                device_id=record.device_id.strip(),
                private_key=priv,
                public_key=pub,
                public_key_b64u=derived_pub_b64u,
                public_key_sha256=device_public_key_sha256(pub),
                fingerprint_hash=resolved_fp,
                device_label=resolved_label,
                created_at=record.created_at,
                storage_path=target,
            )

        priv, pub = generate_ed25519_keypair()
        pub_b64u = public_key_to_b64u(pub)
        priv_b64u = private_key_to_pkcs8_b64u(priv)
        device_id = str(uuid.uuid4())
        created_at = _utc_now_iso()

        record = DeviceIdentityRecord(
            device_id=device_id,
            private_pkcs8_b64u=priv_b64u,
            public_raw_b64u=pub_b64u,
            created_at=created_at,
        )
        save_device_identity(record, path=target)

        return cls(
            device_id=device_id,
            private_key=priv,
            public_key=pub,
            public_key_b64u=pub_b64u,
            public_key_sha256=device_public_key_sha256(pub),
            fingerprint_hash=resolved_fp,
            device_label=resolved_label,
            created_at=created_at,
            storage_path=target,
        )

    def build_pop_headers(
        self,
        method: str,
        path: str,
        raw_body: bytes | str = b"",
        *,
        timestamp: int | None = None,
        nonce: str | None = None,
        content_type: str | None = "application/json",
    ) -> dict[str, str]:
        """Construct Device Proof-of-Possession headers in Base64url no-pad format."""
        ts = str(int(time.time()) if timestamp is None else int(timestamp))
        nonce_val = nonce if nonce is not None else secrets.token_hex(16)
        body_bytes = (
            raw_body.encode("utf-8")
            if isinstance(raw_body, str)
            else bytes(raw_body)
        )
        body_hash_hex = sha256_hex(body_bytes)
        parsed_path = urlparse(path).path or "/"
        if not parsed_path.startswith("/"):
            parsed_path = f"/{parsed_path}"

        canonical = (
            f"{method.upper()}\n{parsed_path}\n{ts}\n{nonce_val}\n{body_hash_hex}"
        ).encode("utf-8")
        signature_b64u = ed25519_sign_b64u(self.private_key, canonical)

        headers = {
            "X-Device-Id": self.device_id,
            "X-Device-Public-Key": self.public_key_b64u,
            "X-Device-Timestamp": ts,
            "X-Device-Nonce": nonce_val,
            "X-Device-Signature": signature_b64u,
        }
        if content_type is not None:
            headers["Content-Type"] = content_type
        return headers


__all__ = ["DeviceIdentity", "DeviceIdentityCorruptedError"]
