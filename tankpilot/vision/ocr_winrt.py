"""Offline Windows.Media.Ocr (zh-Hans-CN) wrapper with dedicated WinRT worker loop."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_FULLWIDTH_MAP = str.maketrans(
    {
        "．": ".",
        "·": ".",
        "／": "/",
        "＋": "+",
        "：": ":",
        "－": "-",
        "（": "(",
        "）": ")",
        "，": ",",
        "　": " ",
    }
)
_MULTI_SPACE_RE = re.compile(r"[ \t\r\n]+")


def normalize_ocr_text(text: str) -> str:
    """Normalize fullwidth punctuation and collapse whitespace for parsing."""
    if not text:
        return ""
    translated = text.translate(_FULLWIDTH_MAP)
    return _MULTI_SPACE_RE.sub(" ", translated).strip()


def compact_text(text: str) -> str:
    """Remove all whitespace (useful because zh-Hans-CN inserts spaces between CJK chars)."""
    if not text:
        return ""
    return _MULTI_SPACE_RE.sub("", text.translate(_FULLWIDTH_MAP))


@dataclass(frozen=True, slots=True)
class OcrWord:
    """Single recognized word and its pixel bounding box inside the input crop."""

    text: str
    bbox: tuple[int, int, int, int]  # (x1, y1, x2, y2)


@dataclass(frozen=True, slots=True)
class OcrResult:
    """Result from offline OCR recognition."""

    text: str
    normalized_text: str
    words: list[OcrWord] = field(default_factory=list)
    engine: str = "winrt"
    duration_ms: float = 0.0
    success: bool = True
    error: str | None = None


class _WinrtOcrWorker:
    """Single dedicated background thread owning an asyncio loop for WinRT OCR calls."""

    def __init__(self, language_tag: str = "zh-Hans-CN") -> None:
        self._language_tag = language_tag
        self._tasks: queue.Queue[tuple[Any, concurrent.futures.Future[Any]] | None] = queue.Queue()
        self._ready = threading.Event()
        self._init_error: str | None = None
        self._available = False
        self._engine: Any = None
        self._ocr_mod: Any = None
        self._imaging_mod: Any = None
        self._streams_mod: Any = None
        self._glob_mod: Any = None
        self._thread = threading.Thread(
            target=self._run_loop,
            name="tankpilot-winrt-ocr",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=10.0)

    @property
    def available(self) -> bool:
        return self._available

    @property
    def init_error(self) -> str | None:
        return self._init_error

    def _init_winrt(self) -> None:
        try:
            import winrt.windows.globalization as glob_mod
            import winrt.windows.graphics.imaging as imaging_mod
            import winrt.windows.media.ocr as ocr_mod
            import winrt.windows.storage.streams as streams_mod

            self._glob_mod = glob_mod
            self._imaging_mod = imaging_mod
            self._ocr_mod = ocr_mod
            self._streams_mod = streams_mod

            lang = glob_mod.Language(self._language_tag)
            engine = None
            if ocr_mod.OcrEngine.is_language_supported(lang):
                engine = ocr_mod.OcrEngine.try_create_from_language(lang)
            if engine is None:
                engine = ocr_mod.OcrEngine.try_create_from_user_profile_languages()

            if engine is None:
                self._init_error = (
                    f"Windows.Media.Ocr language {self._language_tag!r} and user profile languages unavailable"
                )
                self._available = False
            else:
                self._engine = engine
                self._available = True
        except Exception as exc:
            self._init_error = f"{type(exc).__name__}: {exc}"
            self._available = False

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._init_winrt()
        self._ready.set()
        try:
            while True:
                item = self._tasks.get()
                if item is None:
                    break
                coro_factory, fut = item
                if fut.set_running_or_notify_cancel():
                    try:
                        result = loop.run_until_complete(coro_factory())
                    except BaseException as exc:
                        fut.set_exception(exc)
                    else:
                        fut.set_result(result)
        finally:
            try:
                loop.close()
            except Exception:
                pass

    def submit(self, coro_factory: Any, timeout: float = 10.0) -> Any:
        fut: concurrent.futures.Future[Any] = concurrent.futures.Future()
        self._tasks.put((coro_factory, fut))
        return fut.result(timeout=timeout)

    async def recognize_bgra_async(
        self,
        bgra_bytes: bytes,
        width: int,
        height: int,
        scale_back_x: float,
        scale_back_y: float,
    ) -> OcrResult:
        t0 = time.perf_counter()
        writer = None
        bitmap = None
        try:
            writer = self._streams_mod.DataWriter()
            writer.write_bytes(bgra_bytes)
            buf = writer.detach_buffer()
            bitmap = self._imaging_mod.SoftwareBitmap(
                self._imaging_mod.BitmapPixelFormat.BGRA8,
                int(width),
                int(height),
                self._imaging_mod.BitmapAlphaMode.PREMULTIPLIED,
            )
            bitmap.copy_from_buffer(buf)
            winrt_result = await self._engine.recognize_async(bitmap)

            words: list[OcrWord] = []
            for line in winrt_result.lines:
                for wd in line.words:
                    rect = wd.bounding_rect
                    x1 = max(0, int(round(rect.x * scale_back_x)))
                    y1 = max(0, int(round(rect.y * scale_back_y)))
                    x2 = max(x1 + 1, int(round((rect.x + rect.width) * scale_back_x)))
                    y2 = max(y1 + 1, int(round((rect.y + rect.height) * scale_back_y)))
                    words.append(OcrWord(text=str(wd.text), bbox=(x1, y1, x2, y2)))

            raw_text = str(winrt_result.text or "")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return OcrResult(
                text=raw_text,
                normalized_text=normalize_ocr_text(raw_text),
                words=words,
                engine="winrt",
                duration_ms=elapsed_ms,
                success=True,
            )
        finally:
            if bitmap is not None:
                try:
                    bitmap.close()
                except Exception:
                    pass
            if writer is not None:
                try:
                    writer.close()
                except Exception:
                    pass


class WinrtOcrEngine:
    """Thread-safe offline Windows.Media.Ocr (zh-Hans-CN) recognizer."""

    _shared_workers: dict[str, _WinrtOcrWorker] = {}
    _workers_lock = threading.Lock()

    def __init__(self, language_tag: str = "zh-Hans-CN") -> None:
        self.language_tag = language_tag
        with self._workers_lock:
            worker = self._shared_workers.get(language_tag)
            if worker is None:
                worker = _WinrtOcrWorker(language_tag=language_tag)
                self._shared_workers[language_tag] = worker
            self._worker = worker

    @property
    def available(self) -> bool:
        return self._worker.available

    @property
    def init_error(self) -> str | None:
        return self._worker.init_error

    def recognize(
        self,
        image: np.ndarray,
        *,
        min_dim_for_upscale: int = 48,
        timeout_s: float = 10.0,
    ) -> OcrResult:
        """Recognize UTF-8 text & word bboxes from an OpenCV BGR, BGRA, or grayscale crop."""
        if image is None or image.size == 0:
            return OcrResult(
                text="",
                normalized_text="",
                words=[],
                engine="winrt",
                duration_ms=0.0,
                success=False,
                error="empty_image",
            )

        if not self._worker.available:
            return OcrResult(
                text="",
                normalized_text="",
                words=[],
                engine="winrt",
                duration_ms=0.0,
                success=False,
                error=self._worker.init_error or "winrt_ocr_unavailable",
            )

        orig_h, orig_w = image.shape[:2]
        work = image
        scale_back_x = 1.0
        scale_back_y = 1.0

        # Windows.Media.Ocr drops small text when height/width < ~40px; upscale tiny crops only
        min_side = min(orig_h, orig_w)
        if min_side < min_dim_for_upscale and min_side > 0:
            factor = max(2.0, 56.0 / float(min_side))
            new_w = max(1, int(round(orig_w * factor)))
            new_h = max(1, int(round(orig_h * factor)))
            work = cv2.resize(work, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
            scale_back_x = orig_w / float(new_w)
            scale_back_y = orig_h / float(new_h)

        if work.ndim == 2:
            bgra = cv2.cvtColor(work, cv2.COLOR_GRAY2BGRA)
        elif work.shape[2] == 3:
            bgra = cv2.cvtColor(work, cv2.COLOR_BGR2BGRA)
        elif work.shape[2] == 4:
            bgra = np.ascontiguousarray(work)
        else:
            return OcrResult(
                text="",
                normalized_text="",
                words=[],
                engine="winrt",
                duration_ms=0.0,
                success=False,
                error=f"unsupported_channels:{work.shape[2]}",
            )

        wh, ww = bgra.shape[:2]
        raw_bytes = np.ascontiguousarray(bgra).tobytes()

        try:
            return self._worker.submit(
                lambda: self._worker.recognize_bgra_async(
                    raw_bytes, ww, wh, scale_back_x, scale_back_y
                ),
                timeout=timeout_s,
            )
        except Exception as exc:
            logger.warning("WinRT OCR failed: %s", exc)
            return OcrResult(
                text="",
                normalized_text="",
                words=[],
                engine="winrt",
                duration_ms=0.0,
                success=False,
                error=f"{type(exc).__name__}: {exc}",
            )


__all__ = [
    "OcrResult",
    "OcrWord",
    "WinrtOcrEngine",
    "compact_text",
    "normalize_ocr_text",
]
