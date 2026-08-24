"""The broker protocol and its two stub implementations.

The point of a :class:`typing.Protocol` here is that adapters satisfy it
*structurally*. These tests therefore check three separate things that are easy
to conflate: that the adapters do not inherit from the protocol, that they
nonetheless satisfy it, and that their signatures have not drifted from it --
which ``isinstance`` alone would never catch.
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.execution.alpaca import AlpacaBroker
from src.execution.backtest import BacktestBroker
from src.execution.base import BrokerAdapter

ADAPTERS = [BacktestBroker, AlpacaBroker]

#: The complete protocol surface. Adding a method to BrokerAdapter without
#: updating this list is itself a failure -- new surface needs new stubs.
PROTOCOL_METHODS = (
    "get_account",
    "get_positions",
    "submit_order",
    "cancel_order",
    "get_quote",
    "get_option_chain",
    "is_market_open",
)


def _call_arguments(sample_order_intent):
    return {
        "get_account": (),
        "get_positions": (),
        "submit_order": (sample_order_intent,),
        "cancel_order": ("ord-1",),
        "get_quote": ("AAPL",),
        "get_option_chain": ("AAPL",),
        "is_market_open": (),
    }


def test_protocol_surface_is_exactly_as_specified():
    declared = {
        name
        for name, value in vars(BrokerAdapter).items()
        if not name.startswith("_") and inspect.isfunction(value)
    }
    assert declared == set(PROTOCOL_METHODS)


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_adapter_satisfies_protocol_structurally(adapter):
    assert isinstance(adapter(), BrokerAdapter)


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_adapter_does_not_inherit_from_protocol(adapter):
    """Structural satisfaction, not nominal: adapters stay decoupled from engine types."""
    assert BrokerAdapter not in adapter.__mro__


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("method_name", PROTOCOL_METHODS)
def test_adapter_signature_matches_protocol(adapter, method_name):
    expected = inspect.signature(getattr(BrokerAdapter, method_name))
    actual = inspect.signature(getattr(adapter, method_name))
    assert str(actual) == str(expected)


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("method_name", PROTOCOL_METHODS)
def test_every_stub_raises_not_implemented_naming_its_phase(
    adapter, method_name, sample_order_intent
):
    """A stub must say which phase will fill it in, or it becomes a silent gap."""
    args = _call_arguments(sample_order_intent)[method_name]
    with pytest.raises(NotImplementedError) as excinfo:
        getattr(adapter(), method_name)(*args)
    message = str(excinfo.value)
    assert message.startswith("TODO Phase")
    assert ":" in message, "stub message must explain what the phase will do"


def test_backtest_and_alpaca_name_different_phases():
    """The simulator lands before live execution; the messages should say so."""
    with pytest.raises(NotImplementedError) as backtest_error:
        BacktestBroker().is_market_open()
    with pytest.raises(NotImplementedError) as alpaca_error:
        AlpacaBroker().is_market_open()
    assert str(backtest_error.value) != str(alpaca_error.value)


def test_a_test_double_also_satisfies_the_protocol(sample_account, sample_quote):
    """The protocol must be satisfiable without importing anything from src.execution."""

    class StubBroker:
        def get_account(self):
            return sample_account

        def get_positions(self):
            return []

        def submit_order(self, intent):
            return intent

        def cancel_order(self, broker_order_id):
            return None

        def get_quote(self, symbol):
            return sample_quote

        def get_option_chain(self, underlying, **filters):
            return []

        def is_market_open(self):
            return True

    broker = StubBroker()
    assert isinstance(broker, BrokerAdapter)
    assert broker.get_account().equity == Decimal("100000.00")
    assert broker.get_quote("AAPL").timestamp == datetime(2024, 3, 15, 14, 30, tzinfo=UTC)
