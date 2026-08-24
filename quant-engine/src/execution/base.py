"""Broker-agnostic domain types and the broker adapter protocol.

Three invariants are enforced here by validation rather than by convention, so
that a violation is impossible to construct rather than merely discouraged:

1. **Money is :class:`~decimal.Decimal`.** ``float`` inputs to monetary fields
   are *rejected*, not coerced. Silent binary-float rounding on a strike or a
   fill price is a correctness bug that surfaces months later in a P&L
   reconciliation, so it is refused at the boundary.
2. **Time is timezone-aware UTC.** Naive datetimes are rejected; aware
   datetimes in other zones are normalised to UTC.
3. **Domain objects are immutable.** Every model is frozen, so a ``Quote`` or
   ``Position`` handed to a sizing routine cannot be mutated underneath it.

Nothing in this module performs business logic. It defines what things *are*;
later phases define what to do with them.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import IntEnum, StrEnum
from typing import Annotated, Any, Protocol, Self, runtime_checkable
from uuid import uuid4

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

__all__ = [
    "DEFAULT_OPTION_MULTIPLIER",
    "OCC_SYMBOL_LENGTH",
    "Account",
    "AssetClass",
    "Bar",
    "BrokerAdapter",
    "Greeks",
    "Money",
    "NonNegativeMoney",
    "OptionContract",
    "OptionRight",
    "OptionsTradingLevel",
    "OrderIntent",
    "OrderResult",
    "OrderStatus",
    "OrderType",
    "Position",
    "PositionIntent",
    "PositiveMoney",
    "Quote",
    "Side",
    "TimeInForce",
    "UtcTimestamp",
]

DEFAULT_OPTION_MULTIPLIER = 100
OCC_SYMBOL_LENGTH = 21

_OCC_ROOT_WIDTH = 6
_OCC_STRIKE_SCALE = 3  # OCC encodes strike as strike * 1000
_MAX_OCC_STRIKE = Decimal("99999.999")
_OCC_PATTERN = re.compile(
    r"^(?P<root>[A-Z0-9 ]{6})"
    r"(?P<yy>\d{2})(?P<mm>\d{2})(?P<dd>\d{2})"
    r"(?P<right>[CP])"
    r"(?P<strike>\d{8})$"
)
_UNDERLYING_PATTERN = re.compile(r"^[A-Z][A-Z0-9]{0,5}$")


# --------------------------------------------------------------------------- #
# Annotated scalar types                                                       #
# --------------------------------------------------------------------------- #
def _reject_float(value: object) -> object:
    """Refuse ``float`` for monetary fields; accept ``Decimal``/``int``/``str``."""
    if isinstance(value, float):
        raise ValueError(
            "monetary values must not be float (binary floats cannot represent "
            "decimal prices exactly) -- pass Decimal, int, or str instead"
        )
    return value


def _require_utc(value: datetime) -> datetime:
    """Reject naive datetimes; normalise aware datetimes to UTC."""
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(
            "timestamps must be timezone-aware; got a naive datetime. "
            "Use datetime.now(tz=UTC) or attach an explicit tzinfo."
        )
    return value.astimezone(UTC)


Money = Annotated[Decimal, BeforeValidator(_reject_float)]
"""A signed monetary amount. ``float`` inputs are rejected."""

PositiveMoney = Annotated[Decimal, BeforeValidator(_reject_float), Field(gt=0)]
"""A strictly positive monetary amount."""

NonNegativeMoney = Annotated[Decimal, BeforeValidator(_reject_float), Field(ge=0)]
"""A monetary amount that may be zero but not negative."""

UtcTimestamp = Annotated[datetime, AfterValidator(_require_utc)]
"""A timezone-aware instant, normalised to UTC."""


# --------------------------------------------------------------------------- #
# Enums                                                                        #
# --------------------------------------------------------------------------- #
class Side(StrEnum):
    """Direction of an order at the exchange."""

    BUY = "buy"
    SELL = "sell"


class OrderType(StrEnum):
    """Execution style requested from the broker."""

    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    STOP_LIMIT = "stop_limit"


class TimeInForce(StrEnum):
    """How long an unfilled order remains working."""

    DAY = "day"
    GTC = "gtc"
    IOC = "ioc"
    FOK = "fok"


class AssetClass(StrEnum):
    """The kind of instrument an order or position refers to."""

    EQUITY = "equity"
    OPTION = "option"


class OptionRight(StrEnum):
    """Call or put."""

    CALL = "call"
    PUT = "put"

    @property
    def occ_code(self) -> str:
        """The single OCC symbol character for this right (``C`` or ``P``)."""
        return "C" if self is OptionRight.CALL else "P"

    @classmethod
    def from_occ_code(cls, code: str) -> OptionRight:
        """Invert :attr:`occ_code`."""
        match code.upper():
            case "C":
                return cls.CALL
            case "P":
                return cls.PUT
            case _:
                raise ValueError(f"invalid OCC right code {code!r}; expected 'C' or 'P'")


class PositionIntent(StrEnum):
    """What the order does to the position, which options brokers require."""

    BUY_TO_OPEN = "buy_to_open"
    SELL_TO_CLOSE = "sell_to_close"
    SELL_TO_OPEN = "sell_to_open"
    BUY_TO_CLOSE = "buy_to_close"

    @property
    def side(self) -> Side:
        """The exchange side implied by this intent."""
        if self in (PositionIntent.BUY_TO_OPEN, PositionIntent.BUY_TO_CLOSE):
            return Side.BUY
        return Side.SELL

    @property
    def opens(self) -> bool:
        """``True`` when the intent establishes or increases exposure."""
        return self in (PositionIntent.BUY_TO_OPEN, PositionIntent.SELL_TO_OPEN)


class OrderStatus(StrEnum):
    """Broker-reported lifecycle state of a submitted order."""

    PENDING_NEW = "pending_new"
    NEW = "new"
    ACCEPTED = "accepted"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELED = "canceled"
    EXPIRED = "expired"
    REJECTED = "rejected"

    @property
    def is_terminal(self) -> bool:
        """``True`` when no further state transitions are expected."""
        return self in (
            OrderStatus.FILLED,
            OrderStatus.CANCELED,
            OrderStatus.EXPIRED,
            OrderStatus.REJECTED,
        )


class OptionsTradingLevel(IntEnum):
    """Broker-granted options approval level, ordered by permissiveness."""

    DISABLED = 0
    COVERED = 1
    LONG = 2
    SPREADS = 3


# --------------------------------------------------------------------------- #
# Base model                                                                   #
# --------------------------------------------------------------------------- #
class DomainModel(BaseModel):
    """Shared configuration for every domain type: frozen, strict about extras."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        validate_default=True,
        str_strip_whitespace=True,
    )


# --------------------------------------------------------------------------- #
# Instruments                                                                  #
# --------------------------------------------------------------------------- #
class OptionContract(DomainModel):
    """A single listed option contract.

    ``occ_symbol`` is *derived*, never supplied: it is a pure function of the
    other fields, so the two can never disagree. Parse an existing symbol with
    :meth:`from_occ_symbol`.
    """

    underlying: str = Field(description="OCC root symbol, 1-6 uppercase alphanumerics")
    expiry: date
    strike: PositiveMoney
    right: OptionRight
    multiplier: int = Field(default=DEFAULT_OPTION_MULTIPLIER, gt=0)

    @field_validator("underlying")
    @classmethod
    def _validate_underlying(cls, value: str) -> str:
        root = value.strip().upper()
        if not _UNDERLYING_PATTERN.match(root):
            raise ValueError(
                f"invalid underlying root {value!r}: expected 1-6 uppercase "
                f"alphanumerics starting with a letter"
            )
        return root

    @field_validator("strike")
    @classmethod
    def _validate_strike(cls, value: Decimal) -> Decimal:
        if value > _MAX_OCC_STRIKE:
            raise ValueError(f"strike {value} exceeds the OCC maximum of {_MAX_OCC_STRIKE}")
        scaled = value.scaleb(_OCC_STRIKE_SCALE)
        if scaled != scaled.to_integral_value():
            raise ValueError(
                f"strike {value} has sub-tenth-of-a-cent precision and cannot be "
                f"represented in an OCC symbol"
            )
        return value

    @computed_field  # type: ignore[prop-decorator]
    @property
    def occ_symbol(self) -> str:
        """The 21-character OCC option symbol for this contract.

        Layout: 6-char root (space padded) + ``YYMMDD`` + ``C``/``P`` +
        8-digit strike scaled by 1000. e.g. ``AAPL  240119C00150000``.
        """
        scaled = int(self.strike.scaleb(_OCC_STRIKE_SCALE).to_integral_value())
        return (
            f"{self.underlying:<{_OCC_ROOT_WIDTH}}"
            f"{self.expiry:%y%m%d}"
            f"{self.right.occ_code}"
            f"{scaled:08d}"
        )

    @classmethod
    def from_occ_symbol(cls, symbol: str, *, multiplier: int = DEFAULT_OPTION_MULTIPLIER) -> Self:
        """Parse a 21-character OCC symbol back into a contract.

        The multiplier is not encoded in the OCC symbol, so it must be supplied
        for non-standard (e.g. post-split adjusted) contracts.
        """
        if len(symbol) != OCC_SYMBOL_LENGTH:
            raise ValueError(
                f"OCC symbol must be exactly {OCC_SYMBOL_LENGTH} characters, "
                f"got {len(symbol)}: {symbol!r}"
            )
        match = _OCC_PATTERN.match(symbol)
        if match is None:
            raise ValueError(f"malformed OCC symbol: {symbol!r}")
        return cls(
            underlying=match["root"].strip(),
            expiry=date(
                2000 + int(match["yy"]),
                int(match["mm"]),
                int(match["dd"]),
            ),
            strike=Decimal(int(match["strike"])).scaleb(-_OCC_STRIKE_SCALE),
            right=OptionRight.from_occ_code(match["right"]),
            multiplier=multiplier,
        )


class _InstrumentRef(DomainModel):
    """Mixin for models that reference either an equity symbol or an option contract."""

    symbol: str | None = Field(default=None, min_length=1)
    contract: OptionContract | None = None

    @model_validator(mode="after")
    def _exactly_one_instrument(self) -> Self:
        if (self.symbol is None) == (self.contract is None):
            raise ValueError(
                "set exactly one of `symbol` (for equities) or `contract` (for options)"
            )
        return self

    @property
    def instrument_symbol(self) -> str:
        """The tradable symbol: the equity ticker or the contract's OCC symbol."""
        if self.contract is not None:
            return self.contract.occ_symbol
        if self.symbol is not None:
            return self.symbol
        raise AssertionError("unreachable: guarded by _exactly_one_instrument")


# --------------------------------------------------------------------------- #
# Market data                                                                  #
# --------------------------------------------------------------------------- #
class Quote(DomainModel):
    """A top-of-book bid/ask snapshot for one instrument."""

    symbol: str = Field(min_length=1)
    bid: NonNegativeMoney
    ask: PositiveMoney
    bid_size: int = Field(gt=0)
    ask_size: int = Field(gt=0)
    timestamp: UtcTimestamp

    @model_validator(mode="after")
    def _reject_crossed_market(self) -> Self:
        if self.bid > self.ask:
            raise ValueError(f"crossed quote for {self.symbol}: bid {self.bid} > ask {self.ask}")
        return self

    @property
    def mid(self) -> Decimal:
        """Arithmetic midpoint of the inside market."""
        return (self.bid + self.ask) / 2

    @property
    def spread(self) -> Decimal:
        """Absolute bid/ask spread."""
        return self.ask - self.bid

    @property
    def spread_pct(self) -> Decimal:
        """Spread as a fraction of the mid. Always defined, since ``ask > 0``."""
        return self.spread / self.mid


class Greeks(DomainModel):
    """First- and second-order option sensitivities plus the implied vol.

    These are model *estimates*, not ledger amounts, so they are floats rather
    than Decimals -- see the README for the rationale.
    """

    delta: float = Field(ge=-1.0, le=1.0)
    gamma: float = Field(ge=0.0)
    theta: float
    vega: float = Field(ge=0.0)
    rho: float
    implied_vol: float = Field(gt=0.0)


class Bar(DomainModel):
    """An OHLCV bar, tagged with the feed it came from.

    ``feed_provenance`` is mandatory: when two vendors disagree about a print,
    the only way to adjudicate is to know which one produced the row.
    """

    symbol: str = Field(min_length=1)
    open: NonNegativeMoney
    high: NonNegativeMoney
    low: NonNegativeMoney
    close: NonNegativeMoney
    volume: int = Field(ge=0)
    timestamp: UtcTimestamp
    feed_provenance: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_ohlc_ordering(self) -> Self:
        if self.low > self.high:
            raise ValueError(f"{self.symbol}: low {self.low} exceeds high {self.high}")
        for name, value in (("open", self.open), ("close", self.close)):
            if not (self.low <= value <= self.high):
                raise ValueError(
                    f"{self.symbol}: {name} {value} outside [low {self.low}, high {self.high}]"
                )
        return self


# --------------------------------------------------------------------------- #
# Orders, positions, account                                                   #
# --------------------------------------------------------------------------- #
class OrderIntent(_InstrumentRef):
    """What the strategy *wants* to do, before any broker has seen it.

    Deliberately separate from :class:`OrderResult`: intent is reproducible from
    a signal and is what gets logged, replayed, and unit-tested. The result is
    whatever the venue actually did.
    """

    asset_class: AssetClass
    side: Side
    position_intent: PositionIntent
    quantity: int = Field(gt=0)
    order_type: OrderType = OrderType.LIMIT
    limit_price: PositiveMoney | None = None
    stop_price: PositiveMoney | None = None
    tif: TimeInForce = TimeInForce.DAY
    correlation_id: str = Field(default_factory=lambda: uuid4().hex, min_length=1)

    @model_validator(mode="after")
    def _validate_intent(self) -> Self:
        if self.asset_class is AssetClass.OPTION and self.contract is None:
            raise ValueError("asset_class=option requires `contract` to be set")
        if self.asset_class is AssetClass.EQUITY and self.symbol is None:
            raise ValueError("asset_class=equity requires `symbol` to be set")
        if self.position_intent.side is not self.side:
            raise ValueError(
                f"side {self.side} contradicts position_intent "
                f"{self.position_intent} (implies {self.position_intent.side})"
            )

        needs_limit = self.order_type in (OrderType.LIMIT, OrderType.STOP_LIMIT)
        if needs_limit and self.limit_price is None:
            raise ValueError(f"order_type={self.order_type} requires a limit_price")
        if not needs_limit and self.limit_price is not None:
            raise ValueError(f"order_type={self.order_type} must not carry a limit_price")

        needs_stop = self.order_type in (OrderType.STOP, OrderType.STOP_LIMIT)
        if needs_stop and self.stop_price is None:
            raise ValueError(f"order_type={self.order_type} requires a stop_price")
        if not needs_stop and self.stop_price is not None:
            raise ValueError(f"order_type={self.order_type} must not carry a stop_price")
        return self


class OrderResult(DomainModel):
    """What the broker actually did with a submitted :class:`OrderIntent`.

    ``raw_response`` retains the untouched venue payload so that a field we did
    not think to model is still recoverable from the audit trail.
    """

    broker_order_id: str = Field(min_length=1)
    status: OrderStatus
    filled_qty: int = Field(default=0, ge=0)
    filled_avg_price: PositiveMoney | None = None
    submitted_at: UtcTimestamp
    filled_at: UtcTimestamp | None = None
    raw_response: dict[str, Any] = Field(default_factory=dict)
    correlation_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _validate_fill_consistency(self) -> Self:
        if self.filled_qty > 0 and self.filled_avg_price is None:
            raise ValueError("filled_qty > 0 requires filled_avg_price")
        if self.filled_qty == 0 and self.filled_avg_price is not None:
            raise ValueError("filled_avg_price set but filled_qty is 0")
        if self.status is OrderStatus.FILLED:
            if self.filled_qty == 0:
                raise ValueError("status=filled requires filled_qty > 0")
            if self.filled_at is None:
                raise ValueError("status=filled requires filled_at")
        if self.filled_at is not None and self.filled_at < self.submitted_at:
            raise ValueError(
                f"filled_at {self.filled_at.isoformat()} precedes "
                f"submitted_at {self.submitted_at.isoformat()}"
            )
        return self


class Position(_InstrumentRef):
    """An open position snapshot as reported by the broker."""

    quantity: int = Field(description="Signed: negative for short positions")
    avg_entry_price: PositiveMoney
    current_price: NonNegativeMoney
    unrealized_pnl: Money
    opened_at: UtcTimestamp

    @field_validator("quantity")
    @classmethod
    def _reject_flat(cls, value: int) -> int:
        if value == 0:
            raise ValueError("a Position with quantity 0 is not a position")
        return value

    @property
    def asset_class(self) -> AssetClass:
        """Derived from which instrument reference is populated."""
        return AssetClass.OPTION if self.contract is not None else AssetClass.EQUITY

    @property
    def is_long(self) -> bool:
        """``True`` when the position is net long."""
        return self.quantity > 0


class Account(DomainModel):
    """Broker account state relevant to sizing and risk checks."""

    equity: Money
    cash: Money
    buying_power: Money
    options_buying_power: Money
    options_trading_level: OptionsTradingLevel


# --------------------------------------------------------------------------- #
# Broker protocol                                                              #
# --------------------------------------------------------------------------- #
@runtime_checkable
class BrokerAdapter(Protocol):
    """The complete surface the engine may use to reach a venue.

    A :class:`~typing.Protocol` rather than an ABC so that adapters -- including
    the backtest simulator and any test double -- satisfy it structurally,
    without inheriting from engine code or importing it at all.
    """

    def get_account(self) -> Account:
        """Return current account equity, cash, and buying power."""
        ...

    def get_positions(self) -> list[Position]:
        """Return all currently open positions."""
        ...

    def submit_order(self, intent: OrderIntent) -> OrderResult:
        """Submit an order and return the venue's acknowledgement."""
        ...

    def cancel_order(self, broker_order_id: str) -> None:
        """Cancel a working order by its broker-assigned id."""
        ...

    def get_quote(self, symbol: str) -> Quote:
        """Return the current top of book for an equity ticker or OCC symbol."""
        ...

    def get_option_chain(self, underlying: str, **filters: Any) -> list[OptionContract]:
        """Return listed contracts for an underlying, narrowed by venue filters."""
        ...

    def is_market_open(self) -> bool:
        """Return whether the regular session is currently open."""
        ...
