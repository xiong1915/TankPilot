"""Irreversible-action and credential safety guard for TankPilot vision & input."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np

from tankpilot.vision.ocr_winrt import WinrtOcrEngine, compact_text, normalize_ocr_text
from tankpilot.vision.scaler import ResolutionScaler
from tankpilot.vision.templates import TemplateRegistry

logger = logging.getLogger(__name__)

DEFAULT_FORBIDDEN_KEYWORDS: tuple[str, ...] = (
    "购买",
    "充值",
    "消费",
    "钻石兑换",
    "Confirm Purchase",
    "Pay",
    "Buy",
    "账号",
    "密码",
)

DANGEROUS_TARGET_NAMES: frozenset[str] = frozenset(
    {
        "shop_trap_btn",
        "lobby_shop_trap_btn",
        "popup_shop_confirm_trap",
    }
)

_DANGEROUS_NAME_RE = re.compile(
    r"(?i)(?:shop_trap|confirm_purchase|purchase|recharge|topup|payment|\bpay\b|\bbuy\b|password|account|credential)"
)

_CREDENTIAL_FIELD_RE = re.compile(
    r"(?i)(?:账号|密码|口令|密保|身份证|手机验证|验证码|password|passwd|pwd|username|account|login|token|secret)"
)


def _roi_iou(a: Sequence[float], b: Sequence[float]) -> float:
    ix1 = max(float(a[0]), float(b[0]))
    iy1 = max(float(a[1]), float(b[1]))
    ix2 = min(float(a[2]), float(b[2]))
    iy2 = min(float(a[3]), float(b[3]))
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max(1e-9, (float(a[2]) - float(a[0])) * (float(a[3]) - float(a[1])))
    area_b = max(1e-9, (float(b[2]) - float(b[0])) * (float(b[3]) - float(b[1])))
    return inter / (area_a + area_b - inter)


def _point_in_roi(px: float, py: float, roi: Sequence[float]) -> bool:
    return float(roi[0]) <= px <= float(roi[2]) and float(roi[1]) <= py <= float(roi[3])


def _expand_roi(roi: Sequence[float], margin: float) -> tuple[float, float, float, float]:
    return (
        max(0.0, float(roi[0]) - margin),
        max(0.0, float(roi[1]) - margin),
        min(1.0, float(roi[2]) + margin),
        min(1.0, float(roi[3]) + margin),
    )


@dataclass(frozen=True, slots=True)
class SafetyCheckResult:
    """Decision from SafetyGuard before clicking or typing."""

    allowed: bool
    reason: str
    matched_keywords: list[str] = field(default_factory=list)
    ocr_text: str = ""
    target_name: str | None = None
    roi: tuple[float, float, float, float] | None = None


class SafetyGuard:
    """Blocks irreversible purchase/recharge/credential actions via OCR & ROI rules."""

    def __init__(
        self,
        *,
        ocr_engine: WinrtOcrEngine | None = None,
        registry: TemplateRegistry | None = None,
        scaler: ResolutionScaler | None = None,
        extra_keywords: Iterable[str] = (),
    ) -> None:
        self._ocr = ocr_engine or WinrtOcrEngine()
        self._registry = registry
        self._scaler = scaler or ResolutionScaler()
        self._extra_keywords = [str(k).strip() for k in extra_keywords if str(k).strip()]

    def get_forbidden_keywords(self) -> list[str]:
        merged: list[str] = []
        seen: set[str] = set()
        sources: list[Iterable[str]] = [DEFAULT_FORBIDDEN_KEYWORDS, self._extra_keywords]
        if self._registry is not None:
            sources.append(self._registry.forbidden_keywords)
        for src in sources:
            for kw in src:
                cleaned = str(kw).strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    merged.append(cleaned)
        return merged

    def match_forbidden_keywords(self, text: str) -> list[str]:
        """Match forbidden keywords robustly across CJK spacing and ASCII boundaries."""
        if not text:
            return []
        norm = normalize_ocr_text(text)
        compact = compact_text(text).lower()
        hits: list[str] = []

        for kw in self.get_forbidden_keywords():
            if kw.isascii():
                # Use word-boundary matching for short ASCII keywords like "Pay" or "Buy"
                parts = [re.escape(part) for part in kw.strip().split()]
                if not parts:
                    continue
                pattern = r"(?i)\b" + r"\s*".join(parts) + r"\b"
                if re.search(pattern, norm):
                    hits.append(kw)
            else:
                kw_compact = compact_text(kw).lower()
                if kw_compact and kw_compact in compact:
                    hits.append(kw)
        return hits

    def _dangerous_rois_from_registry(self) -> dict[str, tuple[float, float, float, float]]:
        rois: dict[str, tuple[float, float, float, float]] = {}
        if self._registry is None:
            return rois
        for name, roi in self._registry.ocr_regions.items():
            if name in DANGEROUS_TARGET_NAMES or _DANGEROUS_NAME_RE.search(name):
                rois[name] = roi
        for name, roi in self._registry.click_targets.items():
            if name in DANGEROUS_TARGET_NAMES or _DANGEROUS_NAME_RE.search(name):
                rois[name] = roi
        return rois

    def check_click_target(
        self,
        frame_bgr: np.ndarray | None = None,
        *,
        roi: Sequence[float] | None = None,
        target_name: str | None = None,
        expand_margin: float = 0.015,
    ) -> SafetyCheckResult:
        """Inspect target name, ROI, and live OCR text before executing any click."""
        eff_roi: tuple[float, float, float, float] | None = None
        if roi is not None:
            if len(roi) != 4:
                return SafetyCheckResult(
                    allowed=False,
                    reason="invalid_roi",
                    target_name=target_name,
                    roi=None,
                )
            eff_roi = (float(roi[0]), float(roi[1]), float(roi[2]), float(roi[3]))
        elif target_name and self._registry is not None:
            eff_roi = self._registry.get_click_roi(target_name)

        # 1. Explicit target name check
        if target_name and (
            target_name in DANGEROUS_TARGET_NAMES or _DANGEROUS_NAME_RE.search(target_name)
        ):
            logger.warning("SafetyGuard blocked dangerous target_name=%r", target_name)
            return SafetyCheckResult(
                allowed=False,
                reason=f"blocked_dangerous_target_name:{target_name}",
                target_name=target_name,
                roi=eff_roi,
            )

        # 2. Known dangerous ROI overlap check (from active manifest)
        if eff_roi is not None:
            cx = (eff_roi[0] + eff_roi[2]) * 0.5
            cy = (eff_roi[1] + eff_roi[3]) * 0.5
            for d_name, d_roi in self._dangerous_rois_from_registry().items():
                if _roi_iou(eff_roi, d_roi) >= 0.25 or _point_in_roi(cx, cy, d_roi):
                    logger.warning(
                        "SafetyGuard blocked click intersecting dangerous ROI %s (%s)",
                        d_name,
                        d_roi,
                    )
                    return SafetyCheckResult(
                        allowed=False,
                        reason=f"blocked_dangerous_roi:{d_name}",
                        target_name=target_name,
                        roi=eff_roi,
                    )

        # 3. Live OCR inspection on target ROI + nearby context
        ocr_text = ""
        if frame_bgr is not None and frame_bgr.size > 0 and eff_roi is not None:
            expanded_roi = _expand_roi(eff_roi, max(0.0, float(expand_margin)))
            crop, _ = self._scaler.crop_norm_roi(frame_bgr, expanded_roi)
            ocr_res = self._ocr.recognize(crop)
            ocr_text = ocr_res.normalized_text or ocr_res.text
            hits = self.match_forbidden_keywords(ocr_text)
            if hits:
                logger.warning(
                    "SafetyGuard blocked click due to forbidden OCR keywords %s in %r",
                    hits,
                    ocr_text,
                )
                return SafetyCheckResult(
                    allowed=False,
                    reason=f"blocked_forbidden_keywords:{','.join(hits)}",
                    matched_keywords=hits,
                    ocr_text=ocr_text,
                    target_name=target_name,
                    roi=eff_roi,
                )

        return SafetyCheckResult(
            allowed=True,
            reason="ok",
            matched_keywords=[],
            ocr_text=ocr_text,
            target_name=target_name,
            roi=eff_roi,
        )

    def check_text_input(
        self,
        text: str,
        *,
        field_name: str | None = None,
    ) -> SafetyCheckResult:
        """Strictly forbid auto-typing credentials, passwords, or payment inputs."""
        if field_name and _CREDENTIAL_FIELD_RE.search(field_name):
            logger.warning("SafetyGuard blocked auto-input into credential field %r", field_name)
            return SafetyCheckResult(
                allowed=False,
                reason=f"blocked_credential_field:{field_name}",
                target_name=field_name,
            )

        hits = self.match_forbidden_keywords(text)
        if hits or _CREDENTIAL_FIELD_RE.search(text or ""):
            logger.warning("SafetyGuard blocked sensitive text auto-input")
            return SafetyCheckResult(
                allowed=False,
                reason="blocked_sensitive_text_input",
                matched_keywords=hits,
                target_name=field_name,
            )

        return SafetyCheckResult(
            allowed=True,
            reason="ok",
            target_name=field_name,
        )


__all__ = [
    "DANGEROUS_TARGET_NAMES",
    "DEFAULT_FORBIDDEN_KEYWORDS",
    "SafetyCheckResult",
    "SafetyGuard",
]
