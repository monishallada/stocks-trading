"""OCC option symbol construction and parsing.

The OCC symbol is the only identifier every options venue agrees on, so a
one-character error here misroutes an order rather than failing loudly. These
tests pin the exact layout and prove the build/parse pair is a true bijection.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from src.execution.base import OCC_SYMBOL_LENGTH, OptionContract, OptionRight

# (underlying, expiry, strike, right, expected 21-character symbol)
KNOWN_SYMBOLS = [
    ("AAPL", date(2024, 1, 19), "150", OptionRight.CALL, "AAPL  240119C00150000"),
    ("SPXW", date(2025, 12, 31), "5432.5", OptionRight.PUT, "SPXW  251231P05432500"),
    ("F", date(2024, 6, 21), "12", OptionRight.CALL, "F     240621C00012000"),
    ("GOOGL", date(2026, 1, 16), "7.5", OptionRight.PUT, "GOOGL 260116P00007500"),
    ("BRKB", date(2024, 9, 20), "99999.999", OptionRight.CALL, "BRKB  240920C99999999"),
    ("XYZABC", date(2030, 2, 15), "0.001", OptionRight.PUT, "XYZABC300215P00000001"),
]


@pytest.mark.parametrize(("underlying", "expiry", "strike", "right", "expected"), KNOWN_SYMBOLS)
def test_builds_known_occ_symbols(underlying, expiry, strike, right, expected):
    contract = OptionContract(
        underlying=underlying, expiry=expiry, strike=Decimal(strike), right=right
    )
    assert contract.occ_symbol == expected
    assert len(contract.occ_symbol) == OCC_SYMBOL_LENGTH


@pytest.mark.parametrize(("underlying", "expiry", "strike", "right", "symbol"), KNOWN_SYMBOLS)
def test_parses_known_occ_symbols(underlying, expiry, strike, right, symbol):
    contract = OptionContract.from_occ_symbol(symbol)
    assert contract.underlying == underlying
    assert contract.expiry == expiry
    assert contract.strike == Decimal(strike)
    assert contract.right is right


@pytest.mark.parametrize(("underlying", "expiry", "strike", "right", "symbol"), KNOWN_SYMBOLS)
def test_round_trip_through_symbol(underlying, expiry, strike, right, symbol):
    original = OptionContract(
        underlying=underlying, expiry=expiry, strike=Decimal(strike), right=right
    )
    assert OptionContract.from_occ_symbol(original.occ_symbol) == original


def test_root_is_space_padded_to_six_characters():
    contract = OptionContract(
        underlying="F", expiry=date(2024, 6, 21), strike=Decimal("12"), right=OptionRight.CALL
    )
    assert contract.occ_symbol[:6] == "F     "


def test_strike_is_scaled_by_one_thousand():
    contract = OptionContract(
        underlying="AAPL", expiry=date(2024, 1, 19), strike=Decimal("150"), right=OptionRight.CALL
    )
    assert contract.occ_symbol[13:] == "00150000"


def test_multiplier_is_not_encoded_and_must_be_supplied_when_parsing():
    """Post-split contracts keep a standard symbol but a non-standard multiplier."""
    adjusted = OptionContract.from_occ_symbol("AAPL  240119C00150000", multiplier=137)
    assert adjusted.multiplier == 137
    assert adjusted.occ_symbol == "AAPL  240119C00150000"


@pytest.mark.parametrize(
    ("symbol", "reason"),
    [
        ("AAPL 240119C00150000", "20 characters"),
        ("AAPL   240119C00150000", "22 characters"),
        ("AAPL  240119X00150000", "right is neither C nor P"),
        ("AAPL  241319C00150000", "month 13"),
        ("aapl  240119C00150000", "lowercase root"),
        ("AAPL  2401A9C00150000", "non-digit in the date"),
        ("AAPL  240119C0015000A", "non-digit in the strike"),
        ("", "empty"),
    ],
)
def test_rejects_malformed_symbols(symbol, reason):
    with pytest.raises(ValueError, match=r"OCC symbol|malformed|month"):
        OptionContract.from_occ_symbol(symbol)


def test_rejects_strike_finer_than_a_tenth_of_a_cent():
    """A strike that cannot survive the 1000x encoding must not be constructible."""
    with pytest.raises(ValidationError, match="sub-tenth-of-a-cent"):
        OptionContract(
            underlying="AAPL",
            expiry=date(2024, 1, 19),
            strike=Decimal("150.00005"),
            right=OptionRight.CALL,
        )


def test_rejects_strike_above_occ_maximum():
    with pytest.raises(ValidationError, match="exceeds the OCC maximum"):
        OptionContract(
            underlying="AAPL",
            expiry=date(2024, 1, 19),
            strike=Decimal("100000"),
            right=OptionRight.CALL,
        )


@pytest.mark.parametrize("underlying", ["", "TOOLONGX", "1ABC", "AA-PL", "AA PL"])
def test_rejects_invalid_underlying_roots(underlying):
    with pytest.raises(ValidationError, match="invalid underlying root"):
        OptionContract(
            underlying=underlying,
            expiry=date(2024, 1, 19),
            strike=Decimal("150"),
            right=OptionRight.CALL,
        )


def test_underlying_is_normalised_to_uppercase():
    contract = OptionContract(
        underlying=" msft ", expiry=date(2024, 1, 19), strike=Decimal("400"), right=OptionRight.PUT
    )
    assert contract.underlying == "MSFT"


@given(
    underlying=st.from_regex(r"\A[A-Z][A-Z0-9]{0,5}\Z"),
    expiry=st.dates(min_value=date(2000, 1, 1), max_value=date(2099, 12, 31)),
    strike_thousandths=st.integers(min_value=1, max_value=99_999_999),
    right=st.sampled_from(OptionRight),
)
@settings(deadline=None, max_examples=200)
def test_round_trip_is_a_bijection(underlying, expiry, strike_thousandths, right):
    """Every constructible contract survives a symbol round trip unchanged."""
    original = OptionContract(
        underlying=underlying,
        expiry=expiry,
        strike=Decimal(strike_thousandths).scaleb(-3),
        right=right,
    )
    symbol = original.occ_symbol
    assert len(symbol) == OCC_SYMBOL_LENGTH
    assert OptionContract.from_occ_symbol(symbol) == original


def test_occ_symbol_is_derived_not_assignable():
    """The symbol is a pure function of the fields, so it cannot desync from them."""
    with pytest.raises(ValidationError):
        OptionContract(
            underlying="AAPL",
            expiry=date(2024, 1, 19),
            strike=Decimal("150"),
            right=OptionRight.CALL,
            occ_symbol="WRONG 240119C00150000",
        )


def test_occ_symbol_appears_in_serialised_output(sample_contract):
    assert sample_contract.model_dump()["occ_symbol"] == "AAPL  240119C00150000"
