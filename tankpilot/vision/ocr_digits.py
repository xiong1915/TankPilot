"""Deterministic OpenCV digit and symbol template matcher (fast HUD OCR fallback)."""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

import cv2
import numpy as np

from tankpilot.vision.scaler import REFERENCE_SIZE

_INT_RE = re.compile(r"([+-]?\d+)")
_RATIO_RE = re.compile(r"(\d+)\s*/\s*(\d+)")


def _imread_gray_utf8(path: Path) -> np.ndarray | None:
    if not path.is_file():
        return None
    raw = np.fromfile(str(path), dtype=np.uint8)
    if raw.size == 0:
        return None
    return cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)


def _tight_trim_gray(gray: np.ndarray) -> np.ndarray:
    """Trim uniform outer margins around the glyph while preserving grayscale anti-aliasing."""
    if gray.size == 0:
        return gray
    border = np.concatenate([gray[0, :], gray[-1, :], gray[:, 0], gray[:, -1]])
    bg = float(np.median(border))
    diff = np.abs(gray.astype(np.int16) - int(round(bg)))
    mask = diff > 25
    ys, xs = np.where(mask)
    if len(xs) == 0 or len(ys) == 0:
        return gray
    return gray[int(ys.min()) : int(ys.max()) + 1, int(xs.min()) : int(xs.max()) + 1].copy()


@dataclass(frozen=True, slots=True)
class DigitToken:
    """Single matched digit/symbol glyph."""

    char: str
    score: float
    bbox: tuple[int, int, int, int]  # (x1, y1, x2, y2) in reference-normalized crop space
    scale: float


@dataclass(frozen=True, slots=True)
class DigitOcrResult:
    """Result from deterministic OpenCV glyph matching."""

    text: str
    tokens: list[DigitToken] = field(default_factory=list)
    confidence: float = 0.0
    duration_ms: float = 0.0
    engine: str = "opencv_digits"


class DigitOcrEngine:
    """Deterministic OpenCV grayscale template matcher for 0-9, '+', and '/' HUD glyphs."""

    def __init__(
        self,
        digit_templates: Mapping[str, Path] | None = None,
        *,
        digits_dir: Path | None = None,
        reference_size: tuple[int, int] = REFERENCE_SIZE,
        scales: tuple[float, ...] = (1.0, 38.0 / 26.0),
        default_threshold: float = 0.80,
    ) -> None:
        self._lock = threading.RLock()
        self.reference_size = (int(reference_size[0]), int(reference_size[1]))
        self.scales = tuple(float(s) for s in scales if s > 0)
        self.default_threshold = float(default_threshold)
        self._raw_templates: dict[str, np.ndarray] = {}
        self._scaled_cache: dict[tuple[str, float], np.ndarray] = {}

        if digit_templates is not None:
            self.load_templates(digit_templates)
        elif digits_dir is not None:
            self.load_from_directory(digits_dir)

    @property
    def loaded_symbols(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._raw_templates.keys()))

    def load_from_directory(self, digits_dir: Path) -> None:
        mapping: dict[str, Path] = {}
        for d in range(10):
            p = digits_dir / f"{d}.png"
            if p.is_file():
                mapping[str(d)] = p
        if (digits_dir / "plus.png").is_file():
            mapping["+"] = digits_dir / "plus.png"
        if (digits_dir / "slash.png").is_file():
            mapping["/"] = digits_dir / "slash.png"
        self.load_templates(mapping)

    def load_templates(self, digit_templates: Mapping[str, Path]) -> None:
        loaded: dict[str, np.ndarray] = {}
        for sym, path in digit_templates.items():
            gray = _imread_gray_utf8(Path(path))
            if gray is None or gray.size == 0:
                continue
            trimmed = _tight_trim_gray(gray)
            if trimmed.size > 0 and float(np.std(trimmed)) > 1.0:
                loaded[str(sym)] = trimmed

        with self._lock:
            self._raw_templates = loaded
            self._scaled_cache.clear()

    def _get_scaled_template(self, sym: str, scale: float) -> np.ndarray | None:
        key = (sym, scale)
        cached = self._scaled_cache.get(key)
        if cached is not None:
            return cached
        base = self._raw_templates.get(sym)
        if base is None:
            return None
        if abs(scale - 1.0) < 1e-4:
            self._scaled_cache[key] = base
            return base
        nh = max(4, int(round(base.shape[0] * scale)))
        nw = max(4, int(round(base.shape[1] * scale)))
        interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
        resized = cv2.resize(base, (nw, nh), interpolation=interp)
        self._scaled_cache[key] = resized
        return resized

    def _normalize_crop_to_reference(
        self,
        crop_bgr: np.ndarray,
        frame_size: tuple[int, int] | None,
    ) -> np.ndarray:
        if frame_size is None:
            return crop_bgr
        fw, fh = int(frame_size[0]), int(frame_size[1])
        ref_w, ref_h = self.reference_size
        if fw <= 0 or fh <= 0 or (fw == ref_w and fh == ref_h):
            return crop_bgr
        ch, cw = crop_bgr.shape[:2]
        target_w = max(1, int(round(cw * (ref_w / float(fw)))))
        target_h = max(1, int(round(ch * (ref_h / float(fh)))))
        if target_w == cw and target_h == ch:
            return crop_bgr
        interp = cv2.INTER_AREA if (fw > ref_w or fh > ref_h) else cv2.INTER_LINEAR
        return cv2.resize(crop_bgr, (target_w, target_h), interpolation=interp)

    def _match_single_scale(
        self,
        gray_padded: np.ndarray,
        symbols: list[str],
        scale: float,
        threshold: float,
    ) -> list[DigitToken]:
        candidates: list[DigitToken] = []
        for sym in symbols:
            tpl = self._get_scaled_template(sym, scale)
            if tpl is None:
                continue
            th, tw = tpl.shape[:2]
            if gray_padded.shape[0] < th or gray_padded.shape[1] < tw:
                continue
            res = cv2.matchTemplate(gray_padded, tpl, cv2.TM_CCOEFF_NORMED)
            ys, xs = np.where(res >= threshold)
            for y, x in zip(ys, xs):
                score = float(res[y, x])
                if not np.isfinite(score):
                    continue
                x1 = max(0, int(x) - 2)
                y1 = max(0, int(y) - 2)
                candidates.append(
                    DigitToken(
                        char=sym,
                        score=score,
                        bbox=(x1, y1, x1 + tw, y1 + th),
                        scale=scale,
                    )
                )

        candidates.sort(key=lambda tok: tok.score, reverse=True)
        kept: list[DigitToken] = []
        for cand in candidates:
            sx, sy, ex, ey = cand.bbox
            overlaps = False
            for existing in kept:
                kx, ky, kex, key_ = existing.bbox
                ix = max(0, min(ex, kex) - max(sx, kx))
                iy = max(0, min(ey, key_) - max(sy, ky))
                if ix > 0 and iy > 0:
                    min_w = max(1, min(ex - sx, kex - kx))
                    if ix > 0.35 * min_w:
                        overlaps = True
                        break
            if not overlaps:
                kept.append(cand)

        kept.sort(key=lambda tok: (tok.bbox[0], tok.bbox[1]))
        return kept

    def recognize(
        self,
        crop_bgr: np.ndarray,
        *,
        frame_size: tuple[int, int] | None = None,
        threshold: float | None = None,
        scales: Sequence[float] | None = None,
    ) -> DigitOcrResult:
        """Recognize ordered digit/symbol tokens from a HUD ROI crop."""
        t0 = time.perf_counter()
        if crop_bgr is None or crop_bgr.size == 0:
            return DigitOcrResult(text="", tokens=[], confidence=0.0, duration_ms=0.0)

        with self._lock:
            if not self._raw_templates:
                return DigitOcrResult(text="", tokens=[], confidence=0.0, duration_ms=0.0)
            symbols = list(self._raw_templates.keys())

        norm_crop = self._normalize_crop_to_reference(crop_bgr, frame_size)
        gray = (
            cv2.cvtColor(norm_crop, cv2.COLOR_BGR2GRAY)
            if norm_crop.ndim == 3
            else norm_crop
        )
        if float(np.std(gray)) < 4.0:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return DigitOcrResult(text="", tokens=[], confidence=0.0, duration_ms=elapsed_ms)

        gray_padded = cv2.copyMakeBorder(gray, 2, 2, 2, 2, cv2.BORDER_REPLICATE)
        eff_thresh = float(self.default_threshold if threshold is None else threshold)
        active_scales = tuple(scales) if scales is not None else self.scales

        # Evaluate each scale independently so small templates don't fracture larger glyphs
        best_tokens: list[DigitToken] = []
        best_rank: tuple[int, float] = (-1, 0.0)
        with self._lock:
            for scale in active_scales:
                tokens = self._match_single_scale(gray_padded, symbols, float(scale), eff_thresh)
                if not tokens:
                    continue
                digit_count = sum(1 for tok in tokens if tok.char.isdigit())
                avg_score = sum(tok.score for tok in tokens) / len(tokens)
                # Prefer scales matching more digits, breaking ties by total score sum
                rank = (digit_count, sum(tok.score for tok in tokens))
                if rank > best_rank and avg_score > 0.0:
                    best_rank = rank
                    best_tokens = tokens

        text = "".join(tok.char for tok in best_tokens)
        conf = float(sum(tok.score for tok in best_tokens) / len(best_tokens)) if best_tokens else 0.0
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return DigitOcrResult(
            text=text,
            tokens=best_tokens,
            confidence=conf,
            duration_ms=elapsed_ms,
        )

    def extract_int(
        self,
        crop_bgr: np.ndarray,
        *,
        frame_size: tuple[int, int] | None = None,
        threshold: float | None = None,
    ) -> int | None:
        res = self.recognize(crop_bgr, frame_size=frame_size, threshold=threshold)
        m = _INT_RE.search(res.text)
        if not m:
            return None
        return int(m.group(1))

    def extract_signed_int(
        self,
        crop_bgr: np.ndarray,
        *,
        frame_size: tuple[int, int] | None = None,
        threshold: float | None = None,
    ) -> int | None:
        res = self.recognize(crop_bgr, frame_size=frame_size, threshold=threshold)
        m = _INT_RE.search(res.text)
        if not m:
            return None
        return int(m.group(1))

    def extract_ratio(
        self,
        crop_bgr: np.ndarray,
        *,
        frame_size: tuple[int, int] | None = None,
        threshold: float | None = None,
    ) -> tuple[int, int] | None:
        res = self.recognize(crop_bgr, frame_size=frame_size, threshold=threshold)
        m = _RATIO_RE.search(res.text)
        if not m:
            return None
        return (int(m.group(1)), int(m.group(2)))

    def extract_timer_seconds(
        self,
        crop_bgr: np.ndarray,
        *,
        frame_size: tuple[int, int] | None = None,
        threshold: float | None = None,
    ) -> float | None:
        """Extract decimal seconds from a timer banner (e.g. 'TIME 02.9s | SCORE 0')."""
        res = self.recognize(crop_bgr, frame_size=frame_size, threshold=threshold)
        digit_tokens = [tok for tok in res.tokens if tok.char.isdigit()]
        if not digit_tokens:
            return None

        groups: list[list[DigitToken]] = [[digit_tokens[0]]]
        for tok in digit_tokens[1:]:
            prev = groups[-1][-1]
            gap = tok.bbox[0] - prev.bbox[2]
            if gap > 40:
                break
            if gap >= 4:
                groups.append([tok])
            else:
                groups[-1].append(tok)

        if len(groups) >= 2:
            whole = "".join(t.char for t in groups[0])
            frac = "".join(t.char for t in groups[1])
            return float(f"{whole}.{frac}")
        return float("".join(t.char for t in groups[0]))


__all__ = [
    "DigitOcrEngine",
    "DigitOcrResult",
    "DigitToken",
]
