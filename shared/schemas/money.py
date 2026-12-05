"""Currency rules shared across services.

Money is never a float in this system. Amounts are stored and sent as integers
in the currency's *minor unit*: KRW has none, so ₩1,000,000 is the integer
1000000; USD has cents, so $12.34 is 1234. ``MINOR_UNIT_EXPONENTS`` is the
single source of truth for that scale.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, Field

# ISO 4217 code -> number of decimal places of the minor unit.
MINOR_UNIT_EXPONENTS: dict[str, int] = {
    "KRW": 0,
    "JPY": 0,
    "USD": 2,
    "EUR": 2,
}

SUPPORTED_CURRENCIES = frozenset(MINOR_UNIT_EXPONENTS)


def _validate_currency(code: str) -> str:
    normalized = code.strip().upper()
    if normalized not in SUPPORTED_CURRENCIES:
        supported = ", ".join(sorted(SUPPORTED_CURRENCIES))
        raise ValueError(f"unsupported currency '{code}'; supported: {supported}")
    return normalized


CurrencyCode = Annotated[str, AfterValidator(_validate_currency)]


# The largest amount accepted anywhere. It stays below 2**53, so JavaScript
# clients read it exactly, and far below PostgreSQL BIGINT's limit, so sums of
# many amounts cannot overflow.
MAX_MINOR_AMOUNT = 10**15

# A positive amount in minor units. strict=True rejects 100.0 and "100": a float
# or a string in a money field is a client bug that must not be silently coerced.
Amount = Annotated[
    int,
    Field(
        strict=True,
        gt=0,
        le=MAX_MINOR_AMOUNT,
        description="Integer amount in the currency's minor unit (KRW: won; USD: cents)",
        examples=[100_000],
    ),
]

CURRENCY_SYMBOLS: dict[str, str] = {"KRW": "₩", "JPY": "¥", "USD": "$", "EUR": "€"}


def format_amount(minor: int, currency: str) -> str:
    """Human-readable amount: ``format_amount(100000, "KRW") == "₩100,000"``.

    For display only (notifications, demo output); never parse it back.
    """
    exponent = MINOR_UNIT_EXPONENTS[currency]
    symbol = CURRENCY_SYMBOLS.get(currency, f"{currency} ")
    sign = "-" if minor < 0 else ""
    if exponent == 0:
        return f"{sign}{symbol}{abs(minor):,}"
    major, fraction = divmod(abs(minor), 10**exponent)
    return f"{sign}{symbol}{major:,}.{fraction:0{exponent}d}"
