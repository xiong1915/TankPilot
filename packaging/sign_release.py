"""Offline release artifact checksum & Ed25519 manifest signer for TankPilot.

NEVER embeds private keys in client code. Reads UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64
from the environment, or falls back to `.dev_keys/dev_keys.json` ONLY when explicitly
permitted in dev mode with a loud warning.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tankpilot import VERSION_CODE, __version__
from tankpilot.core.crypto import (
    private_key_from_pkcs8_b64,
    public_key_to_b64u,
    sign_canonical_json,
    verify_canonical_json,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def compute_sha256_and_size(file_path: Path) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total = 0
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            total += len(chunk)
            hasher.update(chunk)
    return hasher.hexdigest().lower(), total


def _resolve_update_private_key(
    *,
    allow_dev_key_fallback: bool,
    dev_keys_path: Path | None = None,
) -> tuple[Any, str]:
    env_key = os.environ.get("UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64", "").strip()
    if env_key:
        return private_key_from_pkcs8_b64(env_key), "env:UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64"

    if not allow_dev_key_fallback:
        raise RuntimeError(
            "UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64 is not set. "
            "Refusing to sign without an explicit key (pass --allow-dev-key-fallback for local dev testing)."
        )

    candidate = dev_keys_path or (REPO_ROOT / ".dev_keys" / "dev_keys.json")
    if not candidate.exists():
        raise FileNotFoundError(
            f"Dev keys file not found at {candidate}. Run packaging/generate_dev_keys.py first."
        )
    data = json.loads(candidate.read_text(encoding="utf-8"))
    priv_b64 = str(data.get("update", {}).get("private_pkcs8_b64u", "")).strip()
    if not priv_b64:
        raise ValueError(f"Missing update.private_pkcs8_b64u in {candidate}")

    print(
        f"[WARNING] UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64 not set; "
        f"using DEV update signing key from {candidate}. DO NOT distribute dev-signed manifests as production!",
        file=sys.stderr,
    )
    return private_key_from_pkcs8_b64(priv_b64), f"dev_fallback:{candidate.name}"


def sign_release_manifest(
    *,
    artifact_path: Path,
    version: str = __version__,
    version_code: int = VERSION_CODE,
    min_supported_version_code: int = 100,
    channel: str = "stable",
    download_url: str,
    changelog_md: str = "",
    published_at: str | None = None,
    allow_dev_key_fallback: bool = False,
    dev_keys_path: Path | None = None,
) -> tuple[dict[str, Any], str, str]:
    artifact = Path(artifact_path).resolve()
    if not artifact.is_file():
        raise FileNotFoundError(f"Release artifact not found: {artifact}")

    cleaned_channel = channel.strip().lower()
    if cleaned_channel not in ("stable", "beta"):
        raise ValueError(f"Invalid channel {channel!r}; must be 'stable' or 'beta'")

    sha256_hex, size_bytes = compute_sha256_and_size(artifact)
    pub_ts = (
        published_at.strip()
        if published_at
        else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    payload: dict[str, Any] = {
        "schema_version": 1,
        "channel": cleaned_channel,
        "version": str(version).strip(),
        "version_code": int(version_code),
        "min_supported_version_code": int(min_supported_version_code),
        "download_url": str(download_url).strip(),
        "sha256": sha256_hex,
        "size_bytes": size_bytes,
        "changelog_md": changelog_md,
        "published_at": pub_ts,
    }

    priv_key, key_source = _resolve_update_private_key(
        allow_dev_key_fallback=allow_dev_key_fallback,
        dev_keys_path=dev_keys_path,
    )
    pub_b64 = public_key_to_b64u(priv_key.public_key())
    signature_b64 = sign_canonical_json(priv_key, payload)
    if not verify_canonical_json(pub_b64, payload, signature_b64):
        raise RuntimeError("Self-verification of generated Ed25519 manifest signature failed")

    manifest = {
        "payload": payload,
        "signature_b64": signature_b64,
    }
    return manifest, pub_b64, key_source


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compute SHA-256/size and sign TankPilot update_manifest.json with Ed25519."
    )
    parser.add_argument("--file", type=Path, required=True, help="Path to portable ZIP artifact")
    parser.add_argument("--version", type=str, default=__version__)
    parser.add_argument("--version-code", type=int, default=VERSION_CODE)
    parser.add_argument("--min-supported-version-code", type=int, default=100)
    parser.add_argument("--channel", choices=("stable", "beta"), default="stable")
    parser.add_argument(
        "--download-url",
        type=str,
        default=f"https://downloads.tankpilot.example/TankPilot-v{__version__}-portable-win64.zip",
    )
    parser.add_argument("--changelog-file", type=Path, default=None)
    parser.add_argument("--changelog-md", type=str, default="- Initial v0.1.0-alpha.1 portable release")
    parser.add_argument("--published-at", type=str, default=None)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "release" / "update_manifest.json",
    )
    parser.add_argument(
        "--allow-dev-key-fallback",
        action="store_true",
        help="Allow falling back to .dev_keys/dev_keys.json if UPDATE_SIGNING_PRIVATE_KEY_PKCS8_B64 is unset.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    changelog_md = args.changelog_md
    if args.changelog_file is not None and args.changelog_file.exists():
        changelog_md = args.changelog_file.read_text(encoding="utf-8")

    manifest, pub_b64, key_source = sign_release_manifest(
        artifact_path=args.file,
        version=args.version,
        version_code=args.version_code,
        min_supported_version_code=args.min_supported_version_code,
        channel=args.channel,
        download_url=args.download_url,
        changelog_md=changelog_md,
        published_at=args.published_at,
        allow_dev_key_fallback=args.allow_dev_key_fallback
        or os.environ.get("TANKPILOT_ALLOW_DEV_SIGNING", "") == "1",
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Signed update manifest written to: {args.output}")
    print(f"  version      : {manifest['payload']['version']} (code={manifest['payload']['version_code']})")
    print(f"  sha256       : {manifest['payload']['sha256']}")
    print(f"  size_bytes   : {manifest['payload']['size_bytes']}")
    print(f"  key_source   : {key_source}")
    print(f"  public_key   : {pub_b64}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
