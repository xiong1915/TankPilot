"""Unit tests for core crypto, Windows DPAPI, device fingerprint, and LicenseGate."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tankpilot.core.crypto import (
    b64url_decode,
    b64url_encode,
    canonical_json,
    canonicalize_activation_code,
    device_public_key_sha256,
    ed25519_sign_b64u,
    ed25519_verify_b64u,
    generate_activation_code,
    generate_ed25519_keypair,
    hmac_sha256_hex,
    is_valid_activation_code,
    load_public_keys,
    private_key_from_pkcs8_b64,
    private_key_to_pkcs8_b64,
    private_key_to_pkcs8_b64u,
    public_key_from_b64u,
    public_key_to_b64u,
    public_key_to_raw,
    sha256_hex,
    sign_canonical_json,
    verify_canonical_json,
)
from tankpilot.core.dpapi import (
    DeviceIdentityRecord,
    DpapiError,
    check_and_advance_clock_state,
    compute_device_fingerprint_hash,
    dpapi_protect,
    dpapi_unprotect,
    load_clock_state,
    load_device_identity,
    save_clock_state,
    save_device_identity,
)
from tankpilot.core.license_gate import (
    LicenseCheckError,
    TestBypassGate,
    UnlicensedGate,
    get_license_gate,
    reset_license_gate,
    set_license_gate,
)


def test_ed25519_base64url_pkcs8_and_canonical_json() -> None:
    priv, pub = generate_ed25519_keypair()

    pub_b64u = public_key_to_b64u(pub)
    assert "=" not in pub_b64u
    assert len(b64url_decode(pub_b64u)) == 32
    assert public_key_to_raw(public_key_from_b64u(pub_b64u)) == public_key_to_raw(pub)
    assert device_public_key_sha256(pub) == sha256_hex(public_key_to_raw(pub))
    assert device_public_key_sha256(pub_b64u) == sha256_hex(public_key_to_raw(pub))

    # PKCS#8 roundtrip in both base64url no-pad and standard base64
    pkcs8_b64u = private_key_to_pkcs8_b64u(priv)
    pkcs8_b64 = private_key_to_pkcs8_b64(priv)
    loaded_u = private_key_from_pkcs8_b64(pkcs8_b64u)
    loaded_std = private_key_from_pkcs8_b64(pkcs8_b64)
    assert public_key_to_b64u(loaded_u.public_key()) == pub_b64u
    assert public_key_to_b64u(loaded_std.public_key()) == pub_b64u

    payload = {"z": 1, "a": "巅峰坦克", "nested": {"b": True, "a": [1, 2]}}
    canon = canonical_json(payload)
    assert canon == '{"a":"巅峰坦克","nested":{"a":[1,2],"b":true},"z":1}'

    sig = sign_canonical_json(priv, payload)
    assert "=" not in sig
    assert verify_canonical_json(pub_b64u, payload, sig) is True
    assert verify_canonical_json(pub_b64u, {"z": 2, "a": "巅峰坦克"}, sig) is False

    raw_sig = ed25519_sign_b64u(priv, b"hello-pop")
    assert ed25519_verify_b64u(pub_b64u, b"hello-pop", raw_sig) is True
    assert ed25519_verify_b64u(pub_b64u, b"hello-pop", "bad-sig") is False


def test_activation_code_generation_and_checksum() -> None:
    codes = [generate_activation_code() for _ in range(50)]
    assert len(set(codes)) == 50
    for code in codes:
        parts = code.split("-")
        assert parts[0] == "TP"
        assert [len(p) for p in parts[1:]] == [5, 5, 5, 5, 5, 3]
        assert is_valid_activation_code(code) is True

    sample = codes[0]
    # Crockford normalization: lowercase, no hyphens, I/L->1, O->0
    normalized_input = sample.lower().replace("-", "")
    assert canonicalize_activation_code(normalized_input) == sample

    # Corrupt one data/checksum character -> must reject
    corrupted = sample[:-1] + ("A" if sample[-1] != "A" else "B")
    assert is_valid_activation_code(corrupted) is False
    assert is_valid_activation_code("TP-INVALID-CODE") is False
    assert is_valid_activation_code(sample.replace("TP-", "", 1)) is False

    # Cross-check exact TP-CODE-V1: checksum parity with backend/src/crypto.ts
    import hashlib
    from tankpilot.core.crypto import CROCKFORD_ALPHABET, encode_activation_code_from_bytes

    deterministic_16b = bytes(range(16))
    code_det = encode_activation_code_from_bytes(deterministic_16b)
    raw28 = code_det.replace("-", "")[2:]
    body26, chk2 = raw28[:26], raw28[26:]
    digest = hashlib.sha256(f"TP-CODE-V1:{body26}".encode("ascii")).digest()
    val = ((digest[0] << 8) | digest[1]) & 0x3FF
    expected_chk2 = CROCKFORD_ALPHABET[(val >> 5) & 0x1F] + CROCKFORD_ALPHABET[val & 0x1F]
    assert chk2 == expected_chk2
    assert canonicalize_activation_code(code_det) == code_det

    assert len(hmac_sha256_hex("secret-key", sample)) == 64


def test_load_public_keys_dev_and_prod_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TANKPILOT_LICENSE_PUBLIC_KEY_B64", raising=False)
    monkeypatch.delenv("TANKPILOT_UPDATE_PUBLIC_KEY_B64", raising=False)
    monkeypatch.delenv("TANKPILOT_TERMS_PUBLIC_KEY_B64", raising=False)

    dev_bundle = load_public_keys(env="dev")
    assert dev_bundle.env == "dev"
    assert len(b64url_decode(dev_bundle.license_public_key_b64)) == 32
    assert len(b64url_decode(dev_bundle.update_public_key_b64)) == 32
    assert len(b64url_decode(dev_bundle.terms_public_key_b64)) == 32
    assert len({
        dev_bundle.license_public_key_b64,
        dev_bundle.update_public_key_b64,
        dev_bundle.terms_public_key_b64,
    }) == 3

    # Bundled assets/public_keys_dev.json fallback when .dev_keys is absent (frozen --onedir)
    import json
    import sys
    import tankpilot.core.crypto as crypto_mod

    fake_bundle_root = tmp_path / "frozen_app"
    assets_dir = fake_bundle_root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / "public_keys_dev.json").write_text(
        json.dumps(
            {
                "env": "dev",
                "license_public_key_b64": dev_bundle.license_public_key_b64,
                "update_public_key_b64": dev_bundle.update_public_key_b64,
                "terms_public_key_b64": dev_bundle.terms_public_key_b64,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(crypto_mod, "get_bundle_root", lambda: fake_bundle_root)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_bundle_root), raising=False)

    frozen_dev_bundle = load_public_keys(env="dev")
    assert frozen_dev_bundle == dev_bundle

    # Production mode must NOT silently fall back to .dev_keys or assets/public_keys_dev.json
    monkeypatch.setenv("TANKPILOT_ENV", "prod")
    with pytest.raises(ValueError, match="Missing required production public key"):
        load_public_keys()
    with pytest.raises(ValueError, match="Missing required production public key"):
        load_public_keys(env="prod")

    # When assets/public_keys_prod.json IS bundled, frozen build defaults to prod and HTTPS URL
    prod_pub_pairs = [generate_ed25519_keypair() for _ in range(3)]
    prod_pub_b64 = [public_key_to_b64u(pub) for _, pub in prod_pub_pairs]
    (assets_dir / "public_keys_prod.json").write_text(
        json.dumps(
            {
                "env": "prod",
                "default_server_url": "https://admin.tike1099.cc.cd",
                "license_public_key_b64": prod_pub_b64[0],
                "update_public_key_b64": prod_pub_b64[1],
                "terms_public_key_b64": prod_pub_b64[2],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("TANKPILOT_ENV", raising=False)
    monkeypatch.delenv("TANKPILOT_API_BASE_URL", raising=False)
    assert crypto_mod.resolve_runtime_env() == "prod"
    assert crypto_mod.get_default_server_url() == "https://admin.tike1099.cc.cd"
    frozen_prod_bundle = load_public_keys()
    assert frozen_prod_bundle.env == "prod"
    assert frozen_prod_bundle.license_public_key_b64 == prod_pub_b64[0]
    assert frozen_prod_bundle.update_public_key_b64 == prod_pub_b64[1]
    assert frozen_prod_bundle.terms_public_key_b64 == prod_pub_b64[2]

    # Verify interoperability with generated .dev_keys/dev_keys.json if present
    dev_keys_bundle = Path(__file__).resolve().parents[2] / ".dev_keys" / "dev_keys.json"
    if dev_keys_bundle.exists():
        import json

        bundle_data = json.loads(dev_keys_bundle.read_text(encoding="utf-8"))
        lic_priv = private_key_from_pkcs8_b64(bundle_data["license"]["private_pkcs8_b64u"])
        sample = {"license_id": "lic-dev-1", "status": "active"}
        sig = sign_canonical_json(lic_priv, sample)
        assert verify_canonical_json(dev_bundle.license_public_key_b64, sample, sig) is True


def test_dpapi_roundtrip_and_tamper_failure() -> None:
    secret = b"ed25519-private-material-test-payload"
    sealed = dpapi_protect(secret, entropy=b"TankPilot:test:v1")
    assert sealed != secret
    assert dpapi_unprotect(sealed, entropy=b"TankPilot:test:v1") == secret

    # Wrong entropy fails
    with pytest.raises(DpapiError):
        dpapi_unprotect(sealed, entropy=b"TankPilot:wrong:v1")

    # Tampered ciphertext fails
    tampered = bytearray(sealed)
    tampered[len(tampered) // 2] ^= 0xFF
    with pytest.raises(DpapiError):
        dpapi_unprotect(bytes(tampered), entropy=b"TankPilot:test:v1")

    with pytest.raises(DpapiError):
        dpapi_unprotect(b"")


def test_dpapi_device_identity_and_clock_rollback(isolated_tankpilot_env: dict[str, Path]) -> None:
    priv, pub = generate_ed25519_keypair()
    rec = DeviceIdentityRecord(
        device_id="dev-uuid-1234",
        private_pkcs8_b64u=private_key_to_pkcs8_b64u(priv),
        public_raw_b64u=public_key_to_b64u(pub),
        created_at="2026-12-24T10:00:00Z",
    )
    saved_path = save_device_identity(rec)
    assert saved_path.parent == isolated_tankpilot_env["identity_dir"]
    loaded = load_device_identity()
    assert loaded == rec

    # Tamper device.dpapi -> DpapiError
    raw = bytearray(saved_path.read_bytes())
    raw[-3] ^= 0x55
    saved_path.write_bytes(bytes(raw))
    with pytest.raises(DpapiError):
        load_device_identity()

    # Clock monotonic rollback detector
    t0 = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
    res0 = check_and_advance_clock_state(t0)
    assert res0.ok is True
    assert res0.rollback_detected is False

    # Small drift within 60s tolerance allowed, last_seen stays monotonic
    res_drift = check_and_advance_clock_state(t0 - timedelta(seconds=30))
    assert res_drift.ok is True
    assert res_drift.last_seen_utc == "2026-12-24T12:00:00Z"

    # Rollback > 60s detected and rejected without overwriting last_seen_utc
    res_rollback = check_and_advance_clock_state(t0 - timedelta(seconds=120))
    assert res_rollback.ok is False
    assert res_rollback.rollback_detected is True
    state_after = load_clock_state()
    assert state_after is not None
    assert state_after.last_seen_utc == "2026-12-24T12:00:00Z"

    # Forward advance succeeds
    t1 = t0 + timedelta(minutes=10)
    save_clock_state(t0)
    res_fwd = check_and_advance_clock_state(t1)
    assert res_fwd.ok is True
    assert res_fwd.last_seen_utc == "2026-12-24T12:10:00Z"


def test_device_fingerprint_hash_non_sensitive() -> None:
    fp1 = compute_device_fingerprint_hash()
    fp2 = compute_device_fingerprint_hash()
    assert fp1 == fp2
    assert len(fp1) == 64
    int(fp1, 16)


def test_license_gate_fail_closed_and_test_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    reset_license_gate()
    gate = get_license_gate()
    assert isinstance(gate, UnlicensedGate)
    assert gate.is_valid() is False
    assert gate.status_summary()["valid"] is False
    with pytest.raises(LicenseCheckError) as exc_info:
        gate.require_valid()
    assert isinstance(exc_info.value, PermissionError)

    # Without TANKPILOT_ALLOW_TEST_BYPASS=1, TestBypassGate cannot even be constructed
    monkeypatch.delenv("TANKPILOT_ALLOW_TEST_BYPASS", raising=False)
    with pytest.raises(LicenseCheckError):
        TestBypassGate()

    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    bypass = TestBypassGate("unit-test")
    set_license_gate(bypass)
    assert get_license_gate().is_valid() is True
    assert get_license_gate().require_valid().allowed is True

    # Removing env var dynamically revokes bypass (defense in depth)
    monkeypatch.delenv("TANKPILOT_ALLOW_TEST_BYPASS", raising=False)
    assert get_license_gate().is_valid() is False
    with pytest.raises(LicenseCheckError):
        get_license_gate().require_valid()

    reset_license_gate()
    assert get_license_gate().is_valid() is False


def test_clock_state_concurrent_threads_no_permission_error(tmp_path: Path) -> None:
    """Regression: concurrent clock state reads/writes must never fail with WinError 5."""
    import concurrent.futures

    clock_path = tmp_path / "clock_state.dpapi"
    base = datetime(2026, 12, 25, 14, 0, 0, tzinfo=timezone.utc)
    save_clock_state(base, path=clock_path)

    def _worker(tid: int) -> None:
        for step in range(30):
            ts = base + timedelta(seconds=(step // 5) + (tid % 2))
            res = check_and_advance_clock_state(ts, path=clock_path)
            assert res.ok is True
            assert res.rollback_detected is False

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_worker, i) for i in range(8)]
        for f in futs:
            f.result()

    # Rollback protection still intact after concurrent traffic
    rollback = check_and_advance_clock_state(base - timedelta(seconds=120), path=clock_path)
    assert rollback.ok is False
    assert rollback.rollback_detected is True
