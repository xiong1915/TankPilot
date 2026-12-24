"""TankPilot vision, DPI scaling, hot-reloadable templates, offline OCR, and safety guard."""

from tankpilot.vision.ocr_digits import DigitOcrEngine, DigitOcrResult, DigitToken
from tankpilot.vision.ocr_winrt import (
    OcrResult,
    OcrWord,
    WinrtOcrEngine,
    compact_text,
    normalize_ocr_text,
)
from tankpilot.vision.recognizer import (
    POPUP_SCENE_NAMES,
    HudNumbers,
    RecognitionStats,
    RecognitionStatsSnapshot,
    SceneRecognitionResult,
    SceneRecognizer,
)
from tankpilot.vision.safety_guard import (
    DANGEROUS_TARGET_NAMES,
    DEFAULT_FORBIDDEN_KEYWORDS,
    SafetyCheckResult,
    SafetyGuard,
)
from tankpilot.vision.scaler import (
    ASPECT_TOLERANCE,
    MOCK_SCALED_RESOLUTIONS,
    REFERENCE_HEIGHT,
    REFERENCE_SIZE,
    REFERENCE_WIDTH,
    SUPPORTED_DPI_SCALES,
    TARGET_ASPECT_RATIO,
    VERIFIED_RESOLUTIONS,
    ResolutionCheckResult,
    ResolutionScaler,
)
from tankpilot.vision.templates import (
    ChannelMode,
    SceneSpec,
    SourceMode,
    TemplateEntry,
    TemplateMatchResult,
    TemplateRegistry,
    resolve_templates_root,
)

__all__ = [
    "ASPECT_TOLERANCE",
    "ChannelMode",
    "DANGEROUS_TARGET_NAMES",
    "DEFAULT_FORBIDDEN_KEYWORDS",
    "DigitOcrEngine",
    "DigitOcrResult",
    "DigitToken",
    "HudNumbers",
    "MOCK_SCALED_RESOLUTIONS",
    "OcrResult",
    "OcrWord",
    "POPUP_SCENE_NAMES",
    "REFERENCE_HEIGHT",
    "REFERENCE_SIZE",
    "REFERENCE_WIDTH",
    "RecognitionStats",
    "RecognitionStatsSnapshot",
    "ResolutionCheckResult",
    "ResolutionScaler",
    "SUPPORTED_DPI_SCALES",
    "SafetyCheckResult",
    "SafetyGuard",
    "SceneRecognitionResult",
    "SceneRecognizer",
    "SceneSpec",
    "SourceMode",
    "TARGET_ASPECT_RATIO",
    "TemplateEntry",
    "TemplateMatchResult",
    "TemplateRegistry",
    "VERIFIED_RESOLUTIONS",
    "WinrtOcrEngine",
    "compact_text",
    "normalize_ocr_text",
    "resolve_templates_root",
]
