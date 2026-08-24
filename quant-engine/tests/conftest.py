"""Shared fixtures.

The timestamp fixture is deliberately frozen rather than ``now()``: a test that
depends on the wall clock is a test that fails at a boundary you did not choose.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import structlog

from src.config import PROJECT_ROOT, reset_settings_cache
from src.execution.base import (
    Account,
    AssetClass,
    Bar,
    Greeks,
    OptionContract,
    OptionRight,
    OptionsTradingLevel,
    OrderIntent,
    OrderResult,
    OrderStatus,
    Position,
    PositionIntent,
    Quote,
    Side,
)
from src.monitoring.logging import clear_context

#: A fixed, timezone-aware instant: 2024-03-15 14:30 UTC (a Friday, mid-session).
FROZEN_NOW = datetime(2024, 3, 15, 14, 30, 0, tzinfo=UTC)

#: Environment variables that must not leak in from the developer's shell.
SECRET_ENV_VARS = (
    "ALPACA_API_KEY_ID",
    "ALPACA_SECRET_KEY",
    "ALPACA_BASE_URL",
    "THETADATA_KEY",
    "FMP_API_KEY",
)


@pytest.fixture
def frozen_now() -> datetime:
    """A fixed tz-aware UTC instant used by every time-dependent fixture."""
    return FROZEN_NOW


@pytest.fixture
def project_root() -> Path:
    """The repository's project root (the directory containing ``config/``)."""
    return PROJECT_ROOT


@pytest.fixture
def config_dir(project_root: Path) -> Path:
    """The real ``config/`` directory shipped with the project."""
    return project_root / "config"


@pytest.fixture
def sample_contract() -> OptionContract:
    """A plain AAPL call: 2024-01-19 expiry, 150 strike, standard multiplier."""
    return OptionContract(
        underlying="AAPL",
        expiry=date(2024, 1, 19),
        strike=Decimal("150"),
        right=OptionRight.CALL,
    )


@pytest.fixture
def sample_quote(frozen_now: datetime) -> Quote:
    """A well-formed two-sided option quote with a 10-cent spread."""
    return Quote(
        symbol="AAPL  240119C00150000",
        bid=Decimal("4.20"),
        ask=Decimal("4.30"),
        bid_size=12,
        ask_size=8,
        timestamp=frozen_now,
    )


@pytest.fixture
def sample_bar(frozen_now: datetime) -> Bar:
    """A well-formed daily equity bar with feed provenance recorded."""
    return Bar(
        symbol="AAPL",
        open=Decimal("185.50"),
        high=Decimal("188.25"),
        low=Decimal("184.75"),
        close=Decimal("187.10"),
        volume=52_318_400,
        timestamp=frozen_now,
        feed_provenance="alpaca:iex",
    )


@pytest.fixture
def sample_greeks() -> Greeks:
    """Greeks near the strategy's 0.45 delta target."""
    return Greeks(delta=0.45, gamma=0.031, theta=-0.084, vega=0.152, rho=0.061, implied_vol=0.34)


@pytest.fixture
def sample_order_intent(sample_contract: OptionContract) -> OrderIntent:
    """A buy-to-open limit order for three contracts."""
    return OrderIntent(
        asset_class=AssetClass.OPTION,
        contract=sample_contract,
        side=Side.BUY,
        position_intent=PositionIntent.BUY_TO_OPEN,
        quantity=3,
        limit_price=Decimal("4.25"),
        correlation_id="corr-0001",
    )


@pytest.fixture
def sample_order_result(frozen_now: datetime) -> OrderResult:
    """A completely filled order acknowledgement."""
    return OrderResult(
        broker_order_id="ord-abc-123",
        status=OrderStatus.FILLED,
        filled_qty=3,
        filled_avg_price=Decimal("4.27"),
        submitted_at=frozen_now,
        filled_at=frozen_now,
        raw_response={"id": "ord-abc-123", "status": "filled"},
        correlation_id="corr-0001",
    )


@pytest.fixture
def sample_position(sample_contract: OptionContract, frozen_now: datetime) -> Position:
    """A long three-lot option position showing an unrealised gain."""
    return Position(
        contract=sample_contract,
        quantity=3,
        avg_entry_price=Decimal("4.27"),
        current_price=Decimal("5.10"),
        unrealized_pnl=Decimal("249.00"),
        opened_at=frozen_now,
    )


@pytest.fixture
def sample_account() -> Account:
    """A funded account approved for long options."""
    return Account(
        equity=Decimal("100000.00"),
        cash=Decimal("42500.00"),
        buying_power=Decimal("85000.00"),
        options_buying_power=Decimal("42500.00"),
        options_trading_level=OptionsTradingLevel.LONG,
    )


@pytest.fixture(autouse=True)
def _isolated_log_context() -> Iterator[None]:
    """Guarantee no correlation id leaks between tests."""
    clear_context()
    yield
    clear_context()


@pytest.fixture
def restore_logging() -> Iterator[None]:
    """Snapshot and restore global logging state around a test that reconfigures it."""
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    saved_config = structlog.get_config()
    yield
    # Close handlers the test opened, or their file objects are finalised by the
    # garbage collector and surface as ResourceWarnings in unrelated tests.
    for handler in list(root.handlers):
        root.removeHandler(handler)
        if handler not in saved_handlers:
            handler.close()
    for handler in saved_handlers:
        root.addHandler(handler)
    root.setLevel(saved_level)
    structlog.configure(**saved_config)


@pytest.fixture
def clean_settings_cache() -> Iterator[None]:
    """Clear the cached settings singleton on both sides of a test."""
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def no_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every credential variable so tests see a known-empty environment."""
    for name in SECRET_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
