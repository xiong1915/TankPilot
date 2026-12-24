"""Integration tests for real PyInstaller --onedir portable builds, release artifacts,
TankPilot.exe / TankPilotCapture.exe startup, and frozen TankPilotUpdateHelper.exe upgrade & rollback.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import certifi
import httpx
import pytest

from tankpilot import VERSION_CODE, __version__
from tankpilot.core.crypto import (
    generate_ed25519_keypair,
    load_public_keys,
    public_key_to_b64u,
    sign_canonical_json,
    verify_canonical_json,
)
from tankpilot.core.db import TankPilotDB
from tankpilot.licensing.updater import UpdateManager

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "release"
BUILD_PORTABLE_PS1 = REPO_ROOT / "packaging" / "build_portable.ps1"

APP_ZIP_NAME = f"TankPilot-v{__version__}-portable-win64.zip"
CAPTURE_ZIP_NAME = f"TankPilotCapture-v{__version__}-portable-win64.zip"
SOURCE_ZIP_NAME = f"TankPilot-v{__version__}-source.zip"


def _ensure_portable_release_built() -> None:
    app_zip = RELEASE_DIR / APP_ZIP_NAME
    cap_zip = RELEASE_DIR / CAPTURE_ZIP_NAME
    if app_zip.is_file() and cap_zip.is_file() and os.environ.get("TANKPILOT_REBUILD_PORTABLE") != "1":
        return
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(BUILD_PORTABLE_PS1),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
        timeout=1100,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"build_portable.ps1 failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
        )


def _zip_dir_to_bytes(src_dir: Path, root_name: str = "TankPilot") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for item in sorted(src_dir.rglob("*")):
            if item.is_dir():
                continue
            arc = (Path(root_name) / item.relative_to(src_dir)).as_posix()
            zf.write(item, arcname=arc)
    return buf.getvalue()


def _sign_manifest(
    priv_key,
    *,
    version: str,
    version_code: int,
    zip_bytes: bytes,
    channel: str = "stable",
    min_supported_version_code: int = 100,
) -> dict:
    payload = {
        "schema_version": 1,
        "channel": channel,
        "version": version,
        "version_code": version_code,
        "min_supported_version_code": min_supported_version_code,
        "download_url": f"https://downloads.tankpilot.example/TankPilot-{version}.zip",
        "sha256": hashlib.sha256(zip_bytes).hexdigest().lower(),
        "size_bytes": len(zip_bytes),
        "changelog_md": f"- Test release {version}",
        "published_at": "2026-12-24T12:00:00Z",
    }
    return {
        "payload": payload,
        "signature_b64": sign_canonical_json(priv_key, payload),
    }


def _isolated_subprocess_env(isolated_dirs: dict[str, Path], extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["TANKPILOT_ENV"] = "dev"
    env["TANKPILOT_CONFIG_DIR"] = str(isolated_dirs["config_dir"])
    env["TANKPILOT_DATA_DIR"] = str(isolated_dirs["data_dir"])
    env["TANKPILOT_IDENTITY_DIR"] = str(isolated_dirs["identity_dir"])
    env.pop("TANKPILOT_ALLOW_TEST_BYPASS", None)
    if extra:
        env.update(extra)
    return env


@pytest.mark.timeout(1200)
def test_release_directory_completeness_checksums_and_hygiene() -> None:
    _ensure_portable_release_built()

    expected_files = [
        "README_RELEASE.md",
        "CHANGELOG.md",
        "SHA256SUMS.txt",
        "update_manifest.json",
        APP_ZIP_NAME,
        CAPTURE_ZIP_NAME,
        SOURCE_ZIP_NAME,
        "TankPilot.iss",
        "source_note.txt",
        "migrations/0001_init.sql",
        "scripts/run_unit_tests.ps1",
        "scripts/run_smoke.ps1",
        "scripts/run_short_stress.ps1",
        "scripts/stress_30m.ps1",
        "scripts/stress_8h.ps1",
        "scripts/deploy_backend.ps1",
        "scripts/deploy_admin.ps1",
        "scripts/sign_release.py",
        "docs/ARCHITECTURE.md",
        "docs/CAPTURE_CHECKLIST.md",
        "docs/AGENTS.md",
        "docs/PROGRESS.md",
        "docs/SPEC.md",
        "docs/HANDOFF.md",
        "docs/TASKS.md",
        "docs/TEST_REPORT.md",
        "docs/README.md",
        "docs/TERMS_DEFAULT.md",
        "admin-web-dist/index.html",
    ]
    for rel in expected_files:
        assert (RELEASE_DIR / rel).is_file(), f"Missing release artifact: {rel}"

    # Verify SHA256SUMS.txt matches actual file hashes
    sha_lines = [
        line.strip()
        for line in (RELEASE_DIR / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    sha_map: dict[str, str] = {}
    for line in sha_lines:
        digest, rel_path = line.split(None, 1)
        sha_map[rel_path.strip()] = digest.strip().lower()
        actual = hashlib.sha256((RELEASE_DIR / rel_path.strip()).read_bytes()).hexdigest().lower()
        assert actual == digest.strip().lower(), f"SHA-256 mismatch for {rel_path}"

    assert APP_ZIP_NAME in sha_map
    assert CAPTURE_ZIP_NAME in sha_map
    assert "update_manifest.json" in sha_map

    # Verify update_manifest.json Ed25519 signature (independent update key, NOT license key)
    manifest = json.loads((RELEASE_DIR / "update_manifest.json").read_text(encoding="utf-8"))
    pub_keys = load_public_keys(env="dev")
    assert verify_canonical_json(
        pub_keys.update_public_key_b64,
        manifest["payload"],
        manifest["signature_b64"],
    )
    assert not verify_canonical_json(
        pub_keys.license_public_key_b64,
        manifest["payload"],
        manifest["signature_b64"],
    )
    assert manifest["payload"]["sha256"] == sha_map[APP_ZIP_NAME]
    assert manifest["payload"]["size_bytes"] == (RELEASE_DIR / APP_ZIP_NAME).stat().st_size

    # Audit portable zips and source zip for prohibited dependencies and secret files
    prohibited_tokens = ("yolo", "ultralytics", "onnxruntime", "tensorrt", "cudart", "cublas", "cudnn")
    for zip_name in (APP_ZIP_NAME, CAPTURE_ZIP_NAME, SOURCE_ZIP_NAME):
        with zipfile.ZipFile(RELEASE_DIR / zip_name, "r") as zf:
            names = zf.namelist()
            assert len(names) > 5
            for entry in names:
                low = entry.lower()
                assert ".dev_keys/" not in low and not low.endswith("dev_keys.json")
                assert not low.endswith("/.env") and not low.endswith("/.dev.vars")
                if low.endswith("/_internal/certifi/cacert.pem") and zip_name != SOURCE_ZIP_NAME:
                    bundle = zf.read(entry)
                    assert bundle == Path(certifi.where()).read_bytes()
                    assert b"PRIVATE KEY" not in bundle
                else:
                    assert not low.endswith((".dev.vars", ".pem", ".key", ".pfx", ".p12"))
                assert "/logs/" not in low and "/diagnostics/" not in low
                assert "/node_modules/" not in low and "/.venv/" not in low
                if zip_name != SOURCE_ZIP_NAME:
                    assert not any(tok in low for tok in prohibited_tokens), (
                        f"Prohibited ML/CUDA file in {zip_name}: {entry}"
                    )


@pytest.mark.timeout(120)
def test_frozen_portable_apps_start_cleanly_and_post_update_check(
    tmp_path: Path,
    isolated_tankpilot_env: dict[str, Path],
) -> None:
    _ensure_portable_release_built()

    extract_root = tmp_path / "portable_extract"
    with zipfile.ZipFile(RELEASE_DIR / APP_ZIP_NAME, "r") as zf:
        zf.extractall(extract_root)
    with zipfile.ZipFile(RELEASE_DIR / CAPTURE_ZIP_NAME, "r") as zf:
        zf.extractall(extract_root)

    app_dir = extract_root / "TankPilot"
    cap_dir = extract_root / "TankPilotCapture"
    app_exe = app_dir / "TankPilot.exe"
    cap_exe = cap_dir / "TankPilotCapture.exe"
    assert app_exe.is_file()
    assert cap_exe.is_file()

    # Check bundled assets and helper exist inside extracted --onedir tree
    internal_dir = app_dir / "_internal"
    assert (internal_dir / "assets" / "TERMS_DEFAULT.md").is_file()
    assert (internal_dir / "assets" / "CAPTURE_CHECKLIST.md").is_file()
    assert (internal_dir / "assets" / "icons" / "tankpilot.ico").is_file()
    assert (internal_dir / "assets" / "templates" / "mock" / "manifest.json").is_file()
    pub_keys_dev_path = internal_dir / "assets" / "public_keys_dev.json"
    assert pub_keys_dev_path.is_file(), "Missing bundled assets/public_keys_dev.json"
    pub_keys_dev = json.loads(pub_keys_dev_path.read_text(encoding="utf-8"))
    assert pub_keys_dev == json.loads((REPO_ROOT / "assets/public_keys_dev.json").read_text(encoding="utf-8"))
    assert isinstance(pub_keys_dev, dict)
    assert set(pub_keys_dev.keys()) == {
        "env",
        "license_public_key_b64",
        "update_public_key_b64",
        "terms_public_key_b64",
    }
    assert all(
        "private" not in str(k).lower() and "hmac" not in str(k).lower() and "secret" not in str(k).lower()
        for k in pub_keys_dev.keys()
    )
    assert not any(
        p.name.lower() in (".dev_keys", "dev_keys.json", ".env", ".dev.vars", "worker.dev.vars")
        for p in app_dir.rglob("*")
    )
    assert (
        (app_dir / "TankPilotUpdateHelper.exe").is_file()
        or (internal_dir / "TankPilotUpdateHelper.exe").is_file()
    )

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    env = _isolated_subprocess_env(
        isolated_tankpilot_env,
        {
            "QT_QPA_PLATFORM": "offscreen",
            "TANKPILOT_POST_UPDATE_VERSION": __version__,
        },
    )

    # 1. Frozen TankPilot.exe --post-update-check -> exit 0 & health marker created
    proc_check = subprocess.run(
        [str(app_exe), "--post-update-check"],
        cwd=str(app_dir),
        env=env,
        capture_output=True,
        text=True,
        creationflags=creationflags,
        timeout=25,
    )
    assert proc_check.returncode == 0, f"stderr={proc_check.stderr}\nstdout={proc_check.stdout}"
    health_file = isolated_tankpilot_env["data_dir"] / "updates" / f"health_{__version__}.ok"
    assert health_file.is_file()
    health_json = json.loads(health_file.read_text(encoding="utf-8"))
    assert health_json["ok"] is True
    assert health_json["schema_version"] >= 1
    assert (isolated_tankpilot_env["data_dir"] / "tankpilot.db").is_file()

    # 2. Real GUI launch check (TankPilot.exe enters EulaDialog cleanly without missing DLL/PySide6/WinRT errors)
    gui_proc = subprocess.Popen(
        [str(app_exe)],
        cwd=str(app_dir),
        env=env,
        creationflags=creationflags,
    )
    try:
        time.sleep(2.0)
        assert gui_proc.poll() is None, f"TankPilot.exe exited prematurely with rc={gui_proc.returncode}"
    finally:
        if gui_proc.poll() is None:
            gui_proc.terminate()
            try:
                gui_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                gui_proc.kill()

    # 3. Real TankPilotCapture.exe launch check (clean GUI startup without missing DLL/PySide6 errors)
    cap_proc = subprocess.Popen(
        [str(cap_exe)],
        cwd=str(cap_dir),
        env=env,
        creationflags=creationflags,
    )
    try:
        time.sleep(2.0)
        assert cap_proc.poll() is None, f"TankPilotCapture.exe exited prematurely with rc={cap_proc.returncode}"
    finally:
        if cap_proc.poll() is None:
            cap_proc.terminate()
            try:
                cap_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cap_proc.kill()


@pytest.mark.timeout(120)
def test_frozen_portable_upgrade_rollback_and_uninstall_lifecycle(
    tmp_path: Path,
    isolated_tankpilot_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ensure_portable_release_built()

    # Install portable v100 into isolated temp install directory
    install_root = tmp_path / "UserInstall"
    with zipfile.ZipFile(RELEASE_DIR / APP_ZIP_NAME, "r") as zf:
        zf.extractall(install_root)
    install_dir = install_root / "TankPilot"
    app_exe = install_dir / "TankPilot.exe"
    assert app_exe.is_file()

    # Seed isolated user configuration & SQLite consent/settings
    user_cfg = isolated_tankpilot_env["config_dir"] / "config.json"
    user_cfg.write_text('{"theme":"dark","custom_user_flag":"keep-across-upgrades"}\n', encoding="utf-8")
    db = TankPilotDB(isolated_tankpilot_env["data_dir"] / "tankpilot.db")
    db.record_consent(
        terms_version="1.0.0-default",
        terms_sha256="a" * 64,
        source="embedded_default",
        app_version=__version__,
    )
    db.set_setting("portable_lifecycle_marker", "persist-me")
    db.close()

    update_priv, update_pub = generate_ed25519_keypair()
    pub_b64 = public_key_to_b64u(update_pub)

    # Prepare v101 signed package from real frozen TankPilot directory + version_marker.txt
    v101_stage_src = tmp_path / "build_v101" / "TankPilot"
    shutil.copytree(install_dir, v101_stage_src)
    (v101_stage_src / "version_marker.txt").write_text("0.1.1-alpha.1", encoding="utf-8")
    v101_zip = _zip_dir_to_bytes(v101_stage_src, "TankPilot")
    v101_manifest = _sign_manifest(
        update_priv,
        version="0.1.1-alpha.1",
        version_code=101,
        zip_bytes=v101_zip,
    )

    updates_dir = isolated_tankpilot_env["data_dir"] / "updates"
    mgr_100 = UpdateManager(
        update_public_key_b64=pub_b64,
        current_version_code=VERSION_CODE,
        current_version=__version__,
        channel="stable",
        updates_dir=updates_dir,
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=v101_zip)),
    )
    staged_101 = mgr_100.download_and_stage(v101_manifest)

    # Simulate frozen UpdateManager calling the real bundled TankPilotUpdateHelper.exe
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app_exe))
    monkeypatch.setattr(sys, "_MEIPASS", str(install_dir / "_internal"), raising=False)

    helper_proc_101 = mgr_100.apply_staged_update(
        staged_101,
        install_dir=install_dir,
        target_exe=app_exe,
        user_confirmed=True,
        parent_pid=0,
        health_timeout_seconds=15.0,
    )
    rc_101 = helper_proc_101.wait(timeout=30)
    assert rc_101 == 0, f"Helper log:\n{(updates_dir / 'update_helper.log').read_text(encoding='utf-8')}"
    assert (install_dir / "version_marker.txt").read_text(encoding="utf-8") == "0.1.1-alpha.1"
    assert (updates_dir / "health_0.1.1-alpha.1.ok").is_file()
    assert (install_root / f"backup_{__version__}").is_dir()

    # Verify user config & SQLite intact after v100 -> v101 upgrade
    assert json.loads(user_cfg.read_text(encoding="utf-8"))["custom_user_flag"] == "keep-across-upgrades"
    db_after_101 = TankPilotDB(isolated_tankpilot_env["data_dir"] / "tankpilot.db")
    assert db_after_101.get_setting("portable_lifecycle_marker") == "persist-me"
    assert db_after_101.get_latest_consent() is not None
    db_after_101.close()

    # Simulate failing v102 upgrade: replace TankPilot.exe with TankPilotUpdateHelper.exe
    # (valid silent PE that exits rc=2 on --post-update-check with zero modal dialogs)
    helper_bin = updates_dir / "TankPilotUpdateHelper.exe"
    assert helper_bin.is_file()
    v102_stage_src = tmp_path / "build_v102" / "TankPilot"
    shutil.copytree(install_dir, v102_stage_src)
    (v102_stage_src / "version_marker.txt").write_text("0.1.2-alpha.1-broken", encoding="utf-8")
    shutil.copy2(helper_bin, v102_stage_src / "TankPilot.exe")
    v102_zip = _zip_dir_to_bytes(v102_stage_src, "TankPilot")
    v102_manifest = _sign_manifest(
        update_priv,
        version="0.1.2-alpha.1",
        version_code=102,
        zip_bytes=v102_zip,
    )

    mgr_101 = UpdateManager(
        update_public_key_b64=pub_b64,
        current_version_code=101,
        current_version="0.1.1-alpha.1",
        channel="stable",
        updates_dir=updates_dir,
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=v102_zip)),
    )
    staged_102 = mgr_101.download_and_stage(v102_manifest)

    helper_proc_102 = mgr_101.apply_staged_update(
        staged_102,
        install_dir=install_dir,
        target_exe=app_exe,
        user_confirmed=True,
        parent_pid=0,
        health_timeout_seconds=10.0,
    )
    rc_102 = helper_proc_102.wait(timeout=30)
    assert rc_102 != 0
    assert not (updates_dir / "health_0.1.2-alpha.1.ok").exists()

    # Automatic rollback restored v101!
    assert (install_dir / "version_marker.txt").read_text(encoding="utf-8") == "0.1.1-alpha.1"

    # Confirm restored TankPilot.exe still passes --post-update-check
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    env = _isolated_subprocess_env(
        isolated_tankpilot_env,
        {"TANKPILOT_POST_UPDATE_VERSION": "0.1.1-alpha.1-restored"},
    )
    recheck = subprocess.run(
        [str(app_exe), "--post-update-check"],
        cwd=str(install_dir),
        env=env,
        capture_output=True,
        text=True,
        creationflags=creationflags,
        timeout=20,
    )
    assert recheck.returncode == 0
    assert (updates_dir / "health_0.1.1-alpha.1-restored.ok").is_file()

    # Clean portable uninstall (remove install & backup directories); user config & SQLite stay preserved
    shutil.rmtree(install_root)
    assert not install_dir.exists()
    assert json.loads(user_cfg.read_text(encoding="utf-8"))["custom_user_flag"] == "keep-across-upgrades"
    db_after_uninstall = TankPilotDB(isolated_tankpilot_env["data_dir"] / "tankpilot.db")
    assert db_after_uninstall.get_setting("portable_lifecycle_marker") == "persist-me"
    db_after_uninstall.close()
