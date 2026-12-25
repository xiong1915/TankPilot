"""Cryptographic primitives for TankPilot using standard `cryptography` only.

Conventions (aligned with Cloudflare Workers WebCrypto):
- Raw Ed25519 public keys (32B) and signatures (64B) use Base64url without padding.
- Ed25519 private keys use PKCS#8 DER Base64url/Base64.
- Canonical JSON uses sorted keys, compact separators, and UTF-8 encoding.
- Activation codes use 128-bit CSPRNG entropy encoded in Crockford Base32 with
  a 2-character (10-bit) integrity checksum: TP-XXXXX-XXXXX-XXXXX-XXXXX-XXXXX-XXX.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from tankpilot.core.paths import get_bundle_root

CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CROCKFORD_MAP = {ch: idx for idx, ch in enumerate(CROCKFORD_ALPHABET)}
_CROCKFORD_ALIASES = {"I": "1", "L": "1", "O": "0"}
_CODE_CHECKSUM_PREFIX = "TP-CODE-V1:"


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    if not isinstance(text, str) or not text:
        raise ValueError("Base64url input must be a non-empty string")
    cleaned = text.strip()
    padding = "=" * (-len(cleaned) % 4)
    try:
        return base64.urlsafe_b64decode((cleaned + padding).encode("ascii"))
    except Exception as exc:
        raise ValueError(f"Invalid base64url encoding: {exc}") from exc


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_json_bytes(obj: Any) -> bytes:
    return canonical_json(obj).encode("utf-8")


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def hmac_sha256_hex(key: bytes | str, data: bytes | str) -> str:
    raw_key = key.encode("utf-8") if isinstance(key, str) else key
    raw_data = data.encode("utf-8") if isinstance(data, str) else data
    return hmac.new(raw_key, raw_data, hashlib.sha256).hexdigest()


def generate_ed25519_keypair() -> tuple[Ed25519PrivateKey, Ed25519PublicKey]:
    priv = Ed25519PrivateKey.generate()
    return priv, priv.public_key()


def public_key_to_raw(public_key: Ed25519PublicKey) -> bytes:
    return public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def public_key_to_b64u(public_key: Ed25519PublicKey) -> str:
    return b64url_encode(public_key_to_raw(public_key))


def public_key_from_b64u(b64u_key: str) -> Ed25519PublicKey:
    raw = b64url_decode(b64u_key)
    if len(raw) != 32:
        raise ValueError(f"Ed25519 raw public key must be 32 bytes, got {len(raw)}")
    return Ed25519PublicKey.from_public_bytes(raw)


def private_key_to_pkcs8_der(private_key: Ed25519PrivateKey) -> bytes:
    return private_key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def private_key_to_pkcs8_b64u(private_key: Ed25519PrivateKey) -> str:
    return b64url_encode(private_key_to_pkcs8_der(private_key))


def private_key_to_pkcs8_b64(private_key: Ed25519PrivateKey) -> str:
    return base64.b64encode(private_key_to_pkcs8_der(private_key)).decode("ascii")


def private_key_from_pkcs8_b64(encoded: str) -> Ed25519PrivateKey:
    """Load Ed25519 private key from PKCS#8 DER Base64 or Base64url string."""
    cleaned = encoded.strip()
    if "-" in cleaned or "_" in cleaned or (len(cleaned) % 4 != 0):
        der = b64url_decode(cleaned)
    else:
        try:
            der = base64.b64decode(cleaned.encode("ascii"), validate=True)
        except Exception:
            der = b64url_decode(cleaned)
    loaded = serialization.load_der_private_key(der, password=None)
    if not isinstance(loaded, Ed25519PrivateKey):
        raise TypeError("PKCS#8 key is not an Ed25519 private key")
    return loaded


def device_public_key_sha256(public_key: Ed25519PublicKey | bytes | str) -> str:
    if isinstance(public_key, Ed25519PublicKey):
        raw = public_key_to_raw(public_key)
    elif isinstance(public_key, str):
        raw = b64url_decode(public_key)
    elif isinstance(public_key, (bytes, bytearray)):
        raw = bytes(public_key)
    else:
        raise TypeError(f"Unsupported public key type: {type(public_key)!r}")
    if len(raw) != 32:
        raise ValueError(f"Ed25519 raw public key must be 32 bytes, got {len(raw)}")
    return sha256_hex(raw)


def ed25519_sign(private_key: Ed25519PrivateKey, message: bytes) -> bytes:
    return private_key.sign(message)


def ed25519_sign_b64u(private_key: Ed25519PrivateKey, message: bytes) -> str:
    return b64url_encode(ed25519_sign(private_key, message))


def ed25519_verify(
    public_key: Ed25519PublicKey, message: bytes, signature: bytes
) -> bool:
    if len(signature) != 64:
        return False
    try:
        public_key.verify(signature, message)
        return True
    except InvalidSignature:
        return False


def ed25519_verify_b64u(
    public_key_b64u: str | Ed25519PublicKey, message: bytes, signature_b64u: str
) -> bool:
    try:
        pub = (
            public_key_b64u
            if isinstance(public_key_b64u, Ed25519PublicKey)
            else public_key_from_b64u(public_key_b64u)
        )
        sig = b64url_decode(signature_b64u)
    except (ValueError, TypeError):
        return False
    return ed25519_verify(pub, message, sig)


def sign_canonical_json(private_key: Ed25519PrivateKey, payload: Any) -> str:
    return ed25519_sign_b64u(private_key, canonical_json_bytes(payload))


def verify_canonical_json(
    public_key_b64u: str | Ed25519PublicKey, payload: Any, signature_b64u: str
) -> bool:
    return ed25519_verify_b64u(public_key_b64u, canonical_json_bytes(payload), signature_b64u)


def _activation_code_checksum(body26: str) -> str:
    """Compute 2-char Crockford checksum matching backend/src/crypto.ts."""
    digest = hashlib.sha256(f"{_CODE_CHECKSUM_PREFIX}{body26}".encode("ascii")).digest()
    chk_10bit = ((digest[0] << 8) | digest[1]) & 0x3FF
    return CROCKFORD_ALPHABET[(chk_10bit >> 5) & 0x1F] + CROCKFORD_ALPHABET[chk_10bit & 0x1F]


def encode_activation_code_from_bytes(raw16: bytes) -> str:
    if len(raw16) != 16:
        raise ValueError(f"Activation code entropy must be 16 bytes, got {len(raw16)}")
    val_130 = int.from_bytes(raw16, "big") << 2
    body26 = "".join(
        CROCKFORD_ALPHABET[(val_130 >> (i * 5)) & 0x1F] for i in range(25, -1, -1)
    )
    body = body26 + _activation_code_checksum(body26)
    return (
        f"TP-{body[0:5]}-{body[5:10]}-{body[10:15]}-"
        f"{body[15:20]}-{body[20:25]}-{body[25:28]}"
    )


def generate_activation_code() -> str:
    """Generate a 128-bit CSPRNG Crockford Base32 activation code."""
    return encode_activation_code_from_bytes(secrets.token_bytes(16))


def canonicalize_activation_code(code: str) -> str:
    """Normalize and verify Crockford Base32 activation code + 2-char checksum."""
    if not isinstance(code, str):
        raise ValueError("Activation code must be a string")
    stripped = code.strip().upper().replace("-", "").replace(" ", "")
    if not stripped.startswith("TP"):
        raise ValueError("Activation code must start with TP")
    stripped = stripped[2:]
    normalized = "".join(_CROCKFORD_ALIASES.get(ch, ch) for ch in stripped)
    if len(normalized) != 28:
        raise ValueError("Activation code must contain 28 Crockford Base32 characters")
    if any(ch not in _CROCKFORD_MAP for ch in normalized):
        raise ValueError("Activation code contains invalid characters")

    data_part = normalized[:26]
    given_checksum = normalized[26:28]

    val_130 = 0
    for ch in data_part:
        val_130 = (val_130 << 5) | _CROCKFORD_MAP[ch]
    if (val_130 & 0x3) != 0:
        raise ValueError("Activation code padding bits are invalid")

    expected_checksum = _activation_code_checksum(data_part)
    if not hmac.compare_digest(given_checksum, expected_checksum):
        raise ValueError("Activation code checksum mismatch")

    return (
        f"TP-{normalized[0:5]}-{normalized[5:10]}-{normalized[10:15]}-"
        f"{normalized[15:20]}-{normalized[20:25]}-{normalized[25:28]}"
    )


def is_valid_activation_code(code: str) -> bool:
    try:
        canonicalize_activation_code(code)
        return True
    except ValueError:
        return False


@dataclass(frozen=True)
class PublicKeyBundle:
    env: str
    license_public_key_b64: str
    update_public_key_b64: str
    terms_public_key_b64: str


def _find_bundled_prod_public_keys_file() -> Path | None:
    """Locate bundled public-only production keys JSON (never loads dev or private keys)."""
    bundle_root = get_bundle_root()
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / "public_keys_prod.json")
        candidates.append(
            Path(sys.executable).resolve().parent / "assets" / "public_keys_prod.json"
        )
    candidates.append(bundle_root / "assets" / "public_keys_prod.json")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def resolve_runtime_env(env: str | None = None) -> str:
    """Resolve active runtime environment ('prod' or 'dev').

    Explicit `env` argument and `TANKPILOT_ENV` env var always take precedence.
    Frozen builds bundled with `assets/public_keys_prod.json` default to 'prod';
    source checkouts and dev builds default to 'dev'.
    """
    explicit = (env if env is not None else os.environ.get("TANKPILOT_ENV", "")).strip().lower()
    if explicit:
        return explicit
    if getattr(sys, "frozen", False) and _find_bundled_prod_public_keys_file() is not None:
        return "prod"
    return "dev"


def get_default_server_url(env: str | None = None) -> str:
    """Return default API base URL for current runtime environment."""
    from_env = os.environ.get("TANKPILOT_API_BASE_URL", "").strip()
    if from_env:
        return from_env
    if resolve_runtime_env(env) == "prod":
        prod_file = _find_bundled_prod_public_keys_file()
        if prod_file is not None:
            try:
                data = json.loads(prod_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and str(data.get("env", "")).strip().lower() == "prod":
                    url = str(data.get("default_server_url", "")).strip()
                    if url.startswith("https://"):
                        return url
            except Exception:
                pass
    return "http://127.0.0.1:8787"


def load_public_keys(
    env: str | None = None,
    dev_keys_file: Path | None = None,
) -> PublicKeyBundle:
    """Load public verification keys from env vars or bundled public-only JSON files.

    Never embeds or loads private keys in client core.
    In `prod` mode, dev keys fallback is strictly disabled.
    """
    resolved_env = resolve_runtime_env(env)
    lic_key = os.environ.get("TANKPILOT_LICENSE_PUBLIC_KEY_B64", "").strip()
    upd_key = os.environ.get("TANKPILOT_UPDATE_PUBLIC_KEY_B64", "").strip()
    trm_key = os.environ.get("TANKPILOT_TERMS_PUBLIC_KEY_B64", "").strip()

    if resolved_env == "prod" and (not lic_key or not upd_key or not trm_key):
        prod_file = _find_bundled_prod_public_keys_file()
        if prod_file is not None:
            data = json.loads(prod_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and str(data.get("env", "")).strip().lower() == "prod":
                lic_key = lic_key or str(
                    data.get("TANKPILOT_LICENSE_PUBLIC_KEY_B64")
                    or data.get("license_public_key_b64")
                    or ""
                ).strip()
                upd_key = upd_key or str(
                    data.get("TANKPILOT_UPDATE_PUBLIC_KEY_B64")
                    or data.get("update_public_key_b64")
                    or ""
                ).strip()
                trm_key = trm_key or str(
                    data.get("TANKPILOT_TERMS_PUBLIC_KEY_B64")
                    or data.get("terms_public_key_b64")
                    or ""
                ).strip()
    elif resolved_env != "prod" and (not lic_key or not upd_key or not trm_key):
        if dev_keys_file is not None:
            candidates = [dev_keys_file]
        else:
            bundle_root = get_bundle_root()
            candidates = [
                bundle_root / ".dev_keys" / "client_dev_public_keys.json",
                bundle_root / "assets" / "public_keys_dev.json",
            ]
            if getattr(sys, "frozen", False):
                meipass = getattr(sys, "_MEIPASS", None)
                if meipass:
                    candidates.append(Path(meipass) / "assets" / "public_keys_dev.json")
                candidates.append(
                    Path(sys.executable).resolve().parent / "assets" / "public_keys_dev.json"
                )

        for candidate in candidates:
            if not candidate.exists():
                continue
            data = json.loads(candidate.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            lic_key = lic_key or str(
                data.get("TANKPILOT_LICENSE_PUBLIC_KEY_B64")
                or data.get("license_public_key_b64")
                or ""
            ).strip()
            upd_key = upd_key or str(
                data.get("TANKPILOT_UPDATE_PUBLIC_KEY_B64")
                or data.get("update_public_key_b64")
                or ""
            ).strip()
            trm_key = trm_key or str(
                data.get("TANKPILOT_TERMS_PUBLIC_KEY_B64")
                or data.get("terms_public_key_b64")
                or ""
            ).strip()
            if lic_key and upd_key and trm_key:
                break

    for name, val in (
        ("TANKPILOT_LICENSE_PUBLIC_KEY_B64", lic_key),
        ("TANKPILOT_UPDATE_PUBLIC_KEY_B64", upd_key),
        ("TANKPILOT_TERMS_PUBLIC_KEY_B64", trm_key),
    ):
        if val:
            public_key_from_b64u(val)
        elif resolved_env == "prod":
            raise ValueError(f"Missing required production public key: {name}")

    return PublicKeyBundle(
        env=resolved_env,
        license_public_key_b64=lic_key,
        update_public_key_b64=upd_key,
        terms_public_key_b64=trm_key,
    )


__all__ = [
    "CROCKFORD_ALPHABET",
    "PublicKeyBundle",
    "b64url_decode",
    "b64url_encode",
    "canonical_json",
    "canonical_json_bytes",
    "canonicalize_activation_code",
    "device_public_key_sha256",
    "ed25519_sign",
    "ed25519_sign_b64u",
    "ed25519_verify",
    "ed25519_verify_b64u",
    "encode_activation_code_from_bytes",
    "generate_activation_code",
    "generate_ed25519_keypair",
    "get_default_server_url",
    "hmac_sha256_hex",
    "is_valid_activation_code",
    "load_public_keys",
    "resolve_runtime_env",
    "private_key_from_pkcs8_b64",
    "private_key_to_pkcs8_b64",
    "private_key_to_pkcs8_b64u",
    "private_key_to_pkcs8_der",
    "public_key_from_b64u",
    "public_key_to_b64u",
    "public_key_to_raw",
    "sha256_hex",
    "sign_canonical_json",
    "verify_canonical_json",
]
