"""Alpaca broker adapter for both paper and live trading.

Paper and live differ only in the base URL and credentials supplied by
``Secrets``; there is deliberately no separate paper implementation, so the code
path exercised in paper is the code path that trades real money.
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

_PHASE = "Phase 7 (live execution)"


class AlpacaBroker:
    """HTTP adapter over the Alpaca trading and market-data APIs.

    Structurally satisfies :class:`~src.execution.base.BrokerAdapter`; it does
    not inherit from it, by design.
    """

    def get_account(self) -> Account:
        """Fetch account equity, cash, and options buying power."""
        raise NotImplementedError(f"TODO {_PHASE}: GET /v2/account and map onto Account")

    def get_positions(self) -> list[Position]:
        """Fetch all open positions, equity and option alike."""
        raise NotImplementedError(f"TODO {_PHASE}: GET /v2/positions and map onto Position")

    def submit_order(self, intent: OrderIntent) -> OrderResult:
        """Submit an order, retrying idempotently on transient failures."""
        raise NotImplementedError(
            f"TODO {_PHASE}: POST /v2/orders with a client order id for idempotent retry"
        )

    def cancel_order(self, broker_order_id: str) -> None:
        """Cancel a working order."""
        raise NotImplementedError(f"TODO {_PHASE}: DELETE /v2/orders/{{id}}")

    def get_quote(self, symbol: str) -> Quote:
        """Fetch the latest NBBO for an equity ticker or OCC option symbol."""
        raise NotImplementedError(
            f"TODO {_PHASE}: GET /v2/stocks/{{symbol}}/quotes/latest "
            f"or /v1beta1/options/quotes/latest"
        )

    def get_option_chain(self, underlying: str, **filters: Any) -> list[OptionContract]:
        """Fetch tradable contracts for an underlying."""
        raise NotImplementedError(
            f"TODO {_PHASE}: GET /v2/options/contracts with expiry and strike filters"
        )

    def is_market_open(self) -> bool:
        """Check the exchange clock."""
        raise NotImplementedError(f"TODO {_PHASE}: GET /v2/clock")
