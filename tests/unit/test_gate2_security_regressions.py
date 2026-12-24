"""Gate 2 security & lifecycle regression tests."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from tankpilot.core.license_gate import LicenseCheckError, reset_license_gate
from tankpilot.engine.input_ctrl import Win32SendInputAdapter


def test_win32_send_input_adapter_blocks_when_unlicensed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Low-level Win32SendInputAdapter must fail-closed when unlicensed."""
    monkeypatch.delenv("TANKPILOT_ALLOW_TEST_BYPASS", raising=False)
    reset_license_gate()

    sent_calls: list[int] = []
    adapter = Win32SendInputAdapter(
        send_input_fn=lambda count, _arr, _cb: (sent_calls.append(count), count)[1],
        get_last_error_fn=lambda: 0,
        client_to_screen_fn=lambda _hwnd, x, y: (x, y),
        virtual_bounds_fn=lambda: (0, 0, 1920, 1080),
        uipi_check_fn=lambda _hwnd: (True, ""),
    )

    with pytest.raises(LicenseCheckError):
        adapter.mouse_move_client(123, 50, 50)
    with pytest.raises(LicenseCheckError):
        adapter.mouse_down_client(123, 50, 50)
    with pytest.raises(LicenseCheckError):
        adapter.key_down(123, 0x20, "space")

    assert sent_calls == []


def test_app_main_spawns_zero_background_threads_on_eula_reject(
    isolated_tankpilot_env: dict,
) -> None:
    """Rejecting cold-start EULA in app.main must not spawn background worker threads."""
    code = (
        "import threading\n"
        "from PySide6.QtWidgets import QDialog\n"
        "from tankpilot.ui.eula_dialog import EulaDialog\n"
        "from tankpilot.ui import app as ui_app\n"
        "EulaDialog.exec = lambda self: int(QDialog.DialogCode.Rejected)\n"
        "before = {t.name for t in threading.enumerate()}\n"
        "rc = ui_app.main([])\n"
        "after = {t.name for t in threading.enumerate()}\n"
        "extra = sorted(after - before)\n"
        "assert rc == 0, f'unexpected rc={rc}'\n"
        "assert not extra, f'spawned background threads on EULA reject: {extra}'\n"
    )
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
