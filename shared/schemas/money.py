"""Currency rules shared across services.

Money is never a float in this system. Amounts are stored and sent as integers
in the currency's *minor unit*: KRW has none, so ₩1,000,000 is the integer
1000000; USD has cents, so $12.34 is 1234. ``MINOR_UNIT_EXPONENTS`` is the
single source of truth for that scale.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator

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
