"""Structured logging: JSON to a rotating file, human-readable to the console.

Two properties matter more than formatting here.

**Traceability.** A ``correlation_id`` bound with :func:`correlation_scope`
rides on a context variable, so every record emitted downstream -- sizing, risk
checks, order submission, fill handling -- carries it without any function
having to thread it through its signature. One grep over the JSONL log then
reconstructs a single signal's complete life.

**Redaction.** A processor strips credential-shaped values from every record
before it reaches any sink. Logs get shipped, pasted into issues, and read by
people who should not see live keys, so redaction is applied centrally rather
than trusted to each call site.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import structlog
from structlog.typing import EventDict, Processor, WrappedLogger

from src.config import LoggingConfig
from src.monitoring.patterns import (
    REDACTION_PLACEHOLDER,
    SENSITIVE_KEY_PATTERN,
    redact_text,
)

__all__ = [
    "CORRELATION_ID_KEY",
    "bind_correlation_id",
    "clear_context",
    "configure_logging",
    "correlation_scope",
    "get_logger",
    "new_correlation_id",
    "redact_processor",
]

CORRELATION_ID_KEY = "correlation_id"

_MAX_REDACTION_DEPTH = 6


def _redact_value(value: Any, depth: int) -> Any:
    if depth > _MAX_REDACTION_DEPTH:
        return value
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return _redact_mapping(value, depth + 1)
    if isinstance(value, (list, tuple, set)):
        rebuilt = [_redact_value(item, depth + 1) for item in value]
        return type(value)(rebuilt) if not isinstance(value, list) else rebuilt
    return value


def _redact_mapping(mapping: dict[Any, Any], depth: int) -> dict[Any, Any]:
    redacted: dict[Any, Any] = {}
    for key, value in mapping.items():
        if isinstance(key, str) and SENSITIVE_KEY_PATTERN.search(key):
            redacted[key] = REDACTION_PLACEHOLDER
        else:
            redacted[key] = _redact_value(value, depth)
    return redacted


def redact_processor(_logger: WrappedLogger, _method_name: str, event_dict: EventDict) -> EventDict:
    """Strip credential-shaped keys and values from a log record.

    Redacts by *key name* (anything that looks like a credential field) and by
    *value shape* (anything matching a known credential pattern), recursing into
    nested mappings and sequences.
    """
    return _redact_mapping(dict(event_dict), depth=0)


def _shared_processors(*, redact: bool) -> list[Processor]:
    processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]
    if redact:
        processors.append(redact_processor)
    return processors


def configure_logging(
    config: LoggingConfig,
    *,
    log_file: Path | None = None,
) -> None:
    """Install the structlog + stdlib logging configuration for this process.

    Idempotent: existing root handlers are replaced, so calling it twice (a CLI
    that reloads config, a test that reconfigures) does not duplicate output.

    Args:
        config: Level, formats, and rotation policy.
        log_file: Destination for the JSON sink. Required when
            ``config.file_enabled`` is set; its parent directory is created.
    """
    shared = _shared_processors(redact=config.redact_secrets)

    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    console_renderer: Processor = (
        structlog.processors.JSONRenderer()
        if config.console_format == "json"
        else structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())
    )

    handlers: list[logging.Handler] = []

    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                console_renderer,
            ],
        )
    )
    handlers.append(console_handler)

    if config.file_enabled:
        if log_file is None:
            raise ValueError("logging.file_enabled is true but no log_file was supplied")
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            filename=log_file,
            maxBytes=config.max_bytes,
            backupCount=config.backup_count,
            encoding="utf-8",
        )
        file_handler.setFormatter(
            structlog.stdlib.ProcessorFormatter(
                foreign_pre_chain=shared,
                processors=[
                    structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                    structlog.processors.format_exc_info,
                    structlog.processors.JSONRenderer(),
                ],
            )
        )
        handlers.append(file_handler)

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
        existing.close()
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(config.level)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Return a bound logger, conventionally named after the calling module."""
    return structlog.stdlib.get_logger(name)


def new_correlation_id() -> str:
    """Mint a fresh correlation id."""
    return uuid4().hex


def bind_correlation_id(correlation_id: str | None = None) -> str:
    """Bind a correlation id to the ambient logging context and return it.

    Prefer :func:`correlation_scope` where the lifetime is bounded; this exists
    for long-lived entrypoints that bind once at startup.
    """
    resolved = correlation_id or new_correlation_id()
    structlog.contextvars.bind_contextvars(**{CORRELATION_ID_KEY: resolved})
    return resolved


@contextmanager
def correlation_scope(correlation_id: str | None = None) -> Iterator[str]:
    """Bind a correlation id for the duration of the block, then restore.

    Restores the previous value on exit, so nested scopes -- a per-signal id
    inside a per-cycle id -- behave the way you would expect.
    """
    resolved = correlation_id or new_correlation_id()
    tokens = structlog.contextvars.bind_contextvars(**{CORRELATION_ID_KEY: resolved})
    try:
        yield resolved
    finally:
        structlog.contextvars.reset_contextvars(**tokens)


def clear_context() -> None:
    """Drop all context-local bindings. Intended for test isolation."""
    structlog.contextvars.clear_contextvars()
