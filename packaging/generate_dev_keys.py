"""Generate isolated development cryptographic keys for TankPilot.

Generates 3 independent Ed25519 keypairs (license, update, terms) plus
ACTIVATION_CODE_HMAC_KEY and ADMIN_DATA_KEY into `.dev_keys/` (gitignored).

Encoding conventions (shared between Python cryptography and Cloudflare WebCrypto):
- Public keys and signatures: raw 32-byte / 64-byte Base64url without padding.
- Private keys for Workers / offline tools: PKCS#8 DER Base64url without padding.
"""

from __future__ import annotations

import argparse
import base64
import json
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def generate_ed25519_pair() -> dict[str, str]:
    private_key = Ed25519PrivateKey.generate()
    pkcs8_der = private_key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    raw_public = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return {
        "private_pkcs8_b64u": b64url_encode(pkcs8_der),
        "private_pkcs8_b64": base64.b64encode(pkcs8_der).decode("ascii"),
        "public_raw_b64u": b64url_encode(raw_public),
    }


def write_assets_public_keys(bundle: dict[str, object], assets_path: Path) -> None:
    """Write ONLY non-secret public keys for dev/frozen-dev client fallback."""
    assets_path.parent.mkdir(parents=True, exist_ok=True)
    license_pair = bundle["license"]
    update_pair = bundle["update"]
    terms_pair = bundle["terms"]
    assert isinstance(license_pair, dict)
    assert isinstance(update_pair, dict)
    assert isinstance(terms_pair, dict)

    public_payload = {
        "env": "dev",
        "license_public_key_b64": str(license_pair["public_raw_b64u"]),
        "update_public_key_b64": str(update_pair["public_raw_b64u"]),
        "terms_public_key_b64": str(terms_pair["public_raw_b64u"]),
    }
    assets_path.write_text(
        json.dumps(public_payload, indent=2) + "\n",
        encoding="utf-8",
    )


def generate_all_dev_keys(
    out_dir: Path,
    force: bool = False,
    assets_public_keys_path: Path | None = None,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    bundle_path = out_dir / "dev_keys.json"
    if bundle_path.exists() and not force:
        if assets_public_keys_path is not None:
            existing_bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
            write_assets_public_keys(existing_bundle, assets_public_keys_path)
        return bundle_path

    license_pair = generate_ed25519_pair()
    update_pair = generate_ed25519_pair()
    terms_pair = generate_ed25519_pair()
    activation_hmac_key = b64url_encode(secrets.token_bytes(32))
    admin_data_key = b64url_encode(secrets.token_bytes(32))

    bundle = {
        "env": "dev",
        "license": license_pair,
        "update": update_pair,
        "terms": terms_pair,
        "activation_code_hmac_key": activation_hmac_key,
        "admin_data_key": admin_data_key,
    }
    bundle_path.write_text(json.dumps(bundle, indent=2) + "\n", encoding="utf-8")

    public_only = {
        "env": "dev",
        "TANKPILOT_LICENSE_PUBLIC_KEY_B64": license_pair["public_raw_b64u"],
        "TANKPILOT_UPDATE_PUBLIC_KEY_B64": update_pair["public_raw_b64u"],
        "TANKPILOT_TERMS_PUBLIC_KEY_B64": terms_pair["public_raw_b64u"],
    }
    (out_dir / "client_dev_public_keys.json").write_text(
        json.dumps(public_only, indent=2) + "\n",
        encoding="utf-8",
    )

    if assets_public_keys_path is not None:
        write_assets_public_keys(bundle, assets_public_keys_path)

    worker_dev_vars = "\n".join(
        [
            "# Auto-generated local dev secrets (DO NOT COMMIT)",
            f"LICENSE_SIGNING_PRIVATE_KEY_PKCS8_B64={license_pair['private_pkcs8_b64u']}",
            f"TERMS_SIGNING_PRIVATE_KEY_PKCS8_B64={terms_pair['private_pkcs8_b64u']}",
            f"ACTIVATION_CODE_HMAC_KEY={activation_hmac_key}",
            f"ADMIN_DATA_KEY={admin_data_key}",
            "REQUIRE_ADMIN_TOTP=1",
            "ADMIN_CORS_ORIGIN=http://127.0.0.1:5173",
            "",
        ]
    )
    (out_dir / "worker.dev.vars").write_text(worker_dev_vars, encoding="utf-8")

    offline_release_env = "\n".join(
        [
            "# Auto-generated offline dev release signing key (DO NOT COMMIT)",
            f"UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64={update_pair['private_pkcs8_b64u']}",
            f"TANKPILOT_UPDATE_PUBLIC_KEY_B64={update_pair['public_raw_b64u']}",
            "",
        ]
    )
    (out_dir / "offline_update_dev.env").write_text(offline_release_env, encoding="utf-8")
    return bundle_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    repo_root = Path(__file__).resolve().parent.parent
    default_out = repo_root / ".dev_keys"
    parser = argparse.ArgumentParser(
        description="Generate isolated TankPilot dev Ed25519 keypairs and Worker secrets."
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=default_out,
        help=f"Output directory for generated dev keys (default: {default_out})",
    )
    parser.add_argument(
        "--assets-public-keys",
        type=Path,
        default=None,
        help=(
            "Optional output path for public-only dev keys JSON "
            f"(defaults to {repo_root / 'assets' / 'public_keys_dev.json'} when --out-dir is default)."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing generated dev keys in --out-dir.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repo_root = Path(__file__).resolve().parent.parent
    default_out = repo_root / ".dev_keys"
    assets_path = args.assets_public_keys
    if assets_path is None and args.out_dir.resolve() == default_out.resolve():
        assets_path = repo_root / "assets" / "public_keys_dev.json"

    existed = (args.out_dir / "dev_keys.json").exists()
    bundle_path = generate_all_dev_keys(
        args.out_dir,
        force=args.force,
        assets_public_keys_path=assets_path,
    )
    action = "Generated" if (not existed or args.force) else "Preserved existing"
    print(f"{action} dev keys at: {bundle_path}")
    if assets_path is not None:
        print(f"Synced public keys ONLY at: {assets_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
