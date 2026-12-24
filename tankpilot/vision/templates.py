"""Hot-reloadable template registry and multi-channel OpenCV template matcher."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Sequence

import cv2
import numpy as np

from tankpilot.core.paths import get_bundle_root
from tankpilot.vision.scaler import REFERENCE_SIZE, ResolutionScaler

logger = logging.getLogger(__name__)

SourceMode = Literal["mock", "real"]
ChannelMode = Literal["bgr", "luma", "binary"]


def _imread_utf8(path: Path, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """Read image safely on Windows even when path contains non-ASCII characters."""
    if not path.is_file():
        return None
    raw = np.fromfile(str(path), dtype=np.uint8)
    if raw.size == 0:
        return None
    return cv2.imdecode(raw, flags)


def _to_roi4(raw: Sequence[float] | None, default: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)) -> tuple[float, float, float, float]:
    if raw is None or len(raw) != 4:
        return default
    return (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))


@dataclass
class TemplateEntry:
    """Lazy-cached template image entry with BGR, Luma, and Otsu binary channels."""

    name: str
    path: Path
    roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    click_roi: tuple[float, float, float, float] | None = None
    scene: str | None = None
    threshold: float | None = None
    mask_path: Path | None = None
    _bgr: np.ndarray | None = field(default=None, init=False, repr=False)
    _luma: np.ndarray | None = field(default=None, init=False, repr=False)
    _binary: np.ndarray | None = field(default=None, init=False, repr=False)
    _otsu_thresh: float | None = field(default=None, init=False, repr=False)
    _mask: np.ndarray | None = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    @property
    def exists(self) -> bool:
        return self.path.is_file()

    def clear_cache(self) -> None:
        with self._lock:
            self._bgr = None
            self._luma = None
            self._binary = None
            self._otsu_thresh = None
            self._mask = None

    @property
    def image_bgr(self) -> np.ndarray:
        with self._lock:
            if self._bgr is None:
                img = _imread_utf8(self.path, cv2.IMREAD_COLOR)
                if img is None:
                    raise FileNotFoundError(f"Template image not found or unreadable: {self.path}")
                self._bgr = img
            return self._bgr

    @property
    def image_luma(self) -> np.ndarray:
        with self._lock:
            if self._luma is None:
                bgr = self._bgr
                if bgr is None:
                    bgr = _imread_utf8(self.path, cv2.IMREAD_COLOR)
                    if bgr is None:
                        raise FileNotFoundError(f"Template image not found or unreadable: {self.path}")
                    self._bgr = bgr
                self._luma = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            return self._luma

    @property
    def image_binary(self) -> np.ndarray:
        with self._lock:
            if self._binary is None:
                if self._luma is None:
                    bgr = self._bgr
                    if bgr is None:
                        bgr = _imread_utf8(self.path, cv2.IMREAD_COLOR)
                        if bgr is None:
                            raise FileNotFoundError(f"Template image not found or unreadable: {self.path}")
                        self._bgr = bgr
                    self._luma = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                otsu_t, binary = cv2.threshold(
                    self._luma, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU
                )
                self._otsu_thresh = float(otsu_t)
                self._binary = binary
            return self._binary

    @property
    def otsu_threshold(self) -> float:
        _ = self.image_binary
        return float(self._otsu_thresh if self._otsu_thresh is not None else 127.0)

    @property
    def mask(self) -> np.ndarray | None:
        if self.mask_path is None:
            return None
        with self._lock:
            if self._mask is None and self.mask_path.is_file():
                self._mask = _imread_utf8(self.mask_path, cv2.IMREAD_GRAYSCALE)
            return self._mask

    def get_channel(self, channel: ChannelMode = "bgr") -> np.ndarray:
        if channel == "bgr":
            return self.image_bgr
        if channel == "luma":
            return self.image_luma
        if channel == "binary":
            return self.image_binary
        raise ValueError(f"Unsupported template channel: {channel!r}")


@dataclass(frozen=True, slots=True)
class SceneSpec:
    """Scene recognition specification loaded from manifest.json."""

    name: str
    required_templates: tuple[str, ...]
    optional_templates: tuple[str, ...] = ()
    roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    threshold: float = 0.85
    priority: int = 50


@dataclass(frozen=True, slots=True)
class TemplateMatchResult:
    """Normalized and physical coordinates of a template match attempt."""

    template_name: str
    matched: bool
    score: float
    threshold: float
    ref_bbox: tuple[int, int, int, int]
    physical_bbox: tuple[int, int, int, int]
    norm_bbox: tuple[float, float, float, float]
    center_physical: tuple[int, int]
    reason: str = ""


def resolve_templates_root(templates_root: Path | None = None) -> Path:
    if templates_root is not None:
        return Path(templates_root).resolve()
    return (get_bundle_root() / "assets" / "templates").resolve()


class TemplateRegistry:
    """Hot-reloadable registry for mock and real template manifests."""

    def __init__(
        self,
        *,
        source_mode: SourceMode = "mock",
        templates_root: Path | None = None,
        manifest_path: Path | None = None,
        default_threshold: float = 0.85,
    ) -> None:
        if source_mode not in ("mock", "real"):
            raise ValueError(f"Unsupported source_mode: {source_mode!r}")
        self._lock = threading.RLock()
        self._templates_root = resolve_templates_root(templates_root)
        self._source_mode: SourceMode = source_mode
        self._explicit_manifest_path: Path | None = Path(manifest_path).resolve() if manifest_path else None
        self._default_threshold = float(default_threshold)

        self.schema_version: int = 1
        self.status: str = "ready"
        self.reference_size: tuple[int, int] = REFERENCE_SIZE
        self.scenes: dict[str, SceneSpec] = {}
        self.templates: dict[str, TemplateEntry] = {}
        self.click_targets: dict[str, tuple[float, float, float, float]] = {}
        self.ocr_regions: dict[str, tuple[float, float, float, float]] = {}
        self.digit_templates: dict[str, Path] = {}
        self.forbidden_keywords: list[str] = []
        self.missing_files: list[str] = []
        self._manifest_mtime_ns: int = 0
        self._asset_mtimes_ns: dict[Path, int] = {}
        self._reload_count: int = 0

        self.reload()

    @property
    def source_mode(self) -> SourceMode:
        with self._lock:
            return self._source_mode

    @property
    def templates_root(self) -> Path:
        with self._lock:
            return self._templates_root

    @property
    def manifest_path(self) -> Path:
        with self._lock:
            if self._explicit_manifest_path is not None:
                return self._explicit_manifest_path
            return self._templates_root / self._source_mode / "manifest.json"

    @property
    def base_dir(self) -> Path:
        return self.manifest_path.parent

    @property
    def reload_count(self) -> int:
        with self._lock:
            return self._reload_count

    @property
    def is_ready(self) -> bool:
        with self._lock:
            return (
                self.status != "placeholder_needs_real_captures"
                and len(self.scenes) > 0
                and len(self.missing_files) == 0
            )

    def switch_source_mode(
        self,
        source_mode: SourceMode,
        *,
        manifest_path: Path | None = None,
    ) -> None:
        if source_mode not in ("mock", "real"):
            raise ValueError(f"Unsupported source_mode: {source_mode!r}")
        with self._lock:
            self._source_mode = source_mode
            self._explicit_manifest_path = Path(manifest_path).resolve() if manifest_path else None
            self.reload()

    def reload(
        self,
        *,
        source_mode: SourceMode | None = None,
        manifest_path: Path | None = None,
    ) -> None:
        with self._lock:
            if source_mode is not None:
                if source_mode not in ("mock", "real"):
                    raise ValueError(f"Unsupported source_mode: {source_mode!r}")
                self._source_mode = source_mode
            if manifest_path is not None:
                self._explicit_manifest_path = Path(manifest_path).resolve()

            mpath = self.manifest_path
            if not mpath.is_file():
                raise FileNotFoundError(f"Template manifest not found: {mpath}")

            raw_text = mpath.read_text(encoding="utf-8")
            data: dict[str, Any] = json.loads(raw_text)
            if not isinstance(data, dict):
                raise ValueError(f"Manifest must be a JSON object: {mpath}")

            base_dir = mpath.parent
            for old_entry in self.templates.values():
                old_entry.clear_cache()

            self.schema_version = int(data.get("schema_version", 1))
            manifest_source_mode = str(data.get("source_mode", self._source_mode))
            if manifest_source_mode in ("mock", "real"):
                self._source_mode = manifest_source_mode  # type: ignore[assignment]
            self.status = str(data.get("status", "ready"))

            ref = data.get("reference_size", list(REFERENCE_SIZE))
            if not isinstance(ref, list) or len(ref) != 2:
                raise ValueError(f"Invalid reference_size in {mpath}: {ref!r}")
            self.reference_size = (int(ref[0]), int(ref[1]))

            missing: list[str] = []
            asset_mtimes: dict[Path, int] = {}

            new_templates: dict[str, TemplateEntry] = {}
            for tpl_name, tpl_raw in (data.get("templates") or {}).items():
                if not isinstance(tpl_raw, dict) or "path" not in tpl_raw:
                    continue
                rel_path = str(tpl_raw["path"])
                full_path = (base_dir / rel_path).resolve()
                mask_rel = tpl_raw.get("mask_path")
                mask_full = (base_dir / str(mask_rel)).resolve() if mask_rel else None
                click_roi_raw = tpl_raw.get("click_roi")
                entry = TemplateEntry(
                    name=str(tpl_name),
                    path=full_path,
                    roi=_to_roi4(tpl_raw.get("roi")),
                    click_roi=_to_roi4(click_roi_raw) if click_roi_raw is not None else None,
                    scene=str(tpl_raw["scene"]) if tpl_raw.get("scene") else None,
                    threshold=float(tpl_raw["threshold"]) if tpl_raw.get("threshold") is not None else None,
                    mask_path=mask_full,
                )
                new_templates[entry.name] = entry
                if full_path.is_file():
                    asset_mtimes[full_path] = full_path.stat().st_mtime_ns
                else:
                    missing.append(rel_path)

            new_scenes: dict[str, SceneSpec] = {}
            for scene_name, scene_raw in (data.get("scenes") or {}).items():
                if not isinstance(scene_raw, dict):
                    continue
                req = tuple(str(x) for x in (scene_raw.get("required_templates") or []))
                opt = tuple(str(x) for x in (scene_raw.get("optional_templates") or []))
                new_scenes[str(scene_name)] = SceneSpec(
                    name=str(scene_name),
                    required_templates=req,
                    optional_templates=opt,
                    roi=_to_roi4(scene_raw.get("roi")),
                    threshold=float(scene_raw.get("threshold", self._default_threshold)),
                    priority=int(scene_raw.get("priority", 50)),
                )

            new_click_targets: dict[str, tuple[float, float, float, float]] = {}
            for k, v in (data.get("click_targets") or {}).items():
                if isinstance(v, (list, tuple)) and len(v) == 4:
                    new_click_targets[str(k)] = _to_roi4(v)

            new_ocr_regions: dict[str, tuple[float, float, float, float]] = {}
            for k, v in (data.get("ocr_regions") or {}).items():
                if isinstance(v, (list, tuple)) and len(v) == 4:
                    new_ocr_regions[str(k)] = _to_roi4(v)

            new_digits: dict[str, Path] = {}
            for sym, rel in (data.get("digit_templates") or {}).items():
                dp = (base_dir / str(rel)).resolve()
                new_digits[str(sym)] = dp
                if dp.is_file():
                    asset_mtimes[dp] = dp.stat().st_mtime_ns

            self.templates = new_templates
            self.scenes = new_scenes
            self.click_targets = new_click_targets
            self.ocr_regions = new_ocr_regions
            self.digit_templates = new_digits
            self.forbidden_keywords = [str(k) for k in (data.get("forbidden_keywords") or []) if str(k).strip()]
            self.missing_files = missing
            self._manifest_mtime_ns = mpath.stat().st_mtime_ns
            self._asset_mtimes_ns = asset_mtimes
            self._reload_count += 1

            logger.info(
                "[%s] Loaded manifest %s (scenes=%d, templates=%d, missing=%d, status=%s)",
                self._source_mode.upper(),
                mpath,
                len(self.scenes),
                len(self.templates),
                len(self.missing_files),
                self.status,
            )

    def has_changes(self) -> bool:
        with self._lock:
            mpath = self.manifest_path
            if not mpath.is_file():
                return False
            if mpath.stat().st_mtime_ns != self._manifest_mtime_ns:
                return True
            for apath, old_mtime in self._asset_mtimes_ns.items():
                if not apath.is_file() or apath.stat().st_mtime_ns != old_mtime:
                    return True
            return False

    def reload_if_changed(self) -> bool:
        with self._lock:
            if self.has_changes():
                self.reload()
                return True
            return False

    def get_scene_specs_ordered(self) -> list[SceneSpec]:
        """Return scenes ordered by descending priority (popups first)."""
        with self._lock:
            return sorted(self.scenes.values(), key=lambda s: (-s.priority, s.name))

    def get_click_roi(self, name: str) -> tuple[float, float, float, float] | None:
        with self._lock:
            if name in self.click_targets:
                return self.click_targets[name]
            if name in self.templates:
                entry = self.templates[name]
                return entry.click_roi or entry.roi
            if name in self.ocr_regions:
                return self.ocr_regions[name]
            return None

    def get_ocr_roi(self, name: str) -> tuple[float, float, float, float] | None:
        with self._lock:
            return self.ocr_regions.get(name)

    def match_template(
        self,
        frame_bgr: np.ndarray,
        template_name: str,
        *,
        channel: ChannelMode = "bgr",
        threshold: float | None = None,
        roi: Sequence[float] | None = None,
        scaler: ResolutionScaler | None = None,
        roi_margin_px: int = 16,
    ) -> TemplateMatchResult:
        """Match a named template against frame_bgr using ROI clipping and TM_CCOEFF_NORMED."""
        if frame_bgr is None or frame_bgr.size == 0:
            raise ValueError("Cannot match template on empty frame")

        with self._lock:
            entry = self.templates.get(template_name)
            if entry is None:
                return TemplateMatchResult(
                    template_name=template_name,
                    matched=False,
                    score=0.0,
                    threshold=float(threshold or self._default_threshold),
                    ref_bbox=(0, 0, 0, 0),
                    physical_bbox=(0, 0, 0, 0),
                    norm_bbox=(0.0, 0.0, 0.0, 0.0),
                    center_physical=(0, 0),
                    reason="unknown_template",
                )
            if not entry.exists:
                return TemplateMatchResult(
                    template_name=template_name,
                    matched=False,
                    score=0.0,
                    threshold=float(threshold or entry.threshold or self._default_threshold),
                    ref_bbox=(0, 0, 0, 0),
                    physical_bbox=(0, 0, 0, 0),
                    norm_bbox=(0.0, 0.0, 0.0, 0.0),
                    center_physical=(0, 0),
                    reason="missing_template_file",
                )

            tpl_img = entry.get_channel(channel)
            tpl_mask = entry.mask
            effective_thresh = float(
                threshold
                if threshold is not None
                else (entry.threshold if entry.threshold is not None else self._default_threshold)
            )
            effective_roi = _to_roi4(roi) if roi is not None else entry.roi
            active_scaler = scaler or ResolutionScaler(self.reference_size)

        orig_h, orig_w = frame_bgr.shape[:2]
        ref_frame, _, _ = active_scaler.resize_to_reference(frame_bgr, self.reference_size)
        ref_h, ref_w = ref_frame.shape[:2]

        if channel == "bgr":
            search_img = ref_frame
        else:
            search_img = cv2.cvtColor(ref_frame, cv2.COLOR_BGR2GRAY)

        rx1, ry1, rx2, ry2 = active_scaler.norm_roi_to_pixels(effective_roi, ref_w, ref_h)
        th, tw = tpl_img.shape[:2]

        # Expand search ROI slightly by roi_margin_px (and guarantee >= template size)
        sx1 = max(0, rx1 - max(0, roi_margin_px))
        sy1 = max(0, ry1 - max(0, roi_margin_px))
        sx2 = min(ref_w, rx2 + max(0, roi_margin_px))
        sy2 = min(ref_h, ry2 + max(0, roi_margin_px))

        if (sx2 - sx1) < tw:
            deficit = tw - (sx2 - sx1)
            sx1 = max(0, sx1 - (deficit // 2 + 1))
            sx2 = min(ref_w, sx1 + tw)
            if (sx2 - sx1) < tw:
                sx1 = max(0, sx2 - tw)
        if (sy2 - sy1) < th:
            deficit = th - (sy2 - sy1)
            sy1 = max(0, sy1 - (deficit // 2 + 1))
            sy2 = min(ref_h, sy1 + th)
            if (sy2 - sy1) < th:
                sy1 = max(0, sy2 - th)

        patch = search_img[sy1:sy2, sx1:sx2]
        if channel == "binary":
            _, patch = cv2.threshold(patch, entry.otsu_threshold, 255, cv2.THRESH_BINARY)
        if patch.shape[0] < th or patch.shape[1] < tw:
            return TemplateMatchResult(
                template_name=template_name,
                matched=False,
                score=0.0,
                threshold=effective_thresh,
                ref_bbox=(0, 0, 0, 0),
                physical_bbox=(0, 0, 0, 0),
                norm_bbox=(0.0, 0.0, 0.0, 0.0),
                center_physical=(0, 0),
                reason="patch_smaller_than_template",
            )

        if tpl_mask is not None and tpl_mask.shape[:2] == (th, tw):
            res = cv2.matchTemplate(patch, tpl_img, cv2.TM_CCOEFF_NORMED, mask=tpl_mask)
        else:
            res = cv2.matchTemplate(patch, tpl_img, cv2.TM_CCOEFF_NORMED)

        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if not np.isfinite(max_val):
            max_val = 0.0
        score = float(max(0.0, min(1.0, max_val)))

        mx1 = sx1 + int(max_loc[0])
        my1 = sy1 + int(max_loc[1])
        mx2 = mx1 + tw
        my2 = my1 + th
        ref_bbox = (mx1, my1, mx2, my2)
        phys_bbox = active_scaler.map_box_to_physical(ref_bbox, orig_w, orig_h)
        norm_bbox = active_scaler.pixels_to_norm_roi(ref_bbox, ref_w, ref_h)
        center_phys = ((phys_bbox[0] + phys_bbox[2]) // 2, (phys_bbox[1] + phys_bbox[3]) // 2)

        return TemplateMatchResult(
            template_name=template_name,
            matched=score >= effective_thresh,
            score=score,
            threshold=effective_thresh,
            ref_bbox=ref_bbox,
            physical_bbox=phys_bbox,
            norm_bbox=norm_bbox,
            center_physical=center_phys,
            reason="ok" if score >= effective_thresh else "below_threshold",
        )


__all__ = [
    "ChannelMode",
    "SceneSpec",
    "SourceMode",
    "TemplateEntry",
    "TemplateMatchResult",
    "TemplateRegistry",
    "resolve_templates_root",
]
