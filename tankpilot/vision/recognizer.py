"""Scene recognition, HUD dual-engine OCR, confidence management, and stats."""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np

from tankpilot.vision.ocr_digits import DigitOcrEngine
from tankpilot.vision.ocr_winrt import WinrtOcrEngine, normalize_ocr_text
from tankpilot.vision.safety_guard import SafetyCheckResult, SafetyGuard
from tankpilot.vision.scaler import ResolutionCheckResult, ResolutionScaler
from tankpilot.vision.templates import (
    ChannelMode,
    SourceMode,
    TemplateMatchResult,
    TemplateRegistry,
)

logger = logging.getLogger(__name__)

_INT_RE = re.compile(r"([+-]?\d+)")
_RATIO_RE = re.compile(r"(\d+)\s*/\s*(\d+)")
_TIMER_RE = re.compile(r"(\d+(?:\.\d+)?)\s*s\b", re.IGNORECASE)

POPUP_SCENE_NAMES: frozenset[str] = frozenset(
    {
        "POPUP_UNKNOWN",
        "POPUP_NETWORK_ERROR",
        "POPUP_SHOP_GUARD",
    }
)


@dataclass(frozen=True, slots=True)
class RecognitionStatsSnapshot:
    """Point-in-time recognition and OCR latency/unknown metrics."""

    frames_processed: int
    unknown_count: int
    ocr_calls: int
    avg_recognize_ms: float
    avg_ocr_ms: float
    last_recognize_ms: float
    last_ocr_ms: float


class RecognitionStats:
    """Thread-safe performance tracker for SceneRecognizer."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frames_processed = 0
        self._unknown_count = 0
        self._ocr_calls = 0
        self._total_recognize_ms = 0.0
        self._total_ocr_ms = 0.0
        self._last_recognize_ms = 0.0
        self._last_ocr_ms = 0.0

    def record_recognize(self, duration_ms: float, *, is_unknown: bool) -> None:
        with self._lock:
            self._frames_processed += 1
            if is_unknown:
                self._unknown_count += 1
            self._total_recognize_ms += float(duration_ms)
            self._last_recognize_ms = float(duration_ms)

    def record_ocr(self, duration_ms: float) -> None:
        with self._lock:
            self._ocr_calls += 1
            self._total_ocr_ms += float(duration_ms)
            self._last_ocr_ms = float(duration_ms)

    def snapshot(self) -> RecognitionStatsSnapshot:
        with self._lock:
            avg_rec = (
                self._total_recognize_ms / self._frames_processed
                if self._frames_processed > 0
                else 0.0
            )
            avg_ocr = (
                self._total_ocr_ms / self._ocr_calls if self._ocr_calls > 0 else 0.0
            )
            return RecognitionStatsSnapshot(
                frames_processed=self._frames_processed,
                unknown_count=self._unknown_count,
                ocr_calls=self._ocr_calls,
                avg_recognize_ms=avg_rec,
                avg_ocr_ms=avg_ocr,
                last_recognize_ms=self._last_recognize_ms,
                last_ocr_ms=self._last_ocr_ms,
            )

    def reset(self) -> None:
        with self._lock:
            self._frames_processed = 0
            self._unknown_count = 0
            self._ocr_calls = 0
            self._total_recognize_ms = 0.0
            self._total_ocr_ms = 0.0
            self._last_recognize_ms = 0.0
            self._last_ocr_ms = 0.0


@dataclass(frozen=True, slots=True)
class HudNumbers:
    """Parsed HUD counters and settlement metrics."""

    gold: int | None = None
    exp: int | None = None
    daily_done: int | None = None
    daily_total: int | None = None
    hp: int | None = None
    hp_max: int | None = None
    battle_timer_s: float | None = None
    settlement_result: str | None = None
    settlement_gold_delta: int | None = None
    settlement_exp_delta: int | None = None
    ocr_engine_used: str = "winrt"
    ocr_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class SceneRecognitionResult:
    """Full output of SceneRecognizer.recognize_scene()."""

    scene: str
    confidence: float
    source_mode: SourceMode
    is_popup: bool
    is_unknown: bool
    resolution_check: ResolutionCheckResult
    template_matches: dict[str, TemplateMatchResult] = field(default_factory=dict)
    hud: HudNumbers | None = None
    recognize_ms: float = 0.0
    ocr_ms: float = 0.0
    reason: str = "ok"


class SceneRecognizer:
    """Coordinates resolution scaling, hot-reloadable templates, dual OCR, and SafetyGuard."""

    def __init__(
        self,
        *,
        source_mode: SourceMode = "mock",
        templates_root: Path | None = None,
        manifest_path: Path | None = None,
        registry: TemplateRegistry | None = None,
        scaler: ResolutionScaler | None = None,
        winrt_ocr: WinrtOcrEngine | None = None,
        digit_ocr: DigitOcrEngine | None = None,
        channel: ChannelMode = "bgr",
        allow_mock_scaled: bool | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.registry = registry or TemplateRegistry(
            source_mode=source_mode,
            templates_root=templates_root,
            manifest_path=manifest_path,
        )
        eff_allow_mock = (
            (self.registry.source_mode == "mock")
            if allow_mock_scaled is None
            else bool(allow_mock_scaled)
        )
        self.scaler = scaler or ResolutionScaler(
            self.registry.reference_size,
            allow_mock_scaled=eff_allow_mock,
        )
        self.winrt_ocr = winrt_ocr or WinrtOcrEngine()
        self.digit_ocr = digit_ocr or DigitOcrEngine(
            self.registry.digit_templates,
            reference_size=self.registry.reference_size,
        )
        self.safety_guard = SafetyGuard(
            ocr_engine=self.winrt_ocr,
            registry=self.registry,
            scaler=self.scaler,
        )
        self.channel: ChannelMode = channel
        self.stats = RecognitionStats()
        self._synced_reload_count = self.registry.reload_count

    def _sync_after_reload(self) -> None:
        with self._lock:
            if self.registry.reload_count != self._synced_reload_count:
                self.scaler = ResolutionScaler(
                    self.registry.reference_size,
                    allow_mock_scaled=(self.registry.source_mode == "mock"),
                )
                self.digit_ocr.load_templates(self.registry.digit_templates)
                self.safety_guard = SafetyGuard(
                    ocr_engine=self.winrt_ocr,
                    registry=self.registry,
                    scaler=self.scaler,
                )
                self._synced_reload_count = self.registry.reload_count

    def reload_templates(
        self,
        *,
        source_mode: SourceMode | None = None,
        manifest_path: Path | None = None,
    ) -> None:
        with self._lock:
            self.registry.reload(source_mode=source_mode, manifest_path=manifest_path)
            self._sync_after_reload()

    def switch_source_mode(
        self,
        source_mode: SourceMode,
        *,
        manifest_path: Path | None = None,
    ) -> None:
        with self._lock:
            self.registry.switch_source_mode(source_mode, manifest_path=manifest_path)
            self._sync_after_reload()

    def recognize_scene(
        self,
        frame_bgr: np.ndarray,
        *,
        dpi_percent: int | None = None,
        is_exclusive_fullscreen: bool = False,
        read_hud: bool = False,
        prefer_fast_digits: bool = False,
        auto_hot_reload: bool = True,
    ) -> SceneRecognitionResult:
        """Identify active scene (popups prioritized) and optionally extract HUD numbers."""
        t0 = time.perf_counter()
        if auto_hot_reload and self.registry.reload_if_changed():
            self._sync_after_reload()

        if frame_bgr is None or frame_bgr.size == 0:
            res_check = self.scaler.check_resolution(
                0,
                0,
                dpi_percent=dpi_percent,
                is_exclusive_fullscreen=is_exclusive_fullscreen,
                source_mode=self.registry.source_mode,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            self.stats.record_recognize(elapsed, is_unknown=True)
            return SceneRecognitionResult(
                scene="UNKNOWN",
                confidence=0.0,
                source_mode=self.registry.source_mode,
                is_popup=False,
                is_unknown=True,
                resolution_check=res_check,
                recognize_ms=elapsed,
                reason="empty_frame",
            )

        fh, fw = frame_bgr.shape[:2]
        res_check = self.scaler.check_resolution(
            fw,
            fh,
            dpi_percent=dpi_percent,
            is_exclusive_fullscreen=is_exclusive_fullscreen,
            source_mode=self.registry.source_mode,
        )
        if not res_check.supported:
            elapsed = (time.perf_counter() - t0) * 1000.0
            self.stats.record_recognize(elapsed, is_unknown=True)
            return SceneRecognitionResult(
                scene="UNKNOWN",
                confidence=0.0,
                source_mode=self.registry.source_mode,
                is_popup=False,
                is_unknown=True,
                resolution_check=res_check,
                recognize_ms=elapsed,
                reason=f"unsupported_resolution:{res_check.reason}",
            )

        # Reject blank / pure-color / black frames immediately
        if float(np.std(frame_bgr)) < 2.0:
            elapsed = (time.perf_counter() - t0) * 1000.0
            self.stats.record_recognize(elapsed, is_unknown=True)
            return SceneRecognitionResult(
                scene="UNKNOWN",
                confidence=0.0,
                source_mode=self.registry.source_mode,
                is_popup=False,
                is_unknown=True,
                resolution_check=res_check,
                recognize_ms=elapsed,
                reason="blank_or_solid_frame",
            )

        if not self.registry.is_ready:
            elapsed = (time.perf_counter() - t0) * 1000.0
            self.stats.record_recognize(elapsed, is_unknown=True)
            return SceneRecognitionResult(
                scene="UNKNOWN",
                confidence=0.0,
                source_mode=self.registry.source_mode,
                is_popup=False,
                is_unknown=True,
                resolution_check=res_check,
                recognize_ms=elapsed,
                reason=f"templates_not_ready:{self.registry.status}",
            )

        ordered_scenes = self.registry.get_scene_specs_ordered()
        all_matches: dict[str, TemplateMatchResult] = {}
        matched_candidates: list[tuple[int, float, str]] = []
        best_overall_score = 0.0

        # Evaluate highest-priority (popup) scenes first; if a popup tier matches, stop before lower tiers
        current_matched_priority: int | None = None
        for spec in ordered_scenes:
            if current_matched_priority is not None and spec.priority < current_matched_priority:
                break
            if not spec.required_templates:
                continue

            req_scores: list[float] = []
            scene_ok = True
            for tpl_name in spec.required_templates:
                match = all_matches.get(tpl_name)
                if match is None:
                    match = self.registry.match_template(
                        frame_bgr,
                        tpl_name,
                        channel=self.channel,
                        threshold=spec.threshold,
                        scaler=self.scaler,
                    )
                    all_matches[tpl_name] = match
                req_scores.append(match.score)
                if match.score < spec.threshold:
                    scene_ok = False

            scene_score = min(req_scores) if req_scores else 0.0
            if scene_score > best_overall_score:
                best_overall_score = scene_score

            if scene_ok:
                current_matched_priority = spec.priority
                matched_candidates.append((spec.priority, scene_score, spec.name))

        if not matched_candidates:
            elapsed = (time.perf_counter() - t0) * 1000.0
            self.stats.record_recognize(elapsed, is_unknown=True)
            return SceneRecognitionResult(
                scene="UNKNOWN",
                confidence=best_overall_score,
                source_mode=self.registry.source_mode,
                is_popup=False,
                is_unknown=True,
                resolution_check=res_check,
                template_matches=all_matches,
                recognize_ms=elapsed,
                reason="below_threshold",
            )

        # Pick highest priority, then highest confidence
        matched_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        _, win_conf, win_scene = matched_candidates[0]
        is_popup = (
            win_scene in POPUP_SCENE_NAMES
            or win_scene.startswith("POPUP_")
            or self.registry.scenes[win_scene].priority >= 100
        )

        hud: HudNumbers | None = None
        ocr_ms = 0.0
        if read_hud:
            hud = self.read_hud_numbers(
                frame_bgr,
                scene=win_scene,
                prefer_fast_digits=prefer_fast_digits,
            )
            ocr_ms = hud.ocr_ms

        elapsed = (time.perf_counter() - t0) * 1000.0
        self.stats.record_recognize(elapsed, is_unknown=False)
        return SceneRecognitionResult(
            scene=win_scene,
            confidence=win_conf,
            source_mode=self.registry.source_mode,
            is_popup=is_popup,
            is_unknown=False,
            resolution_check=res_check,
            template_matches=all_matches,
            hud=hud,
            recognize_ms=elapsed,
            ocr_ms=ocr_ms,
            reason="ok",
        )

    def _ocr_region_text_and_digits(
        self,
        frame_bgr: np.ndarray,
        region_name: str,
        *,
        prefer_fast_digits: bool = False,
        force_engine: Literal["auto", "winrt", "digits"] = "auto",
    ) -> tuple[str, np.ndarray | None, str]:
        roi = self.registry.get_ocr_roi(region_name)
        if roi is None:
            return "", None, "none"
        crop, _ = self.scaler.crop_norm_roi(frame_bgr, roi)

        if force_engine == "digits":
            dres = self.digit_ocr.recognize(crop, frame_size=(frame_bgr.shape[1], frame_bgr.shape[0]))
            return dres.text, crop, "opencv_digits"

        if force_engine == "winrt":
            wres = self.winrt_ocr.recognize(crop)
            return (wres.normalized_text if wres.success else ""), crop, "winrt"

        if prefer_fast_digits or (crop.shape[0] < 40 and self.digit_ocr.loaded_symbols):
            dres = self.digit_ocr.recognize(crop, frame_size=(frame_bgr.shape[1], frame_bgr.shape[0]))
            if dres.text:
                return dres.text, crop, "opencv_digits"
            if self.winrt_ocr.available:
                wres = self.winrt_ocr.recognize(crop)
                if wres.success and wres.normalized_text:
                    return wres.normalized_text, crop, "winrt"
            return "", crop, "opencv_digits"

        # Default: WinRT primary, deterministic OpenCV digits fallback
        if self.winrt_ocr.available:
            wres = self.winrt_ocr.recognize(crop)
            if wres.success and wres.normalized_text:
                return wres.normalized_text, crop, "winrt"

        dres = self.digit_ocr.recognize(crop, frame_size=(frame_bgr.shape[1], frame_bgr.shape[0]))
        return dres.text, crop, "opencv_digits"

    def _parse_int_field(
        self,
        frame_bgr: np.ndarray,
        region_name: str,
        *,
        prefer_fast_digits: bool = False,
        force_engine: Literal["auto", "winrt", "digits"] = "auto",
    ) -> tuple[int | None, str]:
        text, crop, eng = self._ocr_region_text_and_digits(
            frame_bgr,
            region_name,
            prefer_fast_digits=prefer_fast_digits,
            force_engine=force_engine,
        )
        m = _INT_RE.search(text)
        if m:
            return int(m.group(1)), eng
        # If WinRT returned partial/non-numeric text (e.g. tiny crop), fall back to digits
        if force_engine == "auto" and eng == "winrt" and crop is not None:
            val = self.digit_ocr.extract_int(
                crop, frame_size=(frame_bgr.shape[1], frame_bgr.shape[0])
            )
            if val is not None:
                return val, "opencv_digits"
        return None, eng

    def _parse_ratio_field(
        self,
        frame_bgr: np.ndarray,
        region_name: str,
        *,
        prefer_fast_digits: bool = False,
        force_engine: Literal["auto", "winrt", "digits"] = "auto",
    ) -> tuple[tuple[int, int] | None, str]:
        text, crop, eng = self._ocr_region_text_and_digits(
            frame_bgr,
            region_name,
            prefer_fast_digits=prefer_fast_digits,
            force_engine=force_engine,
        )
        m = _RATIO_RE.search(text)
        if m:
            return (int(m.group(1)), int(m.group(2))), eng
        if force_engine == "auto" and eng == "winrt" and crop is not None:
            ratio = self.digit_ocr.extract_ratio(
                crop, frame_size=(frame_bgr.shape[1], frame_bgr.shape[0])
            )
            if ratio is not None:
                return ratio, "opencv_digits"
        return None, eng

    def read_hud_numbers(
        self,
        frame_bgr: np.ndarray,
        scene: str | None = None,
        *,
        prefer_fast_digits: bool = False,
        force_engine: Literal["auto", "winrt", "digits"] = "auto",
    ) -> HudNumbers:
        """Read GOLD, EXP, DAILY progress, and scene-specific HP/timer/settlement fields."""
        t0 = time.perf_counter()
        engines_used: list[str] = []

        gold, e1 = self._parse_int_field(
            frame_bgr, "gold_counter", prefer_fast_digits=prefer_fast_digits, force_engine=force_engine
        )
        engines_used.append(e1)
        exp, e2 = self._parse_int_field(
            frame_bgr, "exp_counter", prefer_fast_digits=prefer_fast_digits, force_engine=force_engine
        )
        engines_used.append(e2)
        daily_pair, e3 = self._parse_ratio_field(
            frame_bgr, "daily_counter", prefer_fast_digits=prefer_fast_digits, force_engine=force_engine
        )
        engines_used.append(e3)

        hp: int | None = None
        hp_max: int | None = None
        battle_timer_s: float | None = None
        settlement_result: str | None = None
        settlement_gold_delta: int | None = None
        settlement_exp_delta: int | None = None

        if scene == "IN_BATTLE":
            hp_pair, e4 = self._parse_ratio_field(
                frame_bgr, "hp_counter", prefer_fast_digits=prefer_fast_digits, force_engine=force_engine
            )
            engines_used.append(e4)
            if hp_pair is not None:
                hp, hp_max = hp_pair
            timer_txt, timer_crop, e5 = self._ocr_region_text_and_digits(
                frame_bgr, "battle_timer", prefer_fast_digits=prefer_fast_digits, force_engine=force_engine
            )
            engines_used.append(e5)
            tm = _TIMER_RE.search(timer_txt)
            if tm:
                battle_timer_s = float(tm.group(1))
            elif force_engine != "winrt" and timer_crop is not None:
                battle_timer_s = self.digit_ocr.extract_timer_seconds(
                    timer_crop, frame_size=(frame_bgr.shape[1], frame_bgr.shape[0])
                )

        if scene == "BATTLE_SETTLEMENT":
            if force_engine != "digits" and self.winrt_ocr.available:
                res_roi = self.registry.get_ocr_roi("settlement_result")
                if res_roi is not None:
                    res_crop, _ = self.scaler.crop_norm_roi(frame_bgr, res_roi)
                    wres = self.winrt_ocr.recognize(res_crop)
                    if wres.success and wres.normalized_text:
                        settlement_result = normalize_ocr_text(wres.normalized_text)
                        engines_used.append("winrt")

            settlement_gold_delta, e6 = self._parse_int_field(
                frame_bgr,
                "settlement_gold_delta",
                prefer_fast_digits=prefer_fast_digits,
                force_engine=force_engine,
            )
            engines_used.append(e6)
            settlement_exp_delta, e7 = self._parse_int_field(
                frame_bgr,
                "settlement_exp_delta",
                prefer_fast_digits=prefer_fast_digits,
                force_engine=force_engine,
            )
            engines_used.append(e7)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.stats.record_ocr(elapsed_ms)
        valid_engines = [e for e in engines_used if e != "none"]
        summary_engine = "+".join(dict.fromkeys(valid_engines)) if valid_engines else "none"

        return HudNumbers(
            gold=gold,
            exp=exp,
            daily_done=daily_pair[0] if daily_pair else None,
            daily_total=daily_pair[1] if daily_pair else None,
            hp=hp,
            hp_max=hp_max,
            battle_timer_s=battle_timer_s,
            settlement_result=settlement_result,
            settlement_gold_delta=settlement_gold_delta,
            settlement_exp_delta=settlement_exp_delta,
            ocr_engine_used=summary_engine,
            ocr_ms=elapsed_ms,
        )

    def check_action_safe(
        self,
        frame_bgr: np.ndarray | None,
        *,
        roi: tuple[float, float, float, float] | list[float] | None = None,
        target_name: str | None = None,
    ) -> SafetyCheckResult:
        """Check whether a click target is safe (not purchase/recharge/credential)."""
        return self.safety_guard.check_click_target(
            frame_bgr,
            roi=roi,
            target_name=target_name,
        )


__all__ = [
    "HudNumbers",
    "POPUP_SCENE_NAMES",
    "RecognitionStats",
    "RecognitionStatsSnapshot",
    "SceneRecognitionResult",
    "SceneRecognizer",
]
