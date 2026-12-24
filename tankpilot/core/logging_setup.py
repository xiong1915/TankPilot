"""Structured logging setup with mandatory secret redaction and ring buffer."""

from __future__ import annotations

import logging
import re
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from tankpilot.core.paths import get_paths

_ACTIVATION_CODE_RE = re.compile(r"\bTP-[A-Za-z0-9][A-Za-z0-9-]{3,}\b")
_PEM_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.MULTILINE,
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
_COOKIE_SESSION_RE = re.compile(
    r"(?i)\b(tp_admin_session|session_id|session_token|csrf_token|refresh_token|access_token)\s*=\s*([^\s;,&\"']+)"
)
_KV_SECRET_RE = re.compile(
    r"(?i)(['\"]?(?:activation_code|password|passwd|pwd|totp|totp_code|totp_secret|"
    r"totp_secret_enc|private_key|private_pkcs8_b64u?|device_private_key|signing_key|"
    r"csrf_token|x-csrf-token|session_token|access_token|refresh_token|bearer|"
    r"authorization|cookie|set-cookie|hmac_key|activation_code_hmac_key|"
    r"admin_data_key|license_signing_private_key_pkcs8_b64|"
    r"terms_signing_private_key_pkcs8_b64|update_signing_private_key_pkcs8_b64|"
    r"secret|api_key|token)['\"]?\s*[:=]\s*)"
    r"(['\"]?[^'\"\s,;}\]]+['\"]?)"
)


def redact_text(text: str) -> str:
    """Mask activation codes, private keys, TOTP/passwords, and session/bearer tokens."""
    if not text:
        return text
    masked = _PEM_PRIVATE_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", text)
    masked = _ACTIVATION_CODE_RE.sub("TP-****", masked)
    masked = _BEARER_RE.sub(r"\1 [REDACTED_TOKEN]", masked)
    masked = _COOKIE_SESSION_RE.sub(r"\1=[REDACTED]", masked)

    def _kv_replace(match: re.Match[str]) -> str:
        prefix, raw_val = match.group(1), match.group(2)
        if raw_val.startswith('"') and raw_val.endswith('"'):
            return f'{prefix}"[REDACTED]"'
        if raw_val.startswith("'") and raw_val.endswith("'"):
            return f"{prefix}'[REDACTED]'"
        return f"{prefix}[REDACTED]"

    masked = _KV_SECRET_RE.sub(_kv_replace, masked)
    return masked


class RedactingFormatter(logging.Formatter):
    """Formatter ensuring final output (including exception tracebacks) is redacted."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


class RedactionFilter(logging.Filter):
    """Logging filter that guarantees sensitive tokens never reach log sinks."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = redact_text(rendered)
        record.args = None
        if record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        return True


@dataclass(frozen=True)
class LogRecordSnapshot:
    timestamp: str
    level: str
    logger: str
    message: str
    formatted: str


class RingBufferHandler(logging.Handler):
    """Thread-safe bounded in-memory log handler for the UI live log viewer."""

    def __init__(self, capacity: int = 1000) -> None:
        super().__init__()
        if capacity < 10:
            capacity = 10
        self._buffer: deque[LogRecordSnapshot] = deque(maxlen=capacity)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            formatted = self.format(record)
            ts = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            snapshot = LogRecordSnapshot(
                timestamp=ts,
                level=record.levelname,
                logger=record.name,
                message=redact_text(record.getMessage()),
                formatted=redact_text(formatted),
            )
            with self._lock:
                self._buffer.append(snapshot)
        except Exception:
            self.handleError(record)

    def entries(self, limit: int | None = None, min_level: str | None = None) -> list[LogRecordSnapshot]:
        min_no = getattr(logging, min_level.upper(), 0) if min_level else 0
        with self._lock:
            items = list(self._buffer)
        if min_no:
            items = [
                item for item in items if getattr(logging, item.level, 0) >= min_no
            ]
        if limit is not None and limit >= 0:
            return items[-limit:] if limit > 0 else []
        return items

    def lines(self, limit: int | None = None) -> list[str]:
        return [entry.formatted for entry in self.entries(limit=limit)]

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()


_SETUP_LOCK = threading.Lock()
_ACTIVE_RING_BUFFER: RingBufferHandler | None = None
_ACTIVE_LOG_FILE: Path | None = None


def get_ring_buffer() -> RingBufferHandler:
    global _ACTIVE_RING_BUFFER
    with _SETUP_LOCK:
        if _ACTIVE_RING_BUFFER is None:
            _ACTIVE_RING_BUFFER = RingBufferHandler()
        return _ACTIVE_RING_BUFFER


def setup_logging(
    *,
    level: str = "INFO",
    log_dir: Path | None = None,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5,
    ring_capacity: int = 1000,
    console: bool = False,
) -> logging.Logger:
    """Configure root 'tankpilot' logger with rotating file, ring buffer, and redaction."""
    global _ACTIVE_RING_BUFFER, _ACTIVE_LOG_FILE

    with _SETUP_LOCK:
        target_dir = log_dir or get_paths().logs_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        log_file = target_dir / "tankpilot.log"

        logger = logging.getLogger("tankpilot")
        numeric_level = getattr(logging, level.upper(), logging.INFO)
        logger.setLevel(numeric_level)
        logger.propagate = False

        # Close existing handlers cleanly before reconfiguring
        for old in list(logger.handlers):
            logger.removeHandler(old)
            if not isinstance(old, RingBufferHandler):
                try:
                    old.close()
                except Exception:
                    pass

        for old_filter in list(logger.filters):
            logger.removeFilter(old_filter)

        redactor = RedactionFilter()
        formatter = RedactingFormatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        file_handler = RotatingFileHandler(
            filename=str(log_file),
            maxBytes=max(65536, int(max_bytes)),
            backupCount=max(1, int(backup_count)),
            encoding="utf-8",
        )
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        file_handler.addFilter(redactor)
        logger.addHandler(file_handler)

        if _ACTIVE_RING_BUFFER is None or _ACTIVE_RING_BUFFER._buffer.maxlen != max(10, ring_capacity):
            _ACTIVE_RING_BUFFER = RingBufferHandler(capacity=ring_capacity)
        _ACTIVE_RING_BUFFER.setLevel(numeric_level)
        _ACTIVE_RING_BUFFER.setFormatter(formatter)
        _ACTIVE_RING_BUFFER.addFilter(redactor)
        logger.addHandler(_ACTIVE_RING_BUFFER)

        if console:
            stream_handler = logging.StreamHandler()
            stream_handler.setLevel(numeric_level)
            stream_handler.setFormatter(formatter)
            stream_handler.addFilter(redactor)
            logger.addHandler(stream_handler)

        logger.addFilter(redactor)
        _ACTIVE_LOG_FILE = log_file
        return logger


def get_active_log_file() -> Path | None:
    return _ACTIVE_LOG_FILE


def shutdown_logging() -> None:
    logger = logging.getLogger("tankpilot")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass


__all__ = [
    "LogRecordSnapshot",
    "RedactingFormatter",
    "RedactionFilter",
    "RingBufferHandler",
    "get_active_log_file",
    "get_ring_buffer",
    "redact_text",
    "setup_logging",
    "shutdown_logging",
]
