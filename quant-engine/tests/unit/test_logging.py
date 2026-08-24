"""Structured logging: sinks, correlation ids, and redaction.

The redaction tests matter most. Logs are the artefact most likely to be
shipped off the trading host, pasted into a ticket, or read by someone who
should not hold live credentials, so a leak here is a leak everywhere.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
from pathlib import Path

import pytest

from src.config import LoggingConfig
from src.monitoring.logging import (
    CORRELATION_ID_KEY,
    bind_correlation_id,
    clear_context,
    configure_logging,
    correlation_scope,
    get_logger,
    new_correlation_id,
    redact_processor,
)
from src.monitoring.patterns import REDACTION_PLACEHOLDER

# Assembled at runtime so this test file never itself contains a key-shaped literal.
FAKE_ALPACA_KEY = "PK" + "A1B2C3D4E5F6G7H8J9K0"
FAKE_THETA_TOKEN = "td1_prod_" + "abcdef0123456789" * 2


def _logging_config(**overrides: object) -> LoggingConfig:
    base = {
        "level": "INFO",
        "console_format": "human",
        "file_enabled": True,
        "file_name": "test.jsonl",
        "max_bytes": 1024,
        "backup_count": 2,
        "redact_secrets": True,
    }
    return LoggingConfig(**{**base, **overrides})


@pytest.fixture
def log_file(tmp_path: Path) -> Path:
    return tmp_path / "logs" / "test.jsonl"


def _records(log_file: Path) -> list[dict]:
    return [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]


# --------------------------------------------------------------------------- #
# Sinks                                                                        #
# --------------------------------------------------------------------------- #
def test_writes_json_lines_to_the_configured_file(restore_logging, log_file):
    configure_logging(_logging_config(), log_file=log_file)
    get_logger("test").info("order_submitted", symbol="AAPL", quantity=3)

    records = _records(log_file)
    assert len(records) == 1
    assert records[0]["event"] == "order_submitted"
    assert records[0]["symbol"] == "AAPL"
    assert records[0]["quantity"] == 3
    assert records[0]["level"] == "info"
    assert records[0]["logger"] == "test"
    assert records[0]["timestamp"].endswith("Z")


def test_creates_the_log_directory(restore_logging, log_file):
    assert not log_file.parent.exists()
    configure_logging(_logging_config(), log_file=log_file)
    assert log_file.parent.is_dir()


def test_file_sink_rotates(restore_logging, log_file):
    configure_logging(_logging_config(max_bytes=2048, backup_count=7), log_file=log_file)
    handlers = [
        h
        for h in logging.getLogger().handlers
        if isinstance(h, logging.handlers.RotatingFileHandler)
    ]
    assert len(handlers) == 1
    assert handlers[0].maxBytes == 2048
    assert handlers[0].backupCount == 7


def test_file_sink_can_be_disabled(restore_logging):
    configure_logging(_logging_config(file_enabled=False))
    assert not [
        h
        for h in logging.getLogger().handlers
        if isinstance(h, logging.handlers.RotatingFileHandler)
    ]


def test_enabled_file_sink_without_a_path_is_a_configuration_error(restore_logging):
    with pytest.raises(ValueError, match="no log_file was supplied"):
        configure_logging(_logging_config(file_enabled=True), log_file=None)


def test_console_sink_is_always_present(restore_logging, log_file):
    configure_logging(_logging_config(), log_file=log_file)
    stream_handlers = [
        h
        for h in logging.getLogger().handlers
        if isinstance(h, logging.StreamHandler)
        and not isinstance(h, logging.handlers.RotatingFileHandler)
    ]
    assert len(stream_handlers) == 1


def test_reconfiguring_does_not_duplicate_handlers(restore_logging, log_file):
    configure_logging(_logging_config(), log_file=log_file)
    first = len(logging.getLogger().handlers)
    configure_logging(_logging_config(), log_file=log_file)
    assert len(logging.getLogger().handlers) == first


def test_level_is_respected(restore_logging, log_file):
    configure_logging(_logging_config(level="WARNING"), log_file=log_file)
    log = get_logger("test")
    log.info("suppressed")
    log.warning("kept")
    assert [record["event"] for record in _records(log_file)] == ["kept"]


def test_json_console_format_is_accepted(restore_logging, log_file):
    configure_logging(_logging_config(console_format="json"), log_file=log_file)
    get_logger("test").info("ok")
    assert _records(log_file)[0]["event"] == "ok"


# --------------------------------------------------------------------------- #
# Correlation ids                                                              #
# --------------------------------------------------------------------------- #
def test_correlation_id_reaches_every_record_in_scope(restore_logging, log_file):
    """One signal's whole life -- sizing, submission, fill -- shares an id."""
    configure_logging(_logging_config(), log_file=log_file)
    log = get_logger("test")

    with correlation_scope("signal-42"):
        log.info("signal_generated")
        log.info("position_sized")
        log.info("order_submitted")
    log.info("unrelated_heartbeat")

    records = _records(log_file)
    assert [r.get(CORRELATION_ID_KEY) for r in records] == [
        "signal-42",
        "signal-42",
        "signal-42",
        None,
    ]


def test_correlation_scope_restores_the_previous_id(restore_logging, log_file):
    configure_logging(_logging_config(), log_file=log_file)
    log = get_logger("test")

    with correlation_scope("outer"):
        log.info("a")
        with correlation_scope("inner"):
            log.info("b")
        log.info("c")

    assert [r[CORRELATION_ID_KEY] for r in _records(log_file)] == ["outer", "inner", "outer"]


def test_correlation_scope_generates_an_id_when_none_is_given():
    with correlation_scope() as generated:
        assert generated
        assert len(generated) == 32


def test_bind_correlation_id_persists_until_cleared(restore_logging, log_file):
    configure_logging(_logging_config(), log_file=log_file)
    bound = bind_correlation_id("startup-1")
    get_logger("test").info("a")
    clear_context()
    get_logger("test").info("b")

    records = _records(log_file)
    assert bound == "startup-1"
    assert records[0][CORRELATION_ID_KEY] == "startup-1"
    assert CORRELATION_ID_KEY not in records[1]


def test_new_correlation_ids_are_unique():
    assert new_correlation_id() != new_correlation_id()


# --------------------------------------------------------------------------- #
# Redaction                                                                    #
# --------------------------------------------------------------------------- #
def test_redacts_by_key_name():
    result = redact_processor(None, "info", {"event": "auth", "api_key": "short", "qty": 3})
    assert result["api_key"] == REDACTION_PLACEHOLDER
    assert result["qty"] == 3


def test_redacts_by_value_shape():
    result = redact_processor(None, "info", {"event": f"connecting with {FAKE_ALPACA_KEY}"})
    assert FAKE_ALPACA_KEY not in result["event"]
    assert REDACTION_PLACEHOLDER in result["event"]


def test_redacts_inside_nested_structures():
    result = redact_processor(
        None,
        "info",
        {
            "event": "request",
            "headers": {"Authorization": "Bearer x", "Accept": "application/json"},
            "urls": [f"https://api?token={FAKE_THETA_TOKEN}"],
        },
    )
    assert result["headers"]["Authorization"] == REDACTION_PLACEHOLDER
    assert result["headers"]["Accept"] == "application/json"
    assert FAKE_THETA_TOKEN not in result["urls"][0]


def test_leaves_ordinary_trading_fields_alone():
    event = {
        "event": "order_submitted",
        "occ_symbol": "AAPL  240119C00150000",
        "correlation_id": "signal-42",
        "delta": 0.45,
    }
    assert redact_processor(None, "info", event) == event


def test_redaction_applies_to_the_file_sink(restore_logging, log_file):
    configure_logging(_logging_config(), log_file=log_file)
    get_logger("test").info("connecting", thetadata_key=FAKE_THETA_TOKEN)

    raw = log_file.read_text(encoding="utf-8")
    assert FAKE_THETA_TOKEN not in raw
    assert REDACTION_PLACEHOLDER in raw


def test_redaction_can_be_disabled_which_proves_the_processor_does_the_work(
    restore_logging, log_file
):
    configure_logging(_logging_config(redact_secrets=False), log_file=log_file)
    get_logger("test").info("connecting", note=FAKE_THETA_TOKEN)
    assert FAKE_THETA_TOKEN in log_file.read_text(encoding="utf-8")
