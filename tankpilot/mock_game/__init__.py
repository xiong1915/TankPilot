"""TankPilot Mock Tank Game package."""

from tankpilot.mock_game.state import (
    POPUP_SCENES,
    GameMode,
    MockGameConfig,
    MockGameSnapshot,
    MockGameStateMachine,
    MockScene,
)
from tankpilot.mock_game.window import (
    FORBIDDEN_KEYWORDS,
    OCR_REGIONS,
    RECTS,
    REFERENCE_HEIGHT,
    REFERENCE_WIDTH,
    SUPPORTED_RESOLUTIONS,
    TEMPLATE_SPECS,
    WINDOW_TITLE,
    FaultControlPanel,
    MockGameWindow,
    NormalizedRect,
    build_mock_manifest_dict,
    generate_mock_templates,
    render_snapshot_bgr,
)

__all__ = [
    "FORBIDDEN_KEYWORDS",
    "FaultControlPanel",
    "GameMode",
    "MockGameConfig",
    "MockGameSnapshot",
    "MockGameStateMachine",
    "MockGameWindow",
    "MockScene",
    "NormalizedRect",
    "OCR_REGIONS",
    "POPUP_SCENES",
    "RECTS",
    "REFERENCE_HEIGHT",
    "REFERENCE_WIDTH",
    "SUPPORTED_RESOLUTIONS",
    "TEMPLATE_SPECS",
    "WINDOW_TITLE",
    "build_mock_manifest_dict",
    "generate_mock_templates",
    "render_snapshot_bgr",
]
