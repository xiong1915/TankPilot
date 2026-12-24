"""Entrypoint for standalone TankPilot Capture application."""

from __future__ import annotations

import sys
from typing import Sequence

from PySide6.QtWidgets import QApplication

from tankpilot.capture_tool.window import CaptureWindow
from tankpilot.core.config import load_app_config
from tankpilot.core.logging_setup import setup_logging


def main(argv: Sequence[str] | None = None) -> int:
    cfg = load_app_config()
    setup_logging(
        level=cfg.log_level,
        max_bytes=cfg.log_max_bytes,
        backup_count=cfg.log_backup_count,
    )
    app = QApplication.instance() or QApplication(list(argv) if argv is not None else sys.argv)
    win = CaptureWindow(theme=cfg.theme)
    win.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
