"""Validation behaviour of the core domain models.

Each test pins a specific way the outside world can hand us nonsense -- a
crossed quote, a naive timestamp, a float price, an order whose side
contradicts its intent -- and asserts we refuse it at the boundary rather than
carrying it into sizing or execution.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.execution.base import (
    Account,
    AssetClass,
    Bar,
    Greeks,
    OptionsTradingLevel,
    OrderIntent,
    OrderResult,
    OrderStatus,
    OrderType,
    Position,
    PositionIntent,
    Quote,
    Side,
    TimeInForce,
)

EASTERN = timezone(timedelta(hours=-4))


# --------------------------------------------------------------------------- #
# Cross-cutting invariants                                                     #
# --------------------------------------------------------------------------- #
def test_money_fields_reject_float(frozen_now):
    """Binary floats cannot represent decimal prices, so they are refused outright."""
    with pytest.raises(ValidationError, match="must not be float"):
        Quote(
            symbol="AAPL",
            bid=4.2,
            ask=Decimal("4.30"),
            bid_size=1,
            ask_size=1,
            timestamp=frozen_now,
        )


def test_money_fields_accept_str_and_int(frozen_now):
    quote = Quote(symbol="AAPL", bid="4.20", ask=5, bid_size=1, ask_size=1, timestamp=frozen_now)
    assert quote.bid == Decimal("4.20")
    assert quote.ask == Decimal(5)


def test_naive_timestamps_are_rejected():
    with pytest.raises(ValidationError, match="timezone-aware"):
        Quote(
            symbol="AAPL",
            bid=Decimal("1"),
            ask=Decimal("2"),
            bid_size=1,
            ask_size=1,
            timestamp=datetime(2024, 3, 15, 14, 30),
        )


def test_aware_timestamps_are_normalised_to_utc():
    quote = Quote(
        symbol="AAPL",
        bid=Decimal("1"),
        ask=Decimal("2"),
        bid_size=1,
        ask_size=1,
        timestamp=datetime(2024, 3, 15, 10, 30, tzinfo=EASTERN),
    )
    assert quote.timestamp.tzinfo is UTC
    assert quote.timestamp == datetime(2024, 3, 15, 14, 30, tzinfo=UTC)


def test_domain_models_are_frozen(sample_quote):
    with pytest.raises(ValidationError):
        sample_quote.bid = Decimal("9.99")


def test_domain_models_forbid_unknown_fields(frozen_now):
    with pytest.raises(ValidationError):
        Quote(
            symbol="AAPL",
            bid=Decimal("1"),
            ask=Decimal("2"),
            bid_size=1,
            ask_size=1,
            timestamp=frozen_now,
            exchange="XNAS",
        )


# --------------------------------------------------------------------------- #
# Quote                                                                        #
# --------------------------------------------------------------------------- #
def test_quote_derived_prices_are_exact_decimals(sample_quote):
    assert sample_quote.mid == Decimal("4.25")
    assert sample_quote.spread == Decimal("0.10")
    assert sample_quote.spread_pct == pytest.approx(Decimal("0.0235294"), abs=Decimal("1e-6"))


def test_quote_rejects_crossed_market(frozen_now):
    with pytest.raises(ValidationError, match="crossed quote"):
        Quote(
            symbol="AAPL",
            bid=Decimal("4.40"),
            ask=Decimal("4.30"),
            bid_size=1,
            ask_size=1,
            timestamp=frozen_now,
        )


def test_quote_allows_locked_market(frozen_now):
    """Bid == ask is locked, not crossed, and is a real state at the open."""
    quote = Quote(
        symbol="AAPL",
        bid=Decimal("4.30"),
        ask=Decimal("4.30"),
        bid_size=1,
        ask_size=1,
        timestamp=frozen_now,
    )
    assert quote.spread == Decimal("0")
    assert quote.spread_pct == Decimal("0")


@pytest.mark.parametrize(("bid_size", "ask_size"), [(0, 5), (5, 0), (-1, 5), (5, -1)])
def test_quote_rejects_non_positive_sizes(frozen_now, bid_size, ask_size):
    with pytest.raises(ValidationError):
        Quote(
            symbol="AAPL",
            bid=Decimal("4.20"),
            ask=Decimal("4.30"),
            bid_size=bid_size,
            ask_size=ask_size,
            timestamp=frozen_now,
        )


def test_quote_rejects_non_positive_ask(frozen_now):
    """A zero ask makes spread_pct undefined, so it is refused rather than special-cased."""
    with pytest.raises(ValidationError):
        Quote(
            symbol="AAPL",
            bid=Decimal("0"),
            ask=Decimal("0"),
            bid_size=1,
            ask_size=1,
            timestamp=frozen_now,
        )


def test_quote_allows_zero_bid(frozen_now):
    """Deep out-of-the-money options genuinely trade with no bid."""
    quote = Quote(
        symbol="AAPL",
        bid=Decimal("0"),
        ask=Decimal("0.05"),
        bid_size=1,
        ask_size=1,
        timestamp=frozen_now,
    )
    assert quote.mid == Decimal("0.025")


# --------------------------------------------------------------------------- #
# Bar                                                                          #
# --------------------------------------------------------------------------- #
def test_bar_accepts_consistent_ohlc(sample_bar):
    assert sample_bar.low <= sample_bar.open <= sample_bar.high
    assert sample_bar.feed_provenance == "alpaca:iex"


@pytest.mark.parametrize(
    ("open_", "high", "low", "close", "match"),
    [
        ("1", "2", "3", "1", "low 3 exceeds high 2"),
        ("5", "2", "1", "1", r"open 5 outside"),
        ("1", "2", "1", "9", r"close 9 outside"),
        ("0.5", "2", "1", "1", r"open 0.5 outside"),
    ],
)
def test_bar_rejects_inconsistent_ohlc(frozen_now, open_, high, low, close, match):
    with pytest.raises(ValidationError, match=match):
        Bar(
            symbol="AAPL",
            open=Decimal(open_),
            high=Decimal(high),
            low=Decimal(low),
            close=Decimal(close),
            volume=1,
            timestamp=frozen_now,
            feed_provenance="test",
        )


def test_bar_rejects_negative_volume(frozen_now):
    with pytest.raises(ValidationError):
        Bar(
            symbol="AAPL",
            open=Decimal("1"),
            high=Decimal("2"),
            low=Decimal("1"),
            close=Decimal("1"),
            volume=-1,
            timestamp=frozen_now,
            feed_provenance="test",
        )


def test_bar_requires_feed_provenance(frozen_now):
    """Provenance is mandatory: vendor disagreements are unadjudicable without it."""
    with pytest.raises(ValidationError):
        Bar(
            symbol="AAPL",
            open=Decimal("1"),
            high=Decimal("2"),
            low=Decimal("1"),
            close=Decimal("1"),
            volume=0,
            timestamp=frozen_now,
            feed_provenance="",
        )


# --------------------------------------------------------------------------- #
# Greeks                                                                       #
# --------------------------------------------------------------------------- #
def test_greeks_accepts_target_delta(sample_greeks):
    assert sample_greeks.delta == pytest.approx(0.45)


@pytest.mark.parametrize(
    "overrides",
    [
        {"delta": 1.5},
        {"delta": -1.5},
        {"gamma": -0.1},
        {"vega": -0.1},
        {"implied_vol": 0.0},
        {"implied_vol": -0.2},
    ],
)
def test_greeks_rejects_impossible_values(overrides):
    base = {
        "delta": 0.45,
        "gamma": 0.03,
        "theta": -0.08,
        "vega": 0.15,
        "rho": 0.06,
        "implied_vol": 0.34,
    }
    with pytest.raises(ValidationError):
        Greeks(**{**base, **overrides})


def test_put_delta_may_be_negative():
    assert (
        Greeks(delta=-0.45, gamma=0.03, theta=-0.08, vega=0.15, rho=-0.06, implied_vol=0.34).delta
        < 0
    )


# --------------------------------------------------------------------------- #
# Enums                                                                        #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("intent", "side", "opens"),
    [
        (PositionIntent.BUY_TO_OPEN, Side.BUY, True),
        (PositionIntent.SELL_TO_CLOSE, Side.SELL, False),
        (PositionIntent.SELL_TO_OPEN, Side.SELL, True),
        (PositionIntent.BUY_TO_CLOSE, Side.BUY, False),
    ],
)
def test_position_intent_implies_side_and_direction(intent, side, opens):
    assert intent.side is side
    assert intent.opens is opens


@pytest.mark.parametrize(
    ("status", "terminal"),
    [
        (OrderStatus.FILLED, True),
        (OrderStatus.CANCELED, True),
        (OrderStatus.REJECTED, True),
        (OrderStatus.EXPIRED, True),
        (OrderStatus.NEW, False),
        (OrderStatus.PARTIALLY_FILLED, False),
        (OrderStatus.ACCEPTED, False),
        (OrderStatus.PENDING_NEW, False),
    ],
)
def test_order_status_terminality(status, terminal):
    assert status.is_terminal is terminal


def test_options_trading_level_is_ordered():
    assert OptionsTradingLevel.DISABLED < OptionsTradingLevel.LONG < OptionsTradingLevel.SPREADS


# --------------------------------------------------------------------------- #
# OrderIntent                                                                  #
# --------------------------------------------------------------------------- #
def test_order_intent_resolves_instrument_symbol(sample_order_intent):
    assert sample_order_intent.instrument_symbol == "AAPL  240119C00150000"


def test_order_intent_generates_a_correlation_id(sample_contract):
    def build():
        return OrderIntent(
            asset_class=AssetClass.OPTION,
            contract=sample_contract,
            side=Side.BUY,
            position_intent=PositionIntent.BUY_TO_OPEN,
            quantity=1,
            limit_price=Decimal("1"),
        )

    first, second = build(), build()
    assert first.correlation_id and first.correlation_id != second.correlation_id


def test_order_intent_rejects_side_contradicting_intent(sample_contract):
    with pytest.raises(ValidationError, match="contradicts position_intent"):
        OrderIntent(
            asset_class=AssetClass.OPTION,
            contract=sample_contract,
            side=Side.SELL,
            position_intent=PositionIntent.BUY_TO_OPEN,
            quantity=1,
            limit_price=Decimal("1"),
        )


def test_order_intent_requires_contract_for_options():
    with pytest.raises(ValidationError, match="asset_class=option requires"):
        OrderIntent(
            asset_class=AssetClass.OPTION,
            symbol="AAPL",
            side=Side.BUY,
            position_intent=PositionIntent.BUY_TO_OPEN,
            quantity=1,
            limit_price=Decimal("1"),
        )


def test_order_intent_requires_symbol_for_equities(sample_contract):
    with pytest.raises(ValidationError, match="asset_class=equity requires"):
        OrderIntent(
            asset_class=AssetClass.EQUITY,
            contract=sample_contract,
            side=Side.BUY,
            position_intent=PositionIntent.BUY_TO_OPEN,
            quantity=1,
            limit_price=Decimal("1"),
        )


def test_order_intent_rejects_both_instrument_references(sample_contract):
    with pytest.raises(ValidationError, match="exactly one of"):
        OrderIntent(
            asset_class=AssetClass.OPTION,
            symbol="AAPL",
            contract=sample_contract,
            side=Side.BUY,
            position_intent=PositionIntent.BUY_TO_OPEN,
            quantity=1,
            limit_price=Decimal("1"),
        )


def test_order_intent_rejects_no_instrument_reference():
    with pytest.raises(ValidationError, match="exactly one of"):
        OrderIntent(
            asset_class=AssetClass.EQUITY,
            side=Side.BUY,
            position_intent=PositionIntent.BUY_TO_OPEN,
            quantity=1,
            limit_price=Decimal("1"),
        )


@pytest.mark.parametrize(
    ("order_type", "limit_price", "stop_price", "match"),
    [
        (OrderType.LIMIT, None, None, "requires a limit_price"),
        (OrderType.MARKET, Decimal("1"), None, "must not carry a limit_price"),
        (OrderType.STOP, None, None, "requires a stop_price"),
        (OrderType.STOP_LIMIT, Decimal("1"), None, "requires a stop_price"),
        (OrderType.STOP_LIMIT, None, Decimal("1"), "requires a limit_price"),
        (OrderType.LIMIT, Decimal("1"), Decimal("1"), "must not carry a stop_price"),
    ],
)
def test_order_intent_price_fields_must_match_order_type(
    sample_contract, order_type, limit_price, stop_price, match
):
    with pytest.raises(ValidationError, match=match):
        OrderIntent(
            asset_class=AssetClass.OPTION,
            contract=sample_contract,
            side=Side.BUY,
            position_intent=PositionIntent.BUY_TO_OPEN,
            quantity=1,
            order_type=order_type,
            limit_price=limit_price,
            stop_price=stop_price,
        )


def test_order_intent_market_order_needs_no_prices(sample_contract):
    intent = OrderIntent(
        asset_class=AssetClass.OPTION,
        contract=sample_contract,
        side=Side.SELL,
        position_intent=PositionIntent.SELL_TO_CLOSE,
        quantity=3,
        order_type=OrderType.MARKET,
        tif=TimeInForce.IOC,
    )
    assert intent.limit_price is None
    assert intent.tif is TimeInForce.IOC


@pytest.mark.parametrize("quantity", [0, -1])
def test_order_intent_rejects_non_positive_quantity(sample_contract, quantity):
    with pytest.raises(ValidationError):
        OrderIntent(
            asset_class=AssetClass.OPTION,
            contract=sample_contract,
            side=Side.BUY,
            position_intent=PositionIntent.BUY_TO_OPEN,
            quantity=quantity,
            limit_price=Decimal("1"),
        )


# --------------------------------------------------------------------------- #
# OrderResult                                                                  #
# --------------------------------------------------------------------------- #
def test_order_result_round_trips_raw_response(sample_order_result):
    assert sample_order_result.raw_response["status"] == "filled"
    assert sample_order_result.correlation_id == "corr-0001"


def test_order_result_allows_unfilled_acknowledgement(frozen_now):
    result = OrderResult(
        broker_order_id="ord-1", status=OrderStatus.ACCEPTED, submitted_at=frozen_now
    )
    assert result.filled_qty == 0
    assert result.filled_avg_price is None


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"status": OrderStatus.PARTIALLY_FILLED, "filled_qty": 2}, "requires filled_avg_price"),
        (
            {"status": OrderStatus.ACCEPTED, "filled_qty": 0, "filled_avg_price": Decimal("1")},
            "filled_qty is 0",
        ),
        ({"status": OrderStatus.FILLED, "filled_qty": 0}, "requires filled_qty > 0"),
    ],
)
def test_order_result_rejects_inconsistent_fills(frozen_now, kwargs, match):
    with pytest.raises(ValidationError, match=match):
        OrderResult(broker_order_id="ord-1", submitted_at=frozen_now, **kwargs)


def test_order_result_requires_fill_time_when_filled(frozen_now):
    with pytest.raises(ValidationError, match="requires filled_at"):
        OrderResult(
            broker_order_id="ord-1",
            status=OrderStatus.FILLED,
            filled_qty=1,
            filled_avg_price=Decimal("1"),
            submitted_at=frozen_now,
        )


def test_order_result_rejects_fill_before_submission(frozen_now):
    with pytest.raises(ValidationError, match="precedes"):
        OrderResult(
            broker_order_id="ord-1",
            status=OrderStatus.FILLED,
            filled_qty=1,
            filled_avg_price=Decimal("1"),
            submitted_at=frozen_now,
            filled_at=frozen_now - timedelta(seconds=1),
        )


# --------------------------------------------------------------------------- #
# Position and Account                                                         #
# --------------------------------------------------------------------------- #
def test_position_derives_asset_class_from_instrument(sample_position):
    assert sample_position.asset_class is AssetClass.OPTION
    assert sample_position.is_long is True
    assert sample_position.instrument_symbol == "AAPL  240119C00150000"


def test_equity_position_derives_equity_asset_class(frozen_now):
    position = Position(
        symbol="AAPL",
        quantity=-100,
        avg_entry_price=Decimal("185.50"),
        current_price=Decimal("187.10"),
        unrealized_pnl=Decimal("-160.00"),
        opened_at=frozen_now,
    )
    assert position.asset_class is AssetClass.EQUITY
    assert position.is_long is False


def test_position_rejects_zero_quantity(frozen_now):
    with pytest.raises(ValidationError, match="not a position"):
        Position(
            symbol="AAPL",
            quantity=0,
            avg_entry_price=Decimal("1"),
            current_price=Decimal("1"),
            unrealized_pnl=Decimal("0"),
            opened_at=frozen_now,
        )


def test_account_accepts_integer_trading_level(sample_account):
    assert sample_account.options_trading_level is OptionsTradingLevel.LONG
    assert (
        Account(
            equity=Decimal("1"),
            cash=Decimal("1"),
            buying_power=Decimal("1"),
            options_buying_power=Decimal("1"),
            options_trading_level=3,
        ).options_trading_level
        is OptionsTradingLevel.SPREADS
    )


def test_account_rejects_unknown_trading_level():
    with pytest.raises(ValidationError):
        Account(
            equity=Decimal("1"),
            cash=Decimal("1"),
            buying_power=Decimal("1"),
            options_buying_power=Decimal("1"),
            options_trading_level=9,
        )
