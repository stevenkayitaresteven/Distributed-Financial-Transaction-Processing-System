"""Currency rules shared across services.

Money is never a float in this system. Amounts are stored and sent as integers
in the currency's *minor unit*: KRW has none, so ₩1,000,000 is the integer
1000000; USD has cents, so $12.34 is 1234. ``MINOR_UNIT_EXPONENTS`` is the
single source of truth for that scale.

Payments move only the ISO 4217 currencies below. The ledger also mirrors
assets held at an exchange (BTC, USDT, ...): those are *units*, written in
the same integer form with ``CRYPTO_EXPONENT`` decimal places, the precision
Binance reports amounts in. ``unit_exponent`` gives the scale of either kind.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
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

# -- units: currencies and exchange assets ------------------------------------------

# Decimal places of every non-ISO asset (BTC, USDT, BNB...): 1 BTC = 10**8 units.
# Binance reports balances, trades, deposits and withdrawals to 8 decimals.
CRYPTO_EXPONENT = 8

# A unit code as the ledger stores it: ISO currencies and exchange asset names
# such as BTC, USDT or 1000SATS.
UNIT_CODE_PATTERN = r"^[A-Z0-9]{2,16}$"
_UNIT_CODE = re.compile(UNIT_CODE_PATTERN)


class UnrepresentableAmountError(ValueError):
    """A decimal amount has more decimal places than its unit, or is too large."""


def unit_exponent(code: str) -> int:
    """Decimal places of ``code``: the ISO exponent for currencies, 8 for other assets."""
    return MINOR_UNIT_EXPONENTS.get(code, CRYPTO_EXPONENT)


def _validate_unit(code: str) -> str:
    normalized = code.strip().upper()
    if not _UNIT_CODE.match(normalized):
        raise ValueError(f"invalid unit code '{code}': expected 2-16 letters or digits")
    return normalized


UnitCode = Annotated[str, AfterValidator(_validate_unit)]


def decimal_to_minor(value: Decimal | str, code: str) -> int:
    """Exact conversion to integer minor units: ``decimal_to_minor("0.5", "BTC") == 50000000``.

    Never rounds. An amount that does not fit the unit's precision, or exceeds
    ``MAX_MINOR_AMOUNT``, raises ``UnrepresentableAmountError``: silently
    rounding money is how books stop balancing.
    """
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise UnrepresentableAmountError(f"not a decimal amount: {value!r}") from exc
    if not amount.is_finite():
        raise UnrepresentableAmountError(f"not a finite amount: {value!r}")
    scaled = amount.scaleb(unit_exponent(code))
    if scaled != scaled.to_integral_value():
        raise UnrepresentableAmountError(
            f"{value} {code} has more than {unit_exponent(code)} decimal places"
        )
    minor = int(scaled)
    if abs(minor) > MAX_MINOR_AMOUNT:
        raise UnrepresentableAmountError(f"{value} {code} is larger than the ledger accepts")
    return minor


def minor_to_decimal(minor: int, code: str) -> Decimal:
    """Inverse of ``decimal_to_minor``: ``minor_to_decimal(50000000, "BTC") == Decimal("0.5")``."""
    return Decimal(minor).scaleb(-unit_exponent(code))


def format_amount(minor: int, currency: str) -> str:
    """Human-readable amount: ``format_amount(100000, "KRW") == "₩100,000"``.

    Assets without a symbol are written with their code after the number:
    ``format_amount(50000000, "BTC") == "0.50000000 BTC"``.
    For display only (notifications, demo output); never parse it back.
    """
    exponent = unit_exponent(currency)
    sign = "-" if minor < 0 else ""
    major, fraction = divmod(abs(minor), 10**exponent)
    number = f"{major:,}.{fraction:0{exponent}d}" if exponent else f"{major:,}"
    symbol = CURRENCY_SYMBOLS.get(currency)
    if symbol is None:
        return f"{sign}{number} {currency}"
    return f"{sign}{symbol}{number}"
