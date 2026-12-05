import pytest
from pydantic import ValidationError

from services.account_service.app.schemas import AccountCreate
from shared.schemas.money import MINOR_UNIT_EXPONENTS


def test_currency_defaults_to_krw():
    assert AccountCreate(owner_name="Account A").currency == "KRW"


def test_currency_is_normalised_to_upper_case():
    assert AccountCreate(owner_name="Account B", currency=" usd ").currency == "USD"


def test_unsupported_currency_is_rejected():
    with pytest.raises(ValidationError, match="unsupported currency"):
        AccountCreate(owner_name="A", currency="XYZ")


@pytest.mark.parametrize("name", ["", "   "])
def test_blank_owner_name_is_rejected(name):
    with pytest.raises(ValidationError):
        AccountCreate(owner_name=name)


def test_owner_name_is_trimmed_and_unknown_fields_rejected():
    assert AccountCreate(owner_name="  Account A  ").owner_name == "Account A"
    with pytest.raises(ValidationError):
        AccountCreate(owner_name="A", balance=1_000_000)  # balances never come from clients


def test_krw_has_no_minor_unit():
    # ₩1,000,000 is stored as the integer 1000000; $12.34 as 1234.
    assert MINOR_UNIT_EXPONENTS["KRW"] == 0
    assert MINOR_UNIT_EXPONENTS["USD"] == 2
