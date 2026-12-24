"""CLI entry point for TankPilot Mock Tank Game."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from tankpilot.mock_game.state import MockGameConfig, MockGameStateMachine
from tankpilot.mock_game.window import (
    REFERENCE_HEIGHT,
    REFERENCE_WIDTH,
    MockGameWindow,
    ensure_qapp,
    generate_mock_templates,
)


def parse_resolution(value: str) -> tuple[int, int]:
    """Parse a WxH string like '1920x1080' and validate 16:9 ratio."""
    cleaned = value.strip().lower()
    if "x" not in cleaned:
        raise argparse.ArgumentTypeError(f"Resolution must be WxH (e.g. 1920x1080), got {value!r}")
    parts = cleaned.split("x", 1)
    try:
        width = int(parts[0])
        height = int(parts[1])
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid resolution integers in {value!r}") from exc
    if width <= 0 or height <= 0 or round(width * 9) != round(height * 16):
        raise argparse.ArgumentTypeError(f"Resolution must be positive 16:9, got {width}x{height}")
    return (width, height)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tankpilot-mock",
        description="Launch the TankPilot Mock Tank Game environment [MOCK].",
    )
    parser.add_argument(
        "--resolution",
        type=parse_resolution,
        default=(REFERENCE_WIDTH, REFERENCE_HEIGHT),
        help="Client resolution WxH (16:9, e.g. 1920x1080, 2560x1440, 3840x2160, 1280x720).",
    )
    parser.add_argument(
        "--borderless",
        action="store_true",
        help="Use borderless frameless window mode.",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Enable fast battle/matchmaking timing for automated tests.",
    )
    parser.add_argument(
        "--fault-panel",
        action="store_true",
        help="Show floating fault-injection & resolution control panel.",
    )
    parser.add_argument(
        "--generate-templates",
        type=Path,
        default=None,
        metavar="DIR",
        help="Generate deterministic 1920x1080 mock PNG templates + manifest.json into DIR and exit.",
    )
    parser.add_argument(
        "--offscreen",
        action="store_true",
        help="Run Qt with QT_QPA_PLATFORM=offscreen (useful for headless template generation).",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    app = ensure_qapp(offscreen=args.offscreen or args.generate_templates is not None)

    if args.generate_templates is not None:
        manifest_path = generate_mock_templates(args.generate_templates)
        print(f"Generated mock templates and manifest at: {manifest_path}")
        return 0

    config = MockGameConfig.from_env(fast_mode=True if args.fast else None)
    sm = MockGameStateMachine(config=config)
    win = MockGameWindow(
        state_machine=sm,
        resolution=args.resolution,
        borderless=args.borderless,
    )
    win.show()
    if args.fault_panel:
        win.open_fault_panel()
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(main())
