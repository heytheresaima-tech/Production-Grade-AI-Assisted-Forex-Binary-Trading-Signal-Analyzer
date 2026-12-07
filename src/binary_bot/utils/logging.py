"""Structured logging with rotation, categories and secret redaction.

Every log line is JSON (one object per line) so that the diagnostics bundle and
the GUI log viewer can parse it without heuristics. A :class:`RedactionFilter`
removes anything that looks like a credential before it reaches a handler.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import re
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

LOG_FORMAT_VERSION: Final = 1
APP_LOGGER_NAME: Final = "binary_bot"

#: Categories used to separate log streams (also stored in the DB/mirror).
CATEGORIES: Final[tuple[str, ...]] = (
    "lifecycle",
    "mt5",
    "market_data",
    "sync",
    "strategy",
    "signal",
    "storage",
    "gui",
    "performance",
    "research",
    "error",
)

_SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|investor[_-]?password)\b\s*[:=]\s*\S+"),
    re.compile(r"(?i)\b(login|account)\b\s*[:=]\s*\d{4,}"),
    re.compile(r"\b\d{7,10}\b(?=\s*[:=])"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    re.compile(r"\b(ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{10,}\b"),
)
_REDACTED: Final = "[REDACTED]"

_LEVEL_TO_CATEGORY: Final[dict[str, str]] = {}


def redact(text: str) -> str:
    """Return ``text`` with credential-looking fragments replaced."""
    redacted = text
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(_REDACTED, redacted)
    return redacted


class RedactionFilter(logging.Filter):
    """Filter that redacts secrets from the formatted message and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - defensive, malformed args
            message = str(record.msg)
        redacted = redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        if record.exc_info and record.exc_info[0] is not None:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
        return True


class JsonFormatter(logging.Formatter):
    """Format records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "v": LOG_FORMAT_VERSION,
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "category": getattr(record, "category", "app"),
            "message": record.getMessage(),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = redact(logging.Formatter().formatException(record.exc_info))
        for key in ("symbol", "strategy", "signal_id", "latency_ms", "duration_ms"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update({str(k): v for k, v in extra.items()})
        return json.dumps(payload, ensure_ascii=False, default=str)


class CategoryAdapter(logging.LoggerAdapter):
    """Logger adapter that injects a category and optional structured fields."""

    def process(self, msg: str, kwargs: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        extra = dict(kwargs.get("extra") or {})
        extra.setdefault("category", self.extra.get("category", "app"))
        extra.update({k: v for k, v in self.extra.items() if k != "category"})
        kwargs["extra"] = extra
        return msg, kwargs


def get_logger(category: str = "app", **fields: Any) -> CategoryAdapter:
    """Return a logger bound to ``category`` (validated against CATEGORIES)."""
    name = category if category in CATEGORIES else f"app.{category}"
    base = logging.getLogger(f"{APP_LOGGER_NAME}.{name}")
    return CategoryAdapter(base, {"category": category, **fields})


def configure_logging(
    *,
    level: str = "INFO",
    log_dir: Path | None = None,
    console: bool = True,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5,
    stream: Any | None = None,
) -> logging.Logger:
    """Configure the root application logger.

    Rotating JSON file handler(s) plus an optional console handler. Calling this
    twice replaces handlers instead of duplicating them.
    """
    logger = logging.getLogger(APP_LOGGER_NAME)
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = JsonFormatter()
    redaction = RedactionFilter()

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_dir / "binary_bot.log",
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.addFilter(redaction)
        file_handler.setLevel(numeric_level)
        logger.addHandler(file_handler)

        # Errors always get their own rotating file for fast triage.
        error_handler = logging.handlers.RotatingFileHandler(
            log_dir / "errors.log",
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        error_handler.setFormatter(formatter)
        error_handler.addFilter(redaction)
        error_handler.setLevel(logging.ERROR)
        logger.addHandler(error_handler)

    if console:
        console_stream = stream if stream is not None else sys.stderr
        console_handler = logging.StreamHandler(console_stream)
        console_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s"))
        console_handler.addFilter(redaction)
        console_handler.setLevel(numeric_level)
        logger.addHandler(console_handler)

    return logger


def read_log_tail(path: Path, *, lines: int = 500) -> list[str]:
    """Return the last ``lines`` lines of a log file (best effort)."""
    if not path.exists():
        return []
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        block = 64 * 1024
        data = b""
        while size > 0 and data.count(b"\n") <= lines:
            read_size = min(block, size)
            size -= read_size
            handle.seek(size)
            data = handle.read(read_size) + data
    return data.decode("utf-8", errors="replace").splitlines()[-lines:]


def parse_log_lines(lines: Iterable[str]) -> list[dict[str, Any]]:
    """Parse JSON log lines, skipping unparsable ones."""
    parsed: list[dict[str, Any]] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            parsed.append(obj)
    return parsed
