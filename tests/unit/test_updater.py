"""Unit tests for Ed25519 UpdateManager, integrity verification, and update_helper rollback."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from tankpilot.core.crypto import (
    generate_ed25519_keypair,
    public_key_to_b64u,
    sign_canonical_json,
)
from tankpilot.core.db import TankPilotDB
from tankpilot.licensing.updater import (
    UpdateConsentRequiredError,
    UpdateIntegrityError,
    UpdateManager,
    UpdateVerificationError,
)


def _build_zip_bytes(entries: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(name, data)
    return buf.getvalue()


def _sign_update_manifest(
    priv_key,
    *,
    version: str = "0.2.0",
    version_code: int = 200,
    min_supported_version_code: int = 100,
    channel: str = "stable",
    download_url: str = "https://downloads.tankpilot.example/TankPilot-0.2.0.zip",
    zip_bytes: bytes = b"dummy-zip",
    sha256_override: str | None = None,
    size_override: int | None = None,
) -> dict:
    payload = {
        "schema_version": 1,
        "channel": channel,
        "version": version,
        "version_code": version_code,
        "min_supported_version_code": min_supported_version_code,
        "download_url": download_url,
        "sha256": sha256_override or hashlib.sha256(zip_bytes).hexdigest(),
        "size_bytes": size_override if size_override is not None else len(zip_bytes),
        "changelog_md": f"- Release {version}",
        "published_at": "2026-12-24T10:00:00Z",
    }
    return {
        "payload": payload,
        "signature_b64": sign_canonical_json(priv_key, payload),
    }


def test_update_manifest_signature_key_isolation_and_downgrade_checks() -> None:
    update_priv, update_pub = generate_ed25519_keypair()
    license_priv, _license_pub = generate_ed25519_keypair()

    mgr = UpdateManager(
        update_public_key_b64=public_key_to_b64u(update_pub),
        current_version_code=100,
        current_version="0.1.0",
        channel="stable",
    )

    valid_manifest = _sign_update_manifest(update_priv)
    verified = mgr.verify_manifest(valid_manifest)
    assert verified.version == "0.2.0"
    assert mgr.has_update(verified) is True

    # 1. Tampered payload -> rejected
    tampered = json.loads(json.dumps(valid_manifest))
    tampered["payload"]["download_url"] = "https://evil.example/payload.zip"
    with pytest.raises(UpdateVerificationError) as exc_tamper:
        mgr.verify_manifest(tampered)
    assert exc_tamper.value.code == "UPDATE_INVALID_SIGNATURE"

    # 2. Signed with LICENSE keypair instead of independent UPDATE keypair -> rejected!
    license_signed = _sign_update_manifest(license_priv)
    with pytest.raises(UpdateVerificationError) as exc_wrong_key:
        mgr.verify_manifest(license_signed)
    assert exc_wrong_key.value.code == "UPDATE_INVALID_SIGNATURE"

    # 3. Downgrade rejection (version_code < current_version_code)
    downgrade_manifest = _sign_update_manifest(
        update_priv, version="0.0.9", version_code=99, min_supported_version_code=50
    )
    with pytest.raises(UpdateVerificationError) as exc_dg:
        mgr.verify_manifest(downgrade_manifest)
    assert exc_dg.value.code == "UPDATE_DOWNGRADE_REJECTED"

    # 4. Current version older than min_supported_version_code -> rejected
    unsupported_manifest = _sign_update_manifest(
        update_priv, version="0.3.0", version_code=300, min_supported_version_code=150
    )
    with pytest.raises(UpdateVerificationError) as exc_min:
        mgr.verify_manifest(unsupported_manifest)
    assert exc_min.value.code == "UPDATE_VERSION_UNSUPPORTED"

    # 5. Channel mismatch -> rejected
    beta_manifest = _sign_update_manifest(update_priv, channel="beta")
    with pytest.raises(UpdateVerificationError) as exc_chan:
        mgr.verify_manifest(beta_manifest)
    assert exc_chan.value.code == "UPDATE_CHANNEL_MISMATCH"

    # 6. Plain HTTP download_url rejected unless localhost allowed
    http_manifest = _sign_update_manifest(
        update_priv, download_url="http://downloads.tankpilot.example/update.zip"
    )
    with pytest.raises(UpdateVerificationError) as exc_http:
        mgr.verify_manifest(http_manifest)
    assert exc_http.value.code == "UPDATE_INSECURE_URL"


def test_update_download_sha256_size_and_zipslip_rejected_before_extract() -> None:
    update_priv, update_pub = generate_ed25519_keypair()
    good_zip = _build_zip_bytes({"version.txt": "0.2.0"})

    # SHA-256 mismatch
    bad_sha_manifest = _sign_update_manifest(
        update_priv,
        zip_bytes=good_zip,
        sha256_override="0" * 64,
    )
    mgr = UpdateManager(
        update_public_key_b64=public_key_to_b64u(update_pub),
        current_version_code=100,
        current_version="0.1.0",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=good_zip)),
    )
    with pytest.raises(UpdateIntegrityError) as exc_sha:
        mgr.download_and_stage(bad_sha_manifest)
    assert exc_sha.value.code == "UPDATE_SHA256_MISMATCH"
    assert not (mgr.staging_dir / "0.2.0" / "app").exists()

    # Size mismatch
    bad_size_manifest = _sign_update_manifest(
        update_priv,
        zip_bytes=good_zip,
        size_override=len(good_zip) + 10,
    )
    with pytest.raises(UpdateIntegrityError) as exc_size:
        mgr.download_and_stage(bad_size_manifest)
    assert exc_size.value.code == "UPDATE_SIZE_MISMATCH"
    assert not (mgr.staging_dir / "0.2.0" / "app").exists()

    # ZipSlip traversal entry rejected
    traversal_zip = _build_zip_bytes({"../evil.txt": "pwned"})
    traversal_manifest = _sign_update_manifest(update_priv, zip_bytes=traversal_zip)
    mgr_zip = UpdateManager(
        update_public_key_b64=public_key_to_b64u(update_pub),
        current_version_code=100,
        current_version="0.1.0",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=traversal_zip)),
    )
    with pytest.raises(UpdateIntegrityError) as exc_slip:
        mgr_zip.download_and_stage(traversal_manifest)
    assert exc_slip.value.code == "UPDATE_ZIP_TRAVERSAL"


@pytest.mark.parametrize("scenario", ["success", "crash", "timeout"])
def test_update_helper_swap_and_automatic_rollback_preserves_user_data(
    scenario: str,
    tmp_path: Path,
    isolated_tankpilot_env: dict[str, Path],
) -> None:
    update_priv, update_pub = generate_ed25519_keypair()

    # Seed user config & SQLite data in isolated APPDATA / LOCALAPPDATA
    user_cfg_file = isolated_tankpilot_env["config_dir"] / "config.json"
    user_cfg_file.write_text('{"theme":"dark","custom_marker":"keep-me"}\n', encoding="utf-8")
    db = TankPilotDB()
    db.set_setting("user_marker", "preserve-across-updates")
    db.close()

    # Current v0.1.0 install dir
    install_dir = tmp_path / "app_install"
    install_dir.mkdir(parents=True)
    (install_dir / "version.txt").write_text("0.1.0", encoding="utf-8")
    (install_dir / "TankPilotApp.py").write_text(
        "import sys; sys.exit(0)\n", encoding="utf-8"
    )

    # New v0.2.0 payload depending on scenario
    if scenario == "success":
        new_app_script = (
            "import os, pathlib, sys\n"
            "if '--post-update-check' in sys.argv:\n"
            "    hf = pathlib.Path(os.environ['TANKPILOT_UPDATE_HEALTH_FILE'])\n"
            "    hf.parent.mkdir(parents=True, exist_ok=True)\n"
            "    hf.write_text('ok', encoding='utf-8')\n"
            "sys.exit(0)\n"
        )
    elif scenario == "crash":
        new_app_script = "import sys; sys.exit(42)\n"
    else:
        # Hangs without writing health file to simulate startup freeze -> timeout rollback
        new_app_script = "import time; time.sleep(10)\n"

    zip_bytes = _build_zip_bytes(
        {
            "TankPilot/version.txt": "0.2.0",
            "TankPilot/TankPilotApp.py": new_app_script,
        }
    )
    manifest = _sign_update_manifest(
        update_priv,
        version="0.2.0",
        version_code=200,
        zip_bytes=zip_bytes,
    )

    mgr = UpdateManager(
        update_public_key_b64=public_key_to_b64u(update_pub),
        current_version_code=100,
        current_version="0.1.0",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=zip_bytes)),
    )
    staged = mgr.download_and_stage(manifest)
    assert (staged.staged_app_dir / "version.txt").read_text(encoding="utf-8") == "0.2.0"

    # Must refuse without explicit user confirmation
    with pytest.raises(UpdateConsentRequiredError):
        mgr.apply_staged_update(
            staged,
            install_dir=install_dir,
            target_exe=install_dir / "TankPilotApp.py",
            user_confirmed=False,
        )

    proc = mgr.apply_staged_update(
        staged,
        install_dir=install_dir,
        target_exe=install_dir / "TankPilotApp.py",
        user_confirmed=True,
        parent_pid=0,  # Already exited simulation
        health_timeout_seconds=1.2 if scenario == "timeout" else 5.0,
    )
    rc = proc.wait(timeout=15)

    if scenario == "success":
        assert rc == 0
        assert (install_dir / "version.txt").read_text(encoding="utf-8") == "0.2.0"
        assert (mgr.updates_dir / "health_0.2.0.ok").exists()
        assert (tmp_path / "backup_0.1.0" / "version.txt").read_text(encoding="utf-8") == "0.1.0"
    else:
        assert rc != 0
        # Automatic rollback restored v0.1.0!
        assert (install_dir / "version.txt").read_text(encoding="utf-8") == "0.1.0"

    # User config & SQLite database remain completely intact in all scenarios
    assert json.loads(user_cfg_file.read_text(encoding="utf-8"))["custom_marker"] == "keep-me"
    db_after = TankPilotDB()
    assert db_after.get_setting("user_marker") == "preserve-across-updates"
    db_after.close()


def test_frozen_onedir_copies_helper_exe_outside_install_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    import sys

    update_priv, update_pub = generate_ed25519_keypair()
    zip_bytes = _build_zip_bytes(
        {
            "TankPilot/TankPilot.exe": b"new-exe",
            "TankPilot/version.txt": "0.2.0",
        }
    )
    manifest = _sign_update_manifest(
        update_priv,
        version="0.2.0",
        version_code=200,
        zip_bytes=zip_bytes,
    )

    install_dir = tmp_path / "ProgramFiles" / "TankPilot"
    install_dir.mkdir(parents=True)
    frozen_exe = install_dir / "TankPilot.exe"
    frozen_exe.write_bytes(b"old-exe")
    bundled_helper = install_dir / "TankPilotUpdateHelper.exe"
    bundled_helper.write_bytes(b"helper-exe-binary")

    updates_dir = tmp_path / "localappdata" / "updates"
    mgr = UpdateManager(
        update_public_key_b64=public_key_to_b64u(update_pub),
        current_version_code=100,
        current_version="0.1.0",
        updates_dir=updates_dir,
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=zip_bytes)),
    )
    staged = mgr.download_and_stage(manifest)

    spawned: list[tuple[list[str], dict]] = []

    class _DummyPopen:
        pass

    def _fake_popen(cmd, **kwargs):
        spawned.append((cmd, kwargs))
        return _DummyPopen()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(frozen_exe))
    monkeypatch.setattr(subprocess, "Popen", _fake_popen)

    mgr.apply_staged_update(
        staged,
        install_dir=install_dir,
        target_exe=frozen_exe,
        user_confirmed=True,
        parent_pid=4321,
    )

    copied_helper = updates_dir / "TankPilotUpdateHelper.exe"
    assert copied_helper.exists()
    assert copied_helper.read_bytes() == b"helper-exe-binary"
    assert len(spawned) == 1
    cmd, kwargs = spawned[0]
    assert cmd[0] == str(copied_helper)
    assert "update_helper.py" not in " ".join(cmd)
    assert "--parent-pid" in cmd and "4321" in cmd
    assert "--install-dir" in cmd and str(install_dir.resolve()) in cmd
    assert "--staged-dir" in cmd and str(staged.staged_app_dir.resolve()) in cmd
    assert "--backup-dir" in cmd and str((install_dir.parent / "backup_0.1.0").resolve()) in cmd
    assert "--target-exe" in cmd and str(frozen_exe.resolve()) in cmd
    assert "--new-version" in cmd and "0.2.0" in cmd
    assert "--health-file" in cmd and str(updates_dir / "health_0.2.0.ok") in cmd
    assert kwargs["cwd"] == str(updates_dir)

