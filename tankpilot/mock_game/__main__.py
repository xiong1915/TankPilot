"""Module entry point for `python -m tankpilot.mock_game`."""

from __future__ import annotations

import sys

from tankpilot.mock_game.cli import main

if __name__ == "__main__":
    sys.exit(main())
