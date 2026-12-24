"""End-to-end integration tests: Python licensing/terms/updater client vs local wrangler dev + D1."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from tankpilot.core.crypto import (
    b64url_decode,
    b64url_encode,
    load_public_keys,
    private_key_from_pkcs8_b64,
    sign_canonical_json,
)
from tankpilot.core.db import TankPilotDB
from tankpilot.core.license_gate import reset_license_gate
from tankpilot.licensing.client import LicensingApiError, LicensingClient
from tankpilot.licensing.device_identity import DeviceIdentity
from tankpilot.licensing.terms_service import TermsService
from tankpilot.licensing.updater import UpdateManager
from tankpilot.licensing.verifier import LicensePoller, SignedLicenseGate

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
DEV_KEYS_DIR = REPO_ROOT / ".dev_keys"
WRANGLER_CMD = BACKEND_DIR / "node_modules" / ".bin" / "wrangler.cmd"

ADMIN_USER = "e2eadmin"
ADMIN_PASS = os.urandom(24).hex()
ADMIN_TOTP_SECRET = base64.b32encode(os.urandom(20)).decode("ascii")


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pbkdf2_hash_password(password: str, iterations: int = 100_000) -> str:
    salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations, dklen=32
    )
    return f"pbkdf2_sha256${iterations}${b64url_encode(salt)}${b64url_encode(derived)}"


def _encrypt_aes_gcm(admin_data_key_str: str, plaintext: str) -> str:
    raw = b64url_decode(admin_data_key_str)
    if len(raw) != 32:
        raw = hashlib.sha256(admin_data_key_str.encode("utf-8")).digest()
    iv = os.urandom(12)
    ct = AESGCM(raw).encrypt(iv, plaintext.encode("utf-8"), None)
    return f"v1${b64url_encode(iv)}${b64url_encode(ct)}"


def _totp_code(secret_b32: str, now_ts: float | None = None) -> str:
    key = base64.b32decode(secret_b32.strip().upper())
    counter = int((now_ts if now_ts is not None else time.time()) // 30)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code_int:06d}"


def _sql_str(val: str | None) -> str:
    if val is None:
        return "NULL"
    return "'" + val.replace("'", "''") + "'"


def _build_seed_admin_sql(admin_data_key: str) -> str:
    admin_id = str(uuid.uuid4())
    pw_hash = _pbkdf2_hash_password(ADMIN_PASS, 100_000)
    totp_enc = _encrypt_aes_gcm(admin_data_key, ADMIN_TOTP_SECRET)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        "INSERT INTO admin_users "
        "(id, username, password_hash, totp_secret_enc, totp_enabled, role, is_active, created_at) "
        f"VALUES ({_sql_str(admin_id)}, {_sql_str(ADMIN_USER)}, {_sql_str(pw_hash)}, "
        f"{_sql_str(totp_enc)}, 1, 'superadmin', 1, {_sql_str(now_iso)});\n"
    )


def _run_wrangler_d1(args: list[str]) -> None:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        [str(WRANGLER_CMD), *args],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
        timeout=25,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"wrangler {' '.join(args)} failed (rc={proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


@pytest.fixture(scope="module")
def wrangler_backend() -> Iterator[dict]:
    if not WRANGLER_CMD.exists():
        pytest.skip(f"wrangler.cmd not found at {WRANGLER_CMD}")
    dev_keys_path = DEV_KEYS_DIR / "dev_keys.json"
    if not dev_keys_path.exists():
        pytest.skip(f"dev_keys.json not found at {dev_keys_path}")

    dev_keys = json.loads(dev_keys_path.read_text(encoding="utf-8"))
    dev_vars_path = BACKEND_DIR / ".dev.vars"
    created_dev_vars = False
    if not dev_vars_path.exists():
        dev_vars_path.write_text(
            (DEV_KEYS_DIR / "worker.dev.vars").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        created_dev_vars = True

    persist_dir = Path(tempfile.mkdtemp(prefix="tp-py-wrangler-"))
    init_plus_seed = persist_dir / "init_and_seed.sql"
    schema_sql = (BACKEND_DIR / "migrations" / "0001_init.sql").read_text(encoding="utf-8")
    seed_sql = _build_seed_admin_sql(dev_keys["admin_data_key"])
    init_plus_seed.write_text(schema_sql + "\n" + seed_sql, encoding="utf-8")

    proc: subprocess.Popen[str] | None = None
    try:
        _run_wrangler_d1(
            [
                "d1",
                "execute",
                "tankpilot-db",
                "--local",
                "--persist-to",
                str(persist_dir),
                "--file",
                str(init_plus_seed),
            ]
        )

        port = _get_free_port()
        base_url = f"http://127.0.0.1:{port}"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.Popen(
            [
                str(WRANGLER_CMD),
                "dev",
                "--local",
                "--ip",
                "127.0.0.1",
                "--port",
                str(port),
                "--inspector-port",
                "0",
                "--persist-to",
                str(persist_dir),
            ],
            cwd=str(BACKEND_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )

        deadline = time.monotonic() + 20.0
        ready = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out = proc.stdout.read() if proc.stdout else ""
                raise RuntimeError(f"wrangler dev exited prematurely: {out}")
            try:
                r = httpx.get(f"{base_url}/api/v1/health", timeout=1.0)
                if r.status_code == 200:
                    ready = True
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)

        if not ready:
            raise RuntimeError("wrangler dev --local did not become healthy in time")

        yield {"base_url": base_url, "dev_keys": dev_keys}
    finally:
        if proc is not None and proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            else:
                proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        if created_dev_vars and dev_vars_path.exists():
            dev_vars_path.unlink(missing_ok=True)
        shutil.rmtree(persist_dir, ignore_errors=True)


def _admin_session(base_url: str) -> tuple[httpx.Client, str]:
    admin_http = httpx.Client(base_url=base_url, timeout=10.0)
    res = admin_http.post(
        "/api/v1/admin/auth/login",
        json={
            "username": ADMIN_USER,
            "password": ADMIN_PASS,
            "totp_code": _totp_code(ADMIN_TOTP_SECRET),
        },
    )
    assert res.status_code == 200, res.text
    csrf = res.json()["csrf_token"]
    return admin_http, csrf


def test_client_backend_full_licensing_reinstall_rebind_revoke_e2e(
    wrangler_backend: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_license_gate()
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    monkeypatch.setenv("TANKPILOT_ENV", "dev")
    base_url = wrangler_backend["base_url"]
    keys = load_public_keys(env="dev")

    admin_http, csrf = _admin_session(base_url)
    admin_headers = {"X-CSRF-Token": csrf}

    # 1. Admin generates 2 month activation codes
    gen_res = admin_http.post(
        "/api/v1/admin/licenses/generate",
        headers=admin_headers,
        json={"name": "E2E Batch", "license_type": "month", "quantity": 2},
    )
    assert gen_res.status_code == 201, gen_res.text
    gen_data = gen_res.json()
    code_main, code_race = gen_data["codes"]
    lic_main_id = gen_data["licenses"][0]["id"]

    # 2. Primary client activates via DPAPI identity + PoP + SignedLicenseGate
    fp_machine_a = "a" * 64
    fp_machine_b = "b" * 64
    fp_machine_c = "c" * 64

    id_a = DeviceIdentity.load_or_create(
        tmp_path / "dev_a.dpapi", fingerprint_hash=fp_machine_a
    )
    db_a = TankPilotDB(tmp_path / "db_a.sqlite")
    stops_a: list[str] = []
    gate_a = SignedLicenseGate(
        identity=id_a,
        db=db_a,
        license_public_key_b64=keys.license_public_key_b64,
        expected_env="dev",
        clock_state_path=tmp_path / "clock_a.dpapi",
        on_stop=lambda code, _m: stops_a.append(code),
    )
    client_a = LicensingClient(base_url, id_a, gate_a, db_a)
    cred1 = client_a.activate(code_main)
    assert cred1["payload"]["license_id"] == lic_main_id
    assert gate_a.is_valid() is True
    assert gate_a.require_valid().allowed is True

    # 3. Same-device idempotent recover preserves expires_at
    cred_idemp = client_a.activate(code_main)
    assert cred_idemp["payload"]["expires_at"] == cred1["payload"]["expires_at"]

    # 4. Concurrent double-spend on code_race -> exactly 1 winner, other rejected (409/403)
    id_r1 = DeviceIdentity.load_or_create(tmp_path / "r1.dpapi", fingerprint_hash="1" * 64)
    id_r2 = DeviceIdentity.load_or_create(tmp_path / "r2.dpapi", fingerprint_hash="2" * 64)
    c_r1 = LicensingClient(base_url, id_r1)
    c_r2 = LicensingClient(base_url, id_r2)

    def _try_activate(cli: LicensingClient):
        try:
            return 200, cli.activate(code_race)
        except LicensingApiError as exc:
            return exc.status_code, exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_try_activate, c_r1)
        f2 = pool.submit(_try_activate, c_r2)
        res_pair = [f1.result(), f2.result()]

    statuses = [s for s, _ in res_pair]
    assert statuses.count(200) == 1
    loser_status, loser_code = [item for item in res_pair if item[0] != 200][0]
    assert loser_status in (409, 403)
    assert loser_code in ("LICENSE_ALREADY_BOUND", "DEVICE_MISMATCH")
    c_r1.close()
    c_r2.close()

    # 5. Cross-device activation attempt on code_main -> 403 DEVICE_MISMATCH
    id_b = DeviceIdentity.load_or_create(tmp_path / "dev_b.dpapi", fingerprint_hash=fp_machine_b)
    client_b = LicensingClient(base_url, id_b)
    with pytest.raises(LicensingApiError) as exc_cross:
        client_b.activate(code_main)
    assert exc_cross.value.status_code == 403
    assert exc_cross.value.code == "DEVICE_MISMATCH"
    client_b.close()

    # 6. Same-machine reinstall recovery (< 2 allowed, 3rd -> 403 REINSTALL_RECOVERY_CAP_EXCEEDED)
    active_identity = id_a
    active_client = client_a
    active_gate = gate_a
    active_db = db_a
    active_stops = stops_a
    for attempt in range(1, 4):
        new_id = DeviceIdentity.load_or_create(
            tmp_path / f"reinstall_{attempt}.dpapi",
            fingerprint_hash=fp_machine_a,
        )
        new_db = TankPilotDB(tmp_path / f"reinstall_{attempt}.sqlite")
        new_stops: list[str] = []
        new_gate = SignedLicenseGate(
            identity=new_id,
            db=new_db,
            license_public_key_b64=keys.license_public_key_b64,
            expected_env="dev",
            clock_state_path=tmp_path / f"reinstall_clock_{attempt}.dpapi",
            on_stop=lambda code, _m, lst=new_stops: lst.append(code),
        )
        new_client = LicensingClient(base_url, new_id, new_gate, new_db)
        if attempt <= 2:
            cred_re = new_client.activate(code_main)
            assert cred_re["payload"]["device_id"] == new_id.device_id
            assert new_gate.is_valid() is True
            active_client.close()
            active_db.close()
            active_identity = new_id
            active_client = new_client
            active_gate = new_gate
            active_db = new_db
            active_stops = new_stops
        else:
            with pytest.raises(LicensingApiError) as exc_cap:
                new_client.activate(code_main)
            assert exc_cap.value.status_code == 403
            assert exc_cap.value.code == "REINSTALL_RECOVERY_CAP_EXCEEDED"
            new_client.close()
            new_db.close()

    # 7. Admin rebind -> old device heartbeat 403 DEVICE_REBOUND + safe-stop; new device claims
    rebind_res = admin_http.post(
        f"/api/v1/admin/licenses/{lic_main_id}/rebind",
        headers=admin_headers,
        json={"reason": "PC hardware replaced"},
    )
    assert rebind_res.status_code == 200

    poller_old = LicensePoller(active_client, active_gate, interval_seconds=900)
    poller_old.poll_once()
    assert "DEVICE_REBOUND" in active_stops
    assert active_gate.is_valid() is False
    active_client.close()
    active_db.close()

    id_c = DeviceIdentity.load_or_create(tmp_path / "dev_c.dpapi", fingerprint_hash=fp_machine_c)
    db_c = TankPilotDB(tmp_path / "db_c.sqlite")
    stops_c: list[str] = []
    gate_c = SignedLicenseGate(
        identity=id_c,
        db=db_c,
        license_public_key_b64=keys.license_public_key_b64,
        expected_env="dev",
        clock_state_path=tmp_path / "clock_c.dpapi",
        on_stop=lambda code, _m: stops_c.append(code),
    )
    client_c = LicensingClient(base_url, id_c, gate_c, db_c)
    cred_c = client_c.activate(code_main)
    assert cred_c["payload"]["device_id"] == id_c.device_id
    assert gate_c.is_valid() is True

    # 8. Admin disable -> heartbeat 403 LICENSE_DISABLED -> enable -> recover -> revoke -> 403 LICENSE_REVOKED
    poller_c = LicensePoller(client_c, gate_c, interval_seconds=900)

    dis_res = admin_http.post(
        f"/api/v1/admin/licenses/{lic_main_id}/disable",
        headers=admin_headers,
        json={"reason": "temp hold"},
    )
    assert dis_res.status_code == 200
    poller_c.poll_once()
    assert "LICENSE_DISABLED" in stops_c
    assert gate_c.is_valid() is False

    en_res = admin_http.post(
        f"/api/v1/admin/licenses/{lic_main_id}/enable",
        headers=admin_headers,
        json={"reason": "resume"},
    )
    assert en_res.status_code == 200
    client_c.activate(code_main)
    assert gate_c.is_valid() is True

    rev_res = admin_http.post(
        f"/api/v1/admin/licenses/{lic_main_id}/revoke",
        headers=admin_headers,
        json={"reason": "e2e revoke"},
    )
    assert rev_res.status_code == 200
    poller_c.poll_once()
    assert "LICENSE_REVOKED" in stops_c
    assert gate_c.is_valid() is False

    client_c.close()
    db_c.close()
    admin_http.close()
    reset_license_gate()


def test_client_backend_terms_and_release_manifest_e2e(
    wrangler_backend: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TANKPILOT_ALLOW_LOCALHOST_HTTP", "1")
    monkeypatch.setenv("TANKPILOT_ENV", "dev")
    base_url = wrangler_backend["base_url"]
    dev_keys = wrangler_backend["dev_keys"]
    pub_keys = load_public_keys(env="dev")

    admin_http, csrf = _admin_session(base_url)
    admin_headers = {"X-CSRF-Token": csrf}

    # 1. Admin creates & publishes Terms
    create_t = admin_http.post(
        "/api/v1/admin/terms",
        headers=admin_headers,
        json={
            "version": "1.2.0",
            "version_code": 12,
            "title": "《TankPilot E2E 用户协议》",
            "content_text": "E2E 远程签名协议正文，纯文本展示。",
            "effective_at": "2026-12-24T00:00:00Z",
        },
    )
    assert create_t.status_code == 201, create_t.text
    terms_id = create_t.json()["terms"]["id"]
    pub_t = admin_http.post(
        f"/api/v1/admin/terms/{terms_id}/publish",
        headers=admin_headers,
    )
    assert pub_t.status_code == 200, pub_t.text

    # Client fetches, verifies Ed25519 + sha256 + effective_at, caches, and records local consent
    identity = DeviceIdentity.load_or_create(tmp_path / "terms_dev.dpapi")
    db = TankPilotDB(tmp_path / "terms_db.sqlite")
    client = LicensingClient(base_url, identity, None, db)
    terms_svc = TermsService(
        db=db,
        terms_public_key_b64=pub_keys.terms_public_key_b64,
        client=client,
    )
    doc = terms_svc.get_latest_terms()
    assert doc.source == "remote_verified"
    assert doc.version == "1.2.0"
    assert doc.version_code == 12
    consent = terms_svc.record_user_consent(doc)
    assert consent.terms_version == "1.2.0"
    assert db.get_latest_consent() == consent

    # 2. Admin creates offline-signed Release & publishes; client fetches & verifies with UPDATE_PUBLIC_KEY_B64
    update_priv = private_key_from_pkcs8_b64(dev_keys["update"]["private_pkcs8_b64u"])
    release_payload = {
        "schema_version": 1,
        "channel": "stable",
        "version": "0.2.0-rc.1",
        "version_code": 200,
        "min_supported_version_code": 100,
        "download_url": "https://downloads.tankpilot.example/TankPilot-0.2.0-rc.1.zip",
        "sha256": "f" * 64,
        "size_bytes": 2048000,
        "changelog_md": "- E2E signed release",
        "published_at": "2026-12-24T10:00:00Z",
    }
    manifest_payload_json = json.dumps(
        release_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    manifest_sig = sign_canonical_json(update_priv, release_payload)

    create_rel = admin_http.post(
        "/api/v1/admin/releases",
        headers=admin_headers,
        json={
            **release_payload,
            "manifest_payload_json": manifest_payload_json,
            "manifest_signature_b64": manifest_sig,
        },
    )
    assert create_rel.status_code == 201, create_rel.text
    rel_id = create_rel.json()["release"]["id"]
    pub_rel = admin_http.post(
        f"/api/v1/admin/releases/{rel_id}/publish",
        headers=admin_headers,
        json={},
    )
    assert pub_rel.status_code == 200, pub_rel.text

    fetched_manifest = client.fetch_update_manifest(channel="stable")
    updater = UpdateManager(
        update_public_key_b64=pub_keys.update_public_key_b64,
        current_version_code=100,
        current_version="0.1.0-alpha.1",
        channel="stable",
    )
    verified_rel = updater.verify_manifest(fetched_manifest)
    assert verified_rel.version == "0.2.0-rc.1"
    assert verified_rel.version_code == 200
    assert updater.has_update(verified_rel) is True

    client.close()
    db.close()
    admin_http.close()
