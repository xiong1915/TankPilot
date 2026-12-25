"""Local-only screenshot capture library manager, deduplicator, and diagnostic exporter."""

from __future__ import annotations

import json
import os
import platform
import re
import sys
import threading
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import cv2

from tankpilot import __version__
from tankpilot.capture.base import CaptureStats, FramePacket
from tankpilot.capture.manager import compute_dhash, hamming_distance
from tankpilot.core.logging_setup import get_active_log_file, get_ring_buffer, redact_text
from tankpilot.core.paths import get_paths

CAPTURE_CATEGORIES: tuple[str, ...] = (
    "LOBBY",
    "MODE_SELECT",
    "MATCHMAKING",
    "IN_BATTLE",
    "SETTLEMENT",
    "GOLD_EXP_DIGITS",
    "DAILY_TASKS",
    "POPUP_NETWORK",
    "POPUP_SHOP_GUARD",
    "CUSTOM",
)

_SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sanitize_segment(value: str, fallback: str = "CUSTOM") -> str:
    cleaned = _SAFE_SEGMENT_RE.sub("_", value.strip()).strip("_")
    return cleaned or fallback


@dataclass(frozen=True, slots=True)
class CaptureMetadata:
    schema_version: int
    image_file: str
    category: str
    tags: list[str]
    window_title: str
    resolution: list[int]
    dpi: int
    scaling: float
    source_mode: str
    backend: str
    dhash_hex: str
    size_bytes: int
    captured_at: str


@dataclass(frozen=True, slots=True)
class SaveResult:
    saved: bool
    image_path: Path | None
    metadata_path: Path | None
    skipped_reason: str = ""
    metadata: CaptureMetadata | None = None


@dataclass(slots=True)
class CaptureToolStats:
    fps: float = 0.0
    avg_latency_ms: float = 0.0
    last_latency_ms: float = 0.0
    saved_count: int = 0
    skipped_duplicates: int = 0
    pure_color_count: int = 0
    total_bytes: int = 0
    active_backend: str = "none"


class CaptureService:
    """Local-only screenshot organizer with lossless Unicode PNG saving and dHash dedup."""

    def __init__(self, output_dir: Path | None = None) -> None:
        self._lock = threading.RLock()
        default_dir = get_paths().data_dir / "captures"
        self._output_dir = Path(output_dir) if output_dir is not None else default_dir
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._stats = CaptureToolStats()
        self._last_saved_dhash: int | None = None
        self._last_saved_resolution: tuple[int, int] | None = None
        self._seq: int = 0

    @property
    def output_dir(self) -> Path:
        with self._lock:
            return self._output_dir

    def set_output_dir(self, path: Path) -> Path:
        with self._lock:
            target = Path(path)
            target.mkdir(parents=True, exist_ok=True)
            self._output_dir = target
            return target

    @property
    def stats(self) -> CaptureToolStats:
        with self._lock:
            return CaptureToolStats(
                fps=self._stats.fps,
                avg_latency_ms=self._stats.avg_latency_ms,
                last_latency_ms=self._stats.last_latency_ms,
                saved_count=self._stats.saved_count,
                skipped_duplicates=self._stats.skipped_duplicates,
                pure_color_count=self._stats.pure_color_count,
                total_bytes=self._stats.total_bytes,
                active_backend=self._stats.active_backend,
            )

    def update_capture_telemetry(self, capture_stats: CaptureStats) -> None:
        with self._lock:
            self._stats.fps = capture_stats.fps
            self._stats.avg_latency_ms = capture_stats.avg_latency_ms
            self._stats.last_latency_ms = capture_stats.last_latency_ms
            self._stats.active_backend = capture_stats.active_backend

    def reset_dedup(self) -> None:
        with self._lock:
            self._last_saved_dhash = None
            self._last_saved_resolution = None

    def save_frame(
        self,
        packet: FramePacket,
        *,
        category: str = "CUSTOM",
        tags: Sequence[str] = (),
        window_title: str = "",
        source_mode: str = "mock",
        dedup_enabled: bool = True,
        dedup_threshold: int = 4,
        allow_pure_color: bool = False,
    ) -> SaveResult:
        """Save original-resolution PNG and JSON metadata locally; never uploads anything."""
        with self._lock:
            if packet.image is None or packet.image.size == 0:
                return SaveResult(saved=False, image_path=None, metadata_path=None, skipped_reason="empty_frame")

            if packet.is_pure_color and not allow_pure_color:
                self._stats.pure_color_count += 1
                return SaveResult(saved=False, image_path=None, metadata_path=None, skipped_reason="pure_color")

            h, w = packet.image.shape[:2]
            cur_res = (int(w), int(h))
            resolution_changed = (
                self._last_saved_resolution is not None
                and cur_res != self._last_saved_resolution
            )

            dhash = compute_dhash(packet.image)
            if dedup_enabled and not resolution_changed and self._last_saved_dhash is not None:
                if hamming_distance(self._last_saved_dhash, dhash) <= max(0, int(dedup_threshold)):
                    self._stats.skipped_duplicates += 1
                    return SaveResult(
                        saved=False,
                        image_path=None,
                        metadata_path=None,
                        skipped_reason="duplicate",
                    )

            cat = _sanitize_segment(category, "CUSTOM")
            clean_tags = [t.strip() for t in tags if t and t.strip()]
            norm_source = "real" if str(source_mode).lower() == "real" else "mock"

            cat_dir = self._output_dir / cat
            cat_dir.mkdir(parents=True, exist_ok=True)

            self._seq += 1
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")[:-3]
            stem = f"{cat}_{stamp}_{self._seq:04d}"
            png_path = cat_dir / f"{stem}.png"
            json_path = cat_dir / f"{stem}.json"

            ok, encoded = cv2.imencode(".png", packet.image)
            if not ok:
                return SaveResult(saved=False, image_path=None, metadata_path=None, skipped_reason="encode_failed")

            raw_bytes = encoded.tobytes()
            png_path.write_bytes(raw_bytes)

            h, w = packet.image.shape[:2]
            metadata = CaptureMetadata(
                schema_version=1,
                image_file=png_path.name,
                category=cat,
                tags=clean_tags,
                window_title=window_title,
                resolution=[int(w), int(h)],
                dpi=int(packet.dpi),
                scaling=float(packet.scaling),
                source_mode=norm_source,
                backend=packet.backend,
                dhash_hex=f"{dhash:016x}",
                size_bytes=len(raw_bytes),
                captured_at=_utc_now_iso(),
            )
            json_path.write_text(
                json.dumps(asdict(metadata), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

            self._last_saved_dhash = dhash
            self._last_saved_resolution = cur_res
            self._stats.saved_count += 1
            self._stats.total_bytes += len(raw_bytes)
            self._stats.active_backend = packet.backend

            return SaveResult(
                saved=True,
                image_path=png_path,
                metadata_path=json_path,
                metadata=metadata,
            )

    def list_saved_entries(self, limit: int = 100) -> list[CaptureMetadata]:
        """Read recent saved capture metadata files from output_dir."""
        with self._lock:
            if not self._output_dir.exists():
                return []
            json_files = sorted(
                self._output_dir.rglob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[: max(1, limit)]
            items: list[CaptureMetadata] = []
            for jf in json_files:
                try:
                    data = json.loads(jf.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and "image_file" in data and "category" in data:
                        items.append(
                            CaptureMetadata(
                                schema_version=int(data.get("schema_version", 1)),
                                image_file=str(data["image_file"]),
                                category=str(data["category"]),
                                tags=list(data.get("tags", [])),
                                window_title=str(data.get("window_title", "")),
                                resolution=list(data.get("resolution", [0, 0])),
                                dpi=int(data.get("dpi", 96)),
                                scaling=float(data.get("scaling", 1.0)),
                                source_mode=str(data.get("source_mode", "mock")),
                                backend=str(data.get("backend", "unknown")),
                                dhash_hex=str(data.get("dhash_hex", "")),
                                size_bytes=int(data.get("size_bytes", 0)),
                                captured_at=str(data.get("captured_at", "")),
                            )
                        )
                except Exception:
                    continue
            return items

    def export_diagnostics(
        self,
        output_zip: Path | None = None,
        *,
        capture_stats: CaptureStats | None = None,
        extra_info: dict[str, Any] | None = None,
    ) -> Path:
        """Export a strictly redacted, local-only diagnostic ZIP bundle."""
        with self._lock:
            if output_zip is None:
                diag_dir = get_paths().diagnostics_dir
                diag_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                target = diag_dir / f"tankpilot_capture_diag_{stamp}.zip"
            else:
                target = Path(output_zip)
                target.parent.mkdir(parents=True, exist_ok=True)

            stats_payload: dict[str, Any] = {
                "exported_at": _utc_now_iso(),
                "tool_stats": asdict(self.stats),
            }
            if capture_stats is not None:
                stats_payload["capture_stats"] = asdict(capture_stats)
            if extra_info:
                stats_payload["extra"] = extra_info

            env_payload = {
                "app_version": __version__,
                "os": platform.platform(),
                "machine": platform.machine(),
                "python_version": sys.version.split()[0],
                "pid": os.getpid(),
                "local_only": True,
            }

            ring_lines = get_ring_buffer().lines(limit=300)
            log_chunks = [redact_text(line) for line in ring_lines]
            active_log = get_active_log_file()
            if active_log is not None and active_log.exists():
                try:
                    raw_lines = active_log.read_text(encoding="utf-8", errors="replace").splitlines()
                    for line in raw_lines[-300:]:
                        redacted = redact_text(line)
                        if redacted not in log_chunks:
                            log_chunks.append(redacted)
                except OSError:
                    pass

            with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(
                    "capture_stats.json",
                    redact_text(json.dumps(stats_payload, ensure_ascii=False, indent=2) + "\n"),
                )
                zf.writestr(
                    "environment.json",
                    redact_text(json.dumps(env_payload, ensure_ascii=False, indent=2) + "\n"),
                )
                zf.writestr(
                    "recent_logs.txt",
                    "\n".join(log_chunks) + ("\n" if log_chunks else ""),
                )
            return target


__all__ = [
    "CAPTURE_CATEGORIES",
    "CaptureMetadata",
    "CaptureService",
    "CaptureToolStats",
    "SaveResult",
]
