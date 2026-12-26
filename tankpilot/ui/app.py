"""Desktop application entry point for TankPilot.

Enforces:
1. `--post-update-check`: fast DB/core verification, writes health_<version>.ok, exits 0.
2. Per-Monitor V2 DPI awareness before QApplication creation.
3. Mandatory cold-start EulaDialog BEFORE MainWindow creation or starting any
   LicensePoller / CaptureManager / TaskRunner background thread.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from tankpilot import VERSION_CODE, __version__
from tankpilot.core.config import load_app_config
from tankpilot.core.db import TankPilotDB
from tankpilot.core.logging_setup import setup_logging, shutdown_logging
from tankpilot.core.paths import get_paths


def _enable_dpi_awareness_before_qt() -> bool:
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
        return bool(user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)))
    except Exception:
        return False


def run_post_update_check(
    *,
    health_file: Path | None = None,
    version: str | None = None,
) -> int:
    """Verify core paths + SQLite schema initialization and write post-update health marker."""
    paths = get_paths(ensure_dirs=True)
    cfg = load_app_config(paths.config_file)
    setup_logging(
        level=cfg.log_level,
        log_dir=paths.logs_dir,
        max_bytes=cfg.log_max_bytes,
        backup_count=cfg.log_backup_count,
    )
    db = TankPilotDB(paths.db_path)
    try:
        schema_ver = db.get_schema_version()
        tables = db.list_tables()
        if schema_ver < 1 or "consent_records" not in tables:
            return 2

        target_ver = (
            (version or os.environ.get("TANKPILOT_POST_UPDATE_VERSION") or __version__).strip()
            or __version__
        )
        env_health = os.environ.get("TANKPILOT_UPDATE_HEALTH_FILE", "").strip()
        target_health = (
            Path(health_file)
            if health_file is not None
            else (Path(env_health) if env_health else (paths.updates_dir / f"health_{target_ver}.ok"))
        )
        target_health.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "ok": True,
            "version": target_ver,
            "version_code": VERSION_CODE,
            "schema_version": schema_ver,
            "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        target_health.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0
    finally:
        db.close()
        shutdown_logging()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TankPilot 巅峰坦克助手")
    parser.add_argument(
        "--post-update-check",
        action="store_true",
        help="Verify core/DB startup after auto-update swap and write health marker",
    )
    parser.add_argument(
        "--mock-game",
        action="store_true",
        help="Launch standalone Mock Game Window for local testing",
    )
    parser.add_argument(
        "--theme",
        choices=("dark", "light"),
        default=None,
        help="Override UI theme for this session",
    )
    return parser.parse_args(argv)


def _acquire_single_instance_mutex() -> int | None:
    """Acquire a per-user Windows named mutex to prevent dual TankPilot instances."""
    if sys.platform != "win32":
        return None
    if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
        return None
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, "Local\\TankPilotMainInstanceMutex")
        if not handle:
            return None
        ERROR_ALREADY_EXISTS = 183
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_bool
            kernel32.CloseHandle(handle)
            return 0
        return int(handle)
    except Exception:
        return None


def _release_single_instance_mutex(handle: int | None) -> None:
    if not handle or sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool
        kernel32.CloseHandle(ctypes.c_void_p(handle))
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.post_update_check:
        return run_post_update_check()

    if args.mock_game:
        _enable_dpi_awareness_before_qt()
        from tankpilot.mock_game.cli import main as mock_main

        return int(mock_main([]))

    _enable_dpi_awareness_before_qt()

    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
    from tankpilot.ui.eula_dialog import EulaDialog
    from tankpilot.ui.main_window import MainWindow
    from tankpilot.ui.theme import apply_theme, load_app_icon
    from tankpilot.ui.viewmodels import TankPilotController

    app = QApplication.instance()
    owns_app = False
    if app is None:
        app = QApplication(sys.argv[:1])
        owns_app = True

    mutex_handle = _acquire_single_instance_mutex()
    if mutex_handle == 0:
        QMessageBox.information(
            None,
            "TankPilot 已在运行",
            "检测到 TankPilot 巅峰坦克助手已经打开。\n\n请直接切换到已打开的窗口，或先关闭旧窗口再重新打开，避免双开导致冲突。",
        )
        return 0

    paths = get_paths(ensure_dirs=True)
    cfg = load_app_config(paths.config_file)
    if args.theme:
        cfg.theme = args.theme  # type: ignore[assignment]

    setup_logging(
        level=cfg.log_level,
        log_dir=paths.logs_dir,
        max_bytes=cfg.log_max_bytes,
        backup_count=cfg.log_backup_count,
    )

    app.setApplicationName("TankPilot")
    app.setApplicationVersion(__version__)
    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    apply_theme(app, cfg.theme)

    # Construct controller WITHOUT starting any poller/capture/runner threads
    controller = TankPilotController(paths=paths, app_config=cfg)
    try:
        eula = EulaDialog(
            controller.terms_service,
            app_version=__version__,
            theme_mode=cfg.theme,
            fetch_remote=True,
        )
        if eula.exec() != int(QDialog.DialogCode.Accepted):
            controller.shutdown()
            shutdown_logging()
            return 0

        # Only AFTER explicit EULA acceptance do we start runtime services & show MainWindow
        controller.start_runtime_services()
        window = MainWindow(controller)
        if owns_app:
            controller.quit_requested.connect(app.quit)
        window.show()
        if owns_app:
            return int(app.exec())
        return 0
    finally:
        controller.shutdown()
        shutdown_logging()
        _release_single_instance_mutex(mutex_handle)


if __name__ == "__main__":
    raise SystemExit(main())
