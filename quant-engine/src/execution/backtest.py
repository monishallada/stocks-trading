"""Simulated broker adapter used by the backtest engine.

Every method is a stub. The class exists now so that the rest of the engine can
be written and type-checked against :class:`~src.execution.base.BrokerAdapter`
with a second implementation in hand, which is what keeps the protocol honest --
a protocol with one implementation is just that implementation's shape.
"""

from __future__ import annotations

from typing import Any

from src.execution.base import (
    Account,
    OptionContract,
    OrderIntent,
    OrderResult,
    Position,
    Quote,
)

_PHASE = "Phase 5 (backtest engine)"


class BacktestBroker:
    """Deterministic replay-driven broker simulator.

    Structurally satisfies :class:`~src.execution.base.BrokerAdapter`; it does
    not inherit from it, by design.
    """

    def get_account(self) -> Account:
        """Return simulated account state derived from the ledger."""
        raise NotImplementedError(f"TODO {_PHASE}: derive account state from the simulated ledger")

    def get_positions(self) -> list[Position]:
        """Return simulated open positions."""
        raise NotImplementedError(f"TODO {_PHASE}: track open positions in the simulated ledger")

    def submit_order(self, intent: OrderIntent) -> OrderResult:
        """Simulate a fill against replayed quotes, including slippage."""
        raise NotImplementedError(
            f"TODO {_PHASE}: model fills against replayed NBBO with a slippage model"
        )

    def cancel_order(self, broker_order_id: str) -> None:
        """Remove a working order from the simulated book."""
        raise NotImplementedError(f"TODO {_PHASE}: drop the order from the simulated working book")

    def get_quote(self, symbol: str) -> Quote:
        """Return the replayed top of book at the current simulation clock."""
        raise NotImplementedError(
            f"TODO {_PHASE}: serve point-in-time quotes from the replay store"
        )

    def get_option_chain(self, underlying: str, **filters: Any) -> list[OptionContract]:
        """Return the historical chain snapshot at the current simulation clock."""
        raise NotImplementedError(
            f"TODO {_PHASE}: serve point-in-time chains from the ThetaData snapshot store"
        )

    def is_market_open(self) -> bool:
        """Return whether the simulation clock sits inside a regular session."""
        raise NotImplementedError(f"TODO {_PHASE}: consult the exchange calendar at the sim clock")
