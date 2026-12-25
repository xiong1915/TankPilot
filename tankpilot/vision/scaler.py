"""Resolution, aspect-ratio, and DPI coordinate scaling for TankPilot vision."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import cv2
import numpy as np

REFERENCE_WIDTH = 1920
REFERENCE_HEIGHT = 1080
REFERENCE_SIZE: tuple[int, int] = (REFERENCE_WIDTH, REFERENCE_HEIGHT)
TARGET_ASPECT_RATIO = 16.0 / 9.0
ASPECT_TOLERANCE = 0.015

# Explicitly verified 16:9 windowed / borderless resolutions (SPEC §4.5.1 + 175% DPI real-game capture)
VERIFIED_RESOLUTIONS: tuple[tuple[int, int], ...] = (
    (1920, 1080),
    (2560, 1440),
    (2625, 1470),
    (3840, 2160),
)

# Clean 16:9 scaled resolutions permitted ONLY when mock mode is explicitly active
MOCK_SCALED_RESOLUTIONS: tuple[tuple[int, int], ...] = (
    (1280, 720),
    (960, 540),
)

SUPPORTED_DPI_SCALES: tuple[int, ...] = (100, 125, 150, 175, 200)


@dataclass(frozen=True, slots=True)
class ResolutionCheckResult:
    """Validation result for a captured client resolution and display mode."""

    supported: bool
    status: str  # "supported" | "unsupported"
    reason: str
    width: int
    height: int
    scale_x: float
    scale_y: float
    is_16_9: bool
    is_verified: bool
    is_exclusive_fullscreen: bool
    dpi_percent: int | None = None

    @property
    def diagnostic_zh(self) -> str:
        if self.supported:
            if self.is_verified:
                return f"已支持分辨率 {self.width}x{self.height} (16:9)"
            return f"Mock 缩放模式 {self.width}x{self.height} (仅限模拟测试)"
        if self.is_exclusive_fullscreen:
            return "不支持独占全屏模式，请切换为窗口化或无边框窗口模式"
        if not self.is_16_9:
            return f"不支持非 16:9 分辨率 ({self.width}x{self.height})，已安全暂停"
        return f"未支持/未实测分辨率 ({self.width}x{self.height})，已安全暂停"


def _clamp_norm(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


class ResolutionScaler:
    """Maps between normalized [0,1] ROIs, 1920x1080 reference pixels, and physical client pixels."""

    def __init__(
        self,
        reference_size: tuple[int, int] = REFERENCE_SIZE,
        *,
        allow_mock_scaled: bool = False,
    ) -> None:
        ref_w, ref_h = int(reference_size[0]), int(reference_size[1])
        if ref_w <= 0 or ref_h <= 0:
            raise ValueError(f"reference_size must be positive, got {reference_size}")
        self.reference_width = ref_w
        self.reference_height = ref_h
        self.reference_size = (ref_w, ref_h)
        self.allow_mock_scaled = bool(allow_mock_scaled)

    def check_resolution(
        self,
        width: int,
        height: int,
        *,
        dpi_percent: int | None = None,
        is_exclusive_fullscreen: bool = False,
        source_mode: str | None = None,
        allow_mock_scaled: bool | None = None,
    ) -> ResolutionCheckResult:
        """Strictly validate whether a frame resolution & mode is supported.

        Untested resolutions, non-16:9 ratios, and exclusive fullscreen modes are
        always rejected as ``status="unsupported"`` so the caller safely pauses.
        """
        w = int(width)
        h = int(height)
        if w <= 0 or h <= 0:
            return ResolutionCheckResult(
                supported=False,
                status="unsupported",
                reason="invalid_dimensions",
                width=w,
                height=h,
                scale_x=0.0,
                scale_y=0.0,
                is_16_9=False,
                is_verified=False,
                is_exclusive_fullscreen=bool(is_exclusive_fullscreen),
                dpi_percent=dpi_percent,
            )

        scale_x = w / float(self.reference_width)
        scale_y = h / float(self.reference_height)
        aspect = w / float(h)
        is_16_9 = abs(aspect - TARGET_ASPECT_RATIO) <= ASPECT_TOLERANCE

        if is_exclusive_fullscreen:
            return ResolutionCheckResult(
                supported=False,
                status="unsupported",
                reason="exclusive_fullscreen_unsupported",
                width=w,
                height=h,
                scale_x=scale_x,
                scale_y=scale_y,
                is_16_9=is_16_9,
                is_verified=False,
                is_exclusive_fullscreen=True,
                dpi_percent=dpi_percent,
            )

        if not is_16_9:
            return ResolutionCheckResult(
                supported=False,
                status="unsupported",
                reason="non_16_9_aspect_ratio",
                width=w,
                height=h,
                scale_x=scale_x,
                scale_y=scale_y,
                is_16_9=False,
                is_verified=False,
                is_exclusive_fullscreen=False,
                dpi_percent=dpi_percent,
            )

        if (w, h) in VERIFIED_RESOLUTIONS:
            return ResolutionCheckResult(
                supported=True,
                status="supported",
                reason="verified_16_9",
                width=w,
                height=h,
                scale_x=scale_x,
                scale_y=scale_y,
                is_16_9=True,
                is_verified=True,
                is_exclusive_fullscreen=False,
                dpi_percent=dpi_percent,
            )

        mock_allowed = (
            self.allow_mock_scaled
            if allow_mock_scaled is None
            else bool(allow_mock_scaled)
        )
        if source_mode == "mock" and allow_mock_scaled is None:
            mock_allowed = True

        if mock_allowed and (w, h) in MOCK_SCALED_RESOLUTIONS:
            return ResolutionCheckResult(
                supported=True,
                status="supported",
                reason="mock_16_9_scaled",
                width=w,
                height=h,
                scale_x=scale_x,
                scale_y=scale_y,
                is_16_9=True,
                is_verified=False,
                is_exclusive_fullscreen=False,
                dpi_percent=dpi_percent,
            )

        return ResolutionCheckResult(
            supported=False,
            status="unsupported",
            reason="untested_resolution",
            width=w,
            height=h,
            scale_x=scale_x,
            scale_y=scale_y,
            is_16_9=True,
            is_verified=False,
            is_exclusive_fullscreen=False,
            dpi_percent=dpi_percent,
        )

    def norm_roi_to_pixels(
        self,
        roi: Sequence[float],
        frame_width: int,
        frame_height: int,
    ) -> tuple[int, int, int, int]:
        """Convert normalized [x1, y1, x2, y2] to clipped integer pixel bbox."""
        if len(roi) != 4:
            raise ValueError(f"Expected 4-element ROI, got {roi!r}")
        fw = max(1, int(frame_width))
        fh = max(1, int(frame_height))
        nx1, ny1, nx2, ny2 = (_clamp_norm(v) for v in roi)
        if nx2 < nx1:
            nx1, nx2 = nx2, nx1
        if ny2 < ny1:
            ny1, ny2 = ny2, ny1

        px1 = max(0, min(fw - 1, int(round(nx1 * fw))))
        py1 = max(0, min(fh - 1, int(round(ny1 * fh))))
        px2 = max(px1 + 1, min(fw, int(round(nx2 * fw))))
        py2 = max(py1 + 1, min(fh, int(round(ny2 * fh))))
        return (px1, py1, px2, py2)

    def norm_roi_to_reference(self, roi: Sequence[float]) -> tuple[int, int, int, int]:
        return self.norm_roi_to_pixels(roi, self.reference_width, self.reference_height)

    def pixels_to_norm_roi(
        self,
        box: Sequence[int | float],
        frame_width: int,
        frame_height: int,
    ) -> tuple[float, float, float, float]:
        """Convert pixel [x1, y1, x2, y2] back to normalized [0.0, 1.0] coordinates."""
        if len(box) != 4:
            raise ValueError(f"Expected 4-element bbox, got {box!r}")
        fw = float(max(1, int(frame_width)))
        fh = float(max(1, int(frame_height)))
        return (
            _clamp_norm(float(box[0]) / fw),
            _clamp_norm(float(box[1]) / fh),
            _clamp_norm(float(box[2]) / fw),
            _clamp_norm(float(box[3]) / fh),
        )

    def crop_norm_roi(
        self,
        frame: np.ndarray,
        roi: Sequence[float],
    ) -> tuple[np.ndarray, tuple[int, int, int, int]]:
        """Crop a normalized ROI from a BGR/gray image safely."""
        if frame is None or frame.size == 0:
            raise ValueError("Cannot crop from empty frame")
        fh, fw = frame.shape[:2]
        px1, py1, px2, py2 = self.norm_roi_to_pixels(roi, fw, fh)
        return frame[py1:py2, px1:px2], (px1, py1, px2, py2)

    def resize_to_reference(
        self,
        frame: np.ndarray,
        target_size: tuple[int, int] | None = None,
    ) -> tuple[np.ndarray, float, float]:
        """Normalize frame to reference size for template matching.

        High-resolution frames (> reference) are downsampled using ``cv2.INTER_AREA``;
        smaller mock-scaled frames are upsampled with ``cv2.INTER_LINEAR``.
        Returns ``(resized_frame, scale_x_to_physical, scale_y_to_physical)``.
        """
        if frame is None or frame.size == 0:
            raise ValueError("Cannot resize empty frame")
        orig_h, orig_w = frame.shape[:2]
        tw, th = target_size or self.reference_size
        if orig_w == tw and orig_h == th:
            return frame, 1.0, 1.0

        if orig_w > tw or orig_h > th:
            interp = cv2.INTER_AREA
        else:
            interp = cv2.INTER_LINEAR
        resized = cv2.resize(frame, (tw, th), interpolation=interp)
        return resized, orig_w / float(tw), orig_h / float(th)

    def map_box_to_physical(
        self,
        box_ref: Sequence[float],
        frame_width: int,
        frame_height: int,
    ) -> tuple[int, int, int, int]:
        """Map a [x1, y1, x2, y2] box in reference pixels back to physical client pixels."""
        if len(box_ref) != 4:
            raise ValueError(f"Expected 4-element bbox, got {box_ref!r}")
        fw = max(1, int(frame_width))
        fh = max(1, int(frame_height))
        sx = fw / float(self.reference_width)
        sy = fh / float(self.reference_height)
        x1 = max(0, min(fw - 1, int(round(float(box_ref[0]) * sx))))
        y1 = max(0, min(fh - 1, int(round(float(box_ref[1]) * sy))))
        x2 = max(x1 + 1, min(fw, int(round(float(box_ref[2]) * sx))))
        y2 = max(y1 + 1, min(fh, int(round(float(box_ref[3]) * sy))))
        return (x1, y1, x2, y2)

    def map_point_to_physical(
        self,
        x_ref: float,
        y_ref: float,
        frame_width: int,
        frame_height: int,
    ) -> tuple[int, int]:
        """Map a single point from reference pixels back to physical client pixels."""
        fw = max(1, int(frame_width))
        fh = max(1, int(frame_height))
        sx = fw / float(self.reference_width)
        sy = fh / float(self.reference_height)
        px = max(0, min(fw - 1, int(round(float(x_ref) * sx))))
        py = max(0, min(fh - 1, int(round(float(y_ref) * sy))))
        return (px, py)

    def roi_center_pixels(
        self,
        roi: Sequence[float],
        frame_width: int,
        frame_height: int,
    ) -> tuple[int, int]:
        px1, py1, px2, py2 = self.norm_roi_to_pixels(roi, frame_width, frame_height)
        return ((px1 + px2) // 2, (py1 + py2) // 2)


__all__ = [
    "ASPECT_TOLERANCE",
    "MOCK_SCALED_RESOLUTIONS",
    "REFERENCE_HEIGHT",
    "REFERENCE_SIZE",
    "REFERENCE_WIDTH",
    "ResolutionCheckResult",
    "ResolutionScaler",
    "SUPPORTED_DPI_SCALES",
    "TARGET_ASPECT_RATIO",
    "VERIFIED_RESOLUTIONS",
]
