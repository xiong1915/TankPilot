<#
.SYNOPSIS
    TankPilot <= 30s End-to-End Smoke Test:
    MockGameWindow + EULA Reject/Accept + local wrangler dev --local activation + 1 task mode + SQLite verify.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$CandidateRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RepoRoot = if (Test-Path (Join-Path $CandidateRoot "tankpilot")) { $CandidateRoot } elseif (Test-Path "D:\TankPilot\tankpilot") { "D:\TankPilot" } else { throw "Cannot locate TankPilot root." }
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"

$SmokePy = @'
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

REPO_ROOT = Path(sys.argv[1]).resolve()
BACKEND_DIR = REPO_ROOT / "backend"
DEV_KEYS_PATH = REPO_ROOT / ".dev_keys" / "dev_keys.json"
WRANGLER_CMD = BACKEND_DIR / "node_modules" / ".bin" / "wrangler.cmd"

ADMIN_USER = "smokeadmin"
ADMIN_PASS = os.urandom(24).hex()
ADMIN_TOTP_SECRET = base64.b32encode(os.urandom(20)).decode("ascii")


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def totp_code(secret_b32: str) -> str:
    key = base64.b32decode(secret_b32)
    counter = int(time.time() // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[off : off + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code_int:06d}"


def build_seed_sql(admin_data_key: str) -> str:
    salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac("sha256", ADMIN_PASS.encode("utf-8"), salt, 100_000, dklen=32)
    pw_hash = f"pbkdf2_sha256$100000${b64url_encode(salt)}${b64url_encode(derived)}"
    raw_key = b64url_decode(admin_data_key)
    if len(raw_key) != 32:
        raw_key = hashlib.sha256(admin_data_key.encode("utf-8")).digest()
    iv = os.urandom(12)
    ct = AESGCM(raw_key).encrypt(iv, ADMIN_TOTP_SECRET.encode("utf-8"), None)
    totp_enc = f"v1${b64url_encode(iv)}${b64url_encode(ct)}"
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        "INSERT INTO admin_users "
        "(id, username, password_hash, totp_secret_enc, totp_enabled, role, is_active, created_at) "
        f"VALUES ('{uuid.uuid4()}', '{ADMIN_USER}', '{pw_hash}', '{totp_enc}', 1, 'superadmin', 1, '{now_iso}');\n"
    )


def main() -> int:
    t_start = time.perf_counter()
    if not WRANGLER_CMD.exists():
        raise RuntimeError(f"wrangler.cmd missing: {WRANGLER_CMD}")
    if not DEV_KEYS_PATH.exists():
        raise RuntimeError(f"dev_keys.json missing: {DEV_KEYS_PATH}")

    dev_keys = json.loads(DEV_KEYS_PATH.read_text(encoding="utf-8"))
    temp_root = Path(tempfile.mkdtemp(prefix="tankpilot-smoke-"))
    dev_vars_path = BACKEND_DIR / ".dev.vars"
    created_dev_vars = False
    wrangler_proc = None

    try:
        cfg_dir = temp_root / "config"
        data_dir = temp_root / "data"
        id_dir = temp_root / "identity"
        persist_dir = temp_root / "wrangler_d1"
        for d in (cfg_dir, data_dir, id_dir, persist_dir):
            d.mkdir(parents=True, exist_ok=True)

        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["TANKPILOT_ENV"] = "dev"
        os.environ["TANKPILOT_ALLOW_LOCALHOST_HTTP"] = "1"
        os.environ["TANKPILOT_CONFIG_DIR"] = str(cfg_dir)
        os.environ["TANKPILOT_DATA_DIR"] = str(data_dir)
        os.environ["TANKPILOT_IDENTITY_DIR"] = str(id_dir)
        os.environ.pop("TANKPILOT_ALLOW_TEST_BYPASS", None)

        if not dev_vars_path.exists():
            dev_vars_path.write_text(
                (REPO_ROOT / ".dev_keys" / "worker.dev.vars").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            created_dev_vars = True

        # Start wrangler D1 migrate + local worker in parallel prep
        schema_sql = (BACKEND_DIR / "migrations" / "0001_init.sql").read_text(encoding="utf-8")
        seed_sql = persist_dir / "init_seed.sql"
        seed_sql.write_text(schema_sql + "\n" + build_seed_sql(dev_keys["admin_data_key"]), encoding="utf-8")

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        mig = subprocess.run(
            [
                str(WRANGLER_CMD),
                "d1",
                "execute",
                "tankpilot-db",
                "--local",
                "--persist-to",
                str(persist_dir),
                "--file",
                str(seed_sql),
            ],
            cwd=str(BACKEND_DIR),
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            creationflags=creationflags,
            timeout=20,
        )
        if mig.returncode != 0:
            raise RuntimeError(f"D1 init failed: {mig.stderr}\n{mig.stdout}")

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        wrangler_proc = subprocess.Popen(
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
            text=True, encoding="utf-8", errors="replace",
            creationflags=creationflags,
        )

        # Wait for local wrangler health
        deadline = time.monotonic() + 18.0
        healthy = False
        while time.monotonic() < deadline:
            if wrangler_proc.poll() is not None:
                out = wrangler_proc.stdout.read() if wrangler_proc.stdout else ""
                raise RuntimeError(f"wrangler dev exited early: {out}")
            try:
                if httpx.get(f"{base_url}/api/v1/health", timeout=0.8).status_code == 200:
                    healthy = True
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.15)
        if not healthy:
            raise RuntimeError("wrangler dev --local health timeout")

        # 1. Qt app + EULA reject then accept
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog

        from tankpilot.core.config import AppConfig, StopCondition, StopConditionsConfig, TaskConfig
        from tankpilot.core.crypto import load_public_keys
        from tankpilot.core.db import TankPilotDB
        from tankpilot.core.license_gate import reset_license_gate
        from tankpilot.core.paths import get_paths
        from tankpilot.engine import InputController, MockWindowInputAdapter, TaskRunner
        from tankpilot.licensing.client import LicensingClient
        from tankpilot.licensing.device_identity import DeviceIdentity
        from tankpilot.licensing.terms_service import TermsService
        from tankpilot.licensing.verifier import SignedLicenseGate
        from tankpilot.mock_game.state import MockGameConfig, MockGameStateMachine
        from tankpilot.mock_game.window import MockGameWindow, ensure_fonts_loaded
        from tankpilot.ui.eula_dialog import EulaDialog
        from tankpilot.vision.recognizer import SceneRecognizer

        app = QApplication.instance() or QApplication([])
        paths = get_paths(ensure_dirs=True)
        db = TankPilotDB(paths.db_path)
        pub_keys = load_public_keys(env="dev")

        # EULA Reject -> no consent recorded
        terms_svc = TermsService(db=db, terms_public_key_b64=pub_keys.terms_public_key_b64)
        eula_reject = EulaDialog(terms_svc, app_version="0.1.0-alpha.1", fetch_remote=False)
        QTimer.singleShot(30, eula_reject.reject)
        assert eula_reject.exec() == int(QDialog.DialogCode.Rejected)
        assert db.get_latest_consent() is None

        # EULA Accept -> consent recorded in SQLite
        eula_accept = EulaDialog(terms_svc, app_version="0.1.0-alpha.1", fetch_remote=False)
        def _accept_after_scroll() -> None:
            try:
                sb = eula_accept.terms_edit.verticalScrollBar()
                sb.setValue(sb.maximum())
                eula_accept.agree_checkbox.setChecked(True)
                assert eula_accept.accept_btn.isEnabled()
                eula_accept.accept_btn.click()
            except Exception as exc:
                print(f"EULA accept helper error: {exc}", file=sys.stderr)
                eula_accept.reject()
        QTimer.singleShot(40, _accept_after_scroll)
        assert eula_accept.exec() == int(QDialog.DialogCode.Accepted)
        consent = db.get_latest_consent()
        assert consent is not None and consent.terms_version

        # 2. Admin login + generate activation code + client PoP activation against local wrangler
        with httpx.Client(base_url=base_url, timeout=8.0) as admin_http:
            login_r = admin_http.post(
                "/api/v1/admin/auth/login",
                json={"username": ADMIN_USER, "password": ADMIN_PASS, "totp_code": totp_code(ADMIN_TOTP_SECRET)},
            )
            assert login_r.status_code == 200, login_r.text
            csrf = login_r.json()["csrf_token"]
            gen_r = admin_http.post(
                "/api/v1/admin/licenses/generate",
                headers={"X-CSRF-Token": csrf},
                json={"name": "Smoke Batch", "license_type": "month", "quantity": 1},
            )
            assert gen_r.status_code == 201, gen_r.text
            activation_code = gen_r.json()["codes"][0]

        identity = DeviceIdentity.load_or_create(paths.device_dpapi_file)
        gate = SignedLicenseGate(
            identity=identity,
            db=db,
            license_public_key_b64=pub_keys.license_public_key_b64,
            expected_env="dev",
            clock_state_path=paths.clock_state_dpapi_file,
            register=True,
        )
        lic_client = LicensingClient(base_url, identity, gate, db)
        cred = lic_client.activate(activation_code)
        assert cred["payload"]["status"] == "active"
        assert gate.require_valid().allowed is True

        # 3. MockGameWindow + TaskRunner 1-battle comprehensive mode
        ensure_fonts_loaded()
        sm = MockGameStateMachine(
            MockGameConfig(fast_mode=True, fast_matchmaking_duration_s=0.08, fast_battle_duration_s=0.18)
        )
        win = MockGameWindow(state_machine=sm, resolution=(1920, 1080), borderless=True, tick_interval_ms=20)
        win.show()

        recognizer = SceneRecognizer(source_mode="mock")
        input_ctrl = InputController(
            hwnd=1,
            safety_guard=recognizer.safety_guard,
            scaler=recognizer.scaler,
            adapter=MockWindowInputAdapter(win),
            click_hold_seconds=0.005,
            key_hold_seconds=0.005,
        )

        frame_lock = threading.Lock()
        shared = {"frame": win.grab_bgr()}

        def refresh_frame() -> None:
            img = win.grab_bgr()
            with frame_lock:
                shared["frame"] = img

        def frame_provider():
            with frame_lock:
                return shared["frame"].copy()

        runner = TaskRunner(
            db=db,
            app_config=AppConfig(fps_idle=20.0, fps_active=30.0, fps_low_resource=10.0),
            task_config=TaskConfig(
                mode="comprehensive",
                source_mode="mock",
                stop_conditions=StopConditionsConfig(
                    operator="ANY",
                    conditions=[StopCondition(type="max_battles", value=1)],
                ),
                action_delay_ms=30,
            ),
            preset_name="smoke-preset",
            recognizer=recognizer,
            input_ctrl=input_ctrl,
            frame_provider=frame_provider,
        )

        sid = runner.start()
        run_deadline = time.monotonic() + 12.0
        while runner.is_running and time.monotonic() < run_deadline:
            app.processEvents()
            refresh_frame()
            time.sleep(0.015)
        app.processEvents()
        assert runner.wait(timeout=1.0) is True

        sess = db.get_run_session(sid)
        assert sess is not None and sess.status == "completed"
        assert sess.battles_total >= 1
        assert len(db.list_battles(session_uuid=sid)) >= 1
        assert len(db.get_daily_stats(mode="comprehensive", source_mode="mock")) == 1

        win.close()
        lic_client.close()
        db.close()
        reset_license_gate()

        elapsed = time.perf_counter() - t_start
        print(
            f"[SMOKE PASS] EULA(reject/accept) + wrangler-local activate + MockGame 1-battle SQLite "
            f"verified in {elapsed:.2f}s (session={sid}, battles={sess.battles_total}, "
            f"gold={sess.gold_delta}, exp={sess.exp_delta})"
        )
        return 0
    finally:
        if wrangler_proc is not None and wrangler_proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(wrangler_proc.pid), "/T", "/F"],
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            else:
                wrangler_proc.terminate()
            try:
                wrangler_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                wrangler_proc.kill()
        if created_dev_vars and dev_vars_path.exists():
            dev_vars_path.unlink(missing_ok=True)
        shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
'@

$sw = [System.Diagnostics.Stopwatch]::StartNew()
$TmpPy = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "tp_smoke_$([guid]::NewGuid().ToString('N')).py")
try {
    [System.IO.File]::WriteAllText($TmpPy, $SmokePy, [System.Text.UTF8Encoding]::new($false))
    & $VenvPython $TmpPy $RepoRoot
    $rc = $LASTEXITCODE
} finally {
    Remove-Item -LiteralPath $TmpPy -Force -ErrorAction SilentlyContinue
}
$sw.Stop()
if ($rc -ne 0) {
    throw "Smoke test failed (rc=$rc)"
}
if ($sw.Elapsed.TotalSeconds -gt 30.0) {
    throw "Smoke test exceeded 30s budget ($([math]::Round($sw.Elapsed.TotalSeconds, 2))s)"
}
Write-Host "Smoke test completed within 30s budget ($([math]::Round($sw.Elapsed.TotalSeconds, 2))s) [模拟环境测试通过]." -ForegroundColor Green
