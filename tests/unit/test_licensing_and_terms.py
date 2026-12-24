"""Unit tests for device identity DPAPI, SignedLicenseGate, LicensingClient, and TermsService."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from tankpilot.core.crypto import (
    b64url_decode,
    canonical_json,
    ed25519_verify_b64u,
    generate_ed25519_keypair,
    public_key_to_b64u,
    sha256_hex,
    sign_canonical_json,
)
from tankpilot.core.db import TankPilotDB
from tankpilot.core.dpapi import dpapi_protect
from tankpilot.core.license_gate import (
    LicenseCheckError,
    get_license_gate,
    reset_license_gate,
)
from tankpilot.core.logging_setup import get_ring_buffer, setup_logging, shutdown_logging
from tankpilot.core.paths import get_paths
from tankpilot.licensing.client import (
    InsecureTransportError,
    LicensingClient,
)
from tankpilot.licensing.device_identity import (
    DeviceIdentity,
    DeviceIdentityCorruptedError,
)
from tankpilot.licensing.terms_service import (
    TermsService,
    TermsVerificationError,
)
from tankpilot.licensing.verifier import (
    LicensePoller,
    SignedLicenseGate,
)


def _fmt_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_signed_credential(
    priv_key,
    *,
    identity: DeviceIdentity,
    now_dt: datetime,
    env: str = "dev",
    license_id: str = "lic-001",
    license_type: str = "month",
    expires_at: datetime | None = None,
    offline_grace_until: datetime | None = None,
    license_version: int = 1,
    status: str = "active",
) -> dict:
    if expires_at is None and license_type != "permanent":
        expires_at = now_dt + timedelta(days=30)
    if offline_grace_until is None:
        grace = now_dt + timedelta(hours=24)
        if expires_at is not None and expires_at < grace:
            grace = expires_at
        offline_grace_until = grace

    payload = {
        "schema_version": 1,
        "env": env,
        "license_id": license_id,
        "device_id": identity.device_id,
        "device_public_key_sha256": identity.public_key_sha256,
        "license_type": license_type,
        "issued_at": _fmt_utc(now_dt),
        "server_time": _fmt_utc(now_dt),
        "expires_at": _fmt_utc(expires_at) if expires_at is not None else None,
        "offline_grace_until": _fmt_utc(offline_grace_until),
        "license_version": license_version,
        "status": status,
    }
    return {
        "payload": payload,
        "signature_b64": sign_canonical_json(priv_key, payload),
    }


def _make_signed_terms(
    priv_key,
    *,
    version: str = "1.0.0",
    version_code: int = 1,
    title: str = "TankPilot 测试条款",
    content_text: str = "纯文本协议内容",
    effective_at: datetime,
    published_at: datetime,
) -> dict:
    payload = {
        "schema_version": 1,
        "version": version,
        "version_code": version_code,
        "title": title,
        "content_text": content_text,
        "content_sha256": sha256_hex(content_text),
        "effective_at": _fmt_utc(effective_at),
        "published_at": _fmt_utc(published_at),
    }
    return {
        "payload": payload,
        "signature_b64": sign_canonical_json(priv_key, payload),
    }


def test_device_identity_dpapi_and_pop_headers(isolated_tankpilot_env: dict[str, Path]) -> None:
    identity = DeviceIdentity.load_or_create()
    assert identity.storage_path.exists()
    assert identity.storage_path.parent == isolated_tankpilot_env["identity_dir"]
    assert "=" not in identity.public_key_b64u
    assert len(b64url_decode(identity.public_key_b64u)) == 32
    assert identity.public_key_sha256 == sha256_hex(b64url_decode(identity.public_key_b64u))

    # Reload returns exact same identity
    reloaded = DeviceIdentity.load_or_create()
    assert reloaded.device_id == identity.device_id
    assert reloaded.public_key_b64u == identity.public_key_b64u

    # Build PoP headers & verify canonical signature
    raw_body = b'{"hello":"world"}'
    headers = identity.build_pop_headers(
        "POST",
        "/api/v1/client/activate?ignored=1",
        raw_body,
        timestamp=1766570000,
        nonce="0123456789abcdef0123456789abcdef",
    )
    assert headers["X-Device-Id"] == identity.device_id
    assert headers["X-Device-Public-Key"] == identity.public_key_b64u
    assert headers["X-Device-Timestamp"] == "1766570000"
    assert headers["X-Device-Nonce"] == "0123456789abcdef0123456789abcdef"
    assert "=" not in headers["X-Device-Signature"]

    canonical = (
        f"POST\n/api/v1/client/activate\n1766570000\n"
        f"0123456789abcdef0123456789abcdef\n{sha256_hex(raw_body)}"
    ).encode("utf-8")
    assert (
        ed25519_verify_b64u(
            identity.public_key_b64u,
            canonical,
            headers["X-Device-Signature"],
        )
        is True
    )


def test_device_dpapi_copied_from_other_machine_rejected(
    isolated_tankpilot_env: dict[str, Path],
) -> None:
    identity = DeviceIdentity.load_or_create()
    dpapi_file = identity.storage_path

    # Simulate blob copied from another machine / user (DPAPI decrypt fails)
    foreign_blob = dpapi_protect(b'{"device_id":"foreign"}', entropy=b"OtherMachine:Entropy")
    dpapi_file.write_bytes(foreign_blob)
    with pytest.raises(DeviceIdentityCorruptedError):
        DeviceIdentity.load_or_create(dpapi_file)

    # Simulate plain JSON fallback attempt (must also be rejected, never silently trusted)
    dpapi_file.write_text('{"device_id":"spoof"}', encoding="utf-8")
    with pytest.raises(DeviceIdentityCorruptedError):
        DeviceIdentity.load_or_create(dpapi_file)


def test_signed_license_gate_verification_grace_and_clock_rollback(
    isolated_tankpilot_env: dict[str, Path],
) -> None:
    reset_license_gate()
    lic_priv, lic_pub = generate_ed25519_keypair()
    other_priv, _ = generate_ed25519_keypair()
    lic_pub_b64 = public_key_to_b64u(lic_pub)

    identity = DeviceIdentity.load_or_create()
    other_identity = DeviceIdentity.load_or_create(
        isolated_tankpilot_env["identity_dir"] / "other_device.dpapi"
    )
    db = TankPilotDB()

    t0 = datetime(2026, 12, 24, 10, 0, 0, tzinfo=timezone.utc)
    now_ref = [t0]
    stop_events: list[tuple[str, str]] = []

    gate = SignedLicenseGate(
        identity=identity,
        db=db,
        license_public_key_b64=lic_pub_b64,
        expected_env="dev",
        clock_fn=lambda: now_ref[0],
        register=True,
        on_stop=lambda code, msg: stop_events.append((code, msg)),
    )
    assert get_license_gate() is gate

    # Initially fail-closed; passive status queries must NOT trigger stop callbacks or recurse
    def _reentrant_stop_cb(code: str, msg: str) -> None:
        stop_events.append((code, msg))
        summary = gate.status_summary()
        assert summary["valid"] is False
        try:
            gate.require_valid()
        except LicenseCheckError:
            pass

    gate.register_stop_callback(_reentrant_stop_cb)
    assert gate.is_valid() is False
    assert gate.status_summary()["valid"] is False
    assert stop_events == []

    with pytest.raises(LicenseCheckError) as exc_unlic:
        gate.require_valid()
    assert exc_unlic.value.code == "UNLICENSED"
    assert len(stop_events) == 2  # initial on_stop + _reentrant_stop_cb (no recursion)
    gate.unregister_stop_callback(_reentrant_stop_cb)
    stop_events.clear()

    # Reject wrong keypair signature
    bad_sig_cred = _make_signed_credential(other_priv, identity=identity, now_dt=t0)
    with pytest.raises(LicenseCheckError) as exc_sig:
        gate.verify_and_store_credential(bad_sig_cred)
    assert exc_sig.value.code == "INVALID_SIGNATURE"

    # Reject env mismatch
    prod_cred = _make_signed_credential(lic_priv, identity=identity, now_dt=t0, env="prod")
    with pytest.raises(LicenseCheckError) as exc_env:
        gate.verify_and_store_credential(prod_cred)
    assert exc_env.value.code == "ENV_MISMATCH"

    # Reject another device's credential
    other_dev_cred = _make_signed_credential(lic_priv, identity=other_identity, now_dt=t0)
    with pytest.raises(LicenseCheckError) as exc_dev:
        gate.verify_and_store_credential(other_dev_cred)
    assert exc_dev.value.code == "DEVICE_MISMATCH"

    # Reject offline_grace_until > server_time + 24h
    excessive_grace_cred = _make_signed_credential(
        lic_priv,
        identity=identity,
        now_dt=t0,
        offline_grace_until=t0 + timedelta(hours=25),
    )
    with pytest.raises(LicenseCheckError) as exc_grace:
        gate.verify_and_store_credential(excessive_grace_cred)
    assert exc_grace.value.code == "INVALID_OFFLINE_GRACE"

    # Valid credential passes and persists
    valid_cred = _make_signed_credential(lic_priv, identity=identity, now_dt=t0)
    res = gate.verify_and_store_credential(valid_cred)
    assert res.allowed is True
    assert gate.is_valid() is True
    assert gate.status_summary()["valid"] is True

    # Offline within 24h grace succeeds
    now_ref[0] = t0 + timedelta(hours=23, minutes=59)
    res_offline = gate.require_valid()
    assert res_offline.allowed is True
    assert res_offline.offline_mode is True

    # System clock rollback > 60s detected and triggers safe-stop callback
    stop_events.clear()
    now_ref[0] = t0 + timedelta(hours=23, minutes=50)  # -9 minutes rollback
    with pytest.raises(LicenseCheckError) as exc_rb:
        gate.require_valid()
    assert exc_rb.value.code == "CLOCK_ROLLBACK_DETECTED"
    assert any(code == "CLOCK_ROLLBACK_DETECTED" for code, _ in stop_events)

    # Even if clock_state.dpapi is deleted, SQLite last_seen_utc still blocks rollback
    get_paths().clock_state_dpapi_file.unlink()
    with pytest.raises(LicenseCheckError) as exc_rb2:
        gate.require_valid()
    assert exc_rb2.value.code == "CLOCK_ROLLBACK_DETECTED"

    # Exceeding 24h offline grace -> fail-closed & safe-stop
    stop_events.clear()
    now_ref[0] = t0 + timedelta(hours=24, seconds=1)
    with pytest.raises(LicenseCheckError) as exc_exp:
        gate.require_valid()
    assert exc_exp.value.code == "OFFLINE_GRACE_EXPIRED"
    assert any(code == "OFFLINE_GRACE_EXPIRED" for code, _ in stop_events)

    db.close()
    reset_license_gate()


@pytest.mark.parametrize(
    "server_code",
    ["LICENSE_REVOKED", "LICENSE_DISABLED", "LICENSE_EXPIRED", "DEVICE_REBOUND"],
)
def test_license_poller_triggers_stop_on_403_rejection(
    server_code: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_license_gate()
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    lic_priv, lic_pub = generate_ed25519_keypair()
    identity = DeviceIdentity.load_or_create()
    db = TankPilotDB()
    now_dt = datetime.now(timezone.utc)
    stops: list[str] = []

    gate = SignedLicenseGate(
        identity=identity,
        db=db,
        license_public_key_b64=public_key_to_b64u(lic_pub),
        expected_env="dev",
        clock_fn=lambda: now_dt,
        on_stop=lambda code, _msg: stops.append(code),
    )
    gate.verify_and_store_credential(
        _make_signed_credential(lic_priv, identity=identity, now_dt=now_dt)
    )
    assert gate.is_valid() is True

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"code": server_code, "message": f"Server rejected: {server_code}"},
        )

    client = LicensingClient(
        "http://127.0.0.1:8787",
        identity,
        gate,
        db,
        transport=httpx.MockTransport(handler),
    )
    poller = LicensePoller(client, gate, interval_seconds=900)
    poller.poll_once()

    assert server_code in stops
    assert gate.is_valid() is False
    assert db.get_license_cache() is None

    client.close()
    db.close()
    reset_license_gate()


def test_client_https_enforcement_and_no_plaintext_code_logs(
    monkeypatch: pytest.MonkeyPatch,
    isolated_tankpilot_env: dict[str, Path],
) -> None:
    identity = DeviceIdentity.load_or_create()
    db = TankPilotDB()

    # Non-HTTPS always rejected for non-localhost
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    with pytest.raises(InsecureTransportError):
        LicensingClient("http://api.tankpilot.example", identity, None, db)

    # Localhost HTTP rejected when TANKPILOT_ALLOW_LOCALHOST_HTTP=0
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "0")
    with pytest.raises(InsecureTransportError):
        LicensingClient("http://127.0.0.1:8787", identity, None, db)

    # HTTPS works & activation code never appears in logs
    lic_priv, lic_pub = generate_ed25519_keypair()
    now_dt = datetime.now(timezone.utc)
    secret_code = "TP-ABCDE-FGHIJ-KLMNP-QRSTU-VWXYZ-123"
    setup_logging(level="DEBUG", log_dir=isolated_tankpilot_env["data_dir"] / "logs")
    ring = get_ring_buffer()
    ring.clear()

    gate = SignedLicenseGate(
        identity=identity,
        db=db,
        license_public_key_b64=public_key_to_b64u(lic_pub),
        expected_env="dev",
        clock_fn=lambda: now_dt,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.scheme == "https"
        assert request.url.path == "/api/v1/client/activate"
        return httpx.Response(
            200,
            json={"credential": _make_signed_credential(lic_priv, identity=identity, now_dt=now_dt)},
        )

    client = LicensingClient(
        "https://api.tankpilot.example",
        identity,
        gate,
        db,
        transport=httpx.MockTransport(handler),
    )
    client.activate(secret_code)

    all_logs = "\n".join(ring.lines())
    assert secret_code not in all_logs
    log_file = isolated_tankpilot_env["data_dir"] / "logs" / "tankpilot.log"
    assert secret_code not in log_file.read_text(encoding="utf-8")

    shutdown_logging()
    client.close()
    db.close()
    reset_license_gate()


def test_terms_service_remote_verify_rollback_tamper_and_offline_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    terms_priv, terms_pub = generate_ed25519_keypair()
    wrong_priv, _ = generate_ed25519_keypair()
    terms_pub_b64 = public_key_to_b64u(terms_pub)
    identity = DeviceIdentity.load_or_create()
    db = TankPilotDB()

    now_dt = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
    current_response: dict = {"status": 503, "body": {"code": "OFFLINE"}}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            current_response["status"],
            json=current_response["body"],
            headers={"Date": "Thu, 24 Dec 2026 12:00:00 GMT"},
        )

    client = LicensingClient(
        "http://127.0.0.1:8787",
        identity,
        None,
        db,
        transport=httpx.MockTransport(handler),
    )
    service = TermsService(
        db=db,
        terms_public_key_b64=terms_pub_b64,
        client=client,
        clock_fn=lambda: now_dt,
    )

    # 1. Offline with empty cache -> embedded_default
    doc_default = service.get_latest_terms()
    assert doc_default.source == "embedded_default"
    assert "TankPilot" in doc_default.content_text
    assert doc_default.content_sha256 == sha256_hex(doc_default.content_text)

    # 2. Valid remote v2 -> verified and cached
    m_v2 = _make_signed_terms(
        terms_priv,
        version="2.0.0",
        version_code=2,
        content_text="远程签名协议第二版 <script>alert(1)</script> 纯文本展示",
        effective_at=now_dt - timedelta(hours=1),
        published_at=now_dt,
    )
    current_response = {"status": 200, "body": {"terms_manifest": m_v2}}
    doc_v2 = service.get_latest_terms()
    assert doc_v2.source == "remote_verified"
    assert doc_v2.version == "2.0.0"
    assert doc_v2.version_code == 2
    assert "<script>alert(1)</script>" in doc_v2.content_text  # Raw plain text, never executed

    # 3. Record consent locally only
    consent = service.record_user_consent(doc_v2, app_version="0.1.0-alpha.1")
    assert consent.terms_version == "2.0.0"
    assert consent.source == "remote_verified"
    assert db.get_latest_consent() == consent

    # 4. Tampered remote terms -> rejected and falls back to cached_verified v2
    tampered = json.loads(json.dumps(m_v2))
    tampered["payload"]["version"] = "3.0.0"
    tampered["payload"]["version_code"] = 3
    current_response = {"status": 200, "body": {"terms_manifest": tampered}}
    doc_fallback_tamper = service.get_latest_terms()
    assert doc_fallback_tamper.source == "cached_verified"
    assert doc_fallback_tamper.version == "2.0.0"

    # 5. Wrong signature key -> rejected explicitly by verify_and_cache_manifest
    wrong_key_manifest = _make_signed_terms(
        wrong_priv,
        version="3.0.0",
        version_code=3,
        effective_at=now_dt,
        published_at=now_dt,
    )
    with pytest.raises(TermsVerificationError) as exc_wrong:
        service.verify_and_cache_manifest(wrong_key_manifest, server_time_utc=now_dt)
    assert exc_wrong.value.code == "TERMS_INVALID_SIGNATURE"

    # 6. Future effective_at > server_time -> rejected
    future_manifest = _make_signed_terms(
        terms_priv,
        version="3.0.0",
        version_code=3,
        effective_at=now_dt + timedelta(hours=2),
        published_at=now_dt,
    )
    with pytest.raises(TermsVerificationError) as exc_future:
        service.verify_and_cache_manifest(future_manifest, server_time_utc=now_dt)
    assert exc_future.value.code == "TERMS_NOT_EFFECTIVE_YET"

    # 7. Version rollback (version_code=1 < cached 2) -> rejected
    rollback_manifest = _make_signed_terms(
        terms_priv,
        version="1.0.0",
        version_code=1,
        effective_at=now_dt - timedelta(days=1),
        published_at=now_dt,
    )
    with pytest.raises(TermsVerificationError) as exc_rb:
        service.verify_and_cache_manifest(rollback_manifest, server_time_utc=now_dt)
    assert exc_rb.value.code == "TERMS_VERSION_ROLLBACK"

    # 8. Offline after cache populated -> returns cached_verified
    current_response = {"status": 503, "body": {"code": "OFFLINE"}}
    doc_cached = service.get_latest_terms()
    assert doc_cached.source == "cached_verified"
    assert doc_cached.version == "2.0.0"

    client.close()
    db.close()
