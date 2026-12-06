"""Mirroring an exchange account into the ledger: activity, postings, reconciliation.

All pure functions: no database, no network.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from services.exchange_service.app import activity as act
from services.exchange_service.app.config import BinanceEnvironment, ExchangeSettings
from services.exchange_service.app.models import ReconciliationStatus
from services.exchange_service.app.reconciliation import compare, evidence_time, next_status
from services.ledger_service.app.models import LedgerAccountKind, TransactionKind
from services.ledger_service.app.posting import (
    AccountState,
    external_leg_reference,
    external_transaction_kind,
    plan_external_leg,
)
from shared.events.contracts import Direction, ExchangeActivityKind
from shared.schemas.ledger_accounts import (
    MovementRole,
    exchange_contra_account_id,
    exchange_wallet_account_id,
)
from shared.schemas.money import (
    UnrepresentableAmountError,
    decimal_to_minor,
    format_amount,
    minor_to_decimal,
)

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
CTX = act.ConnectionContext(uuid.UUID(int=7), "testnet", "Binance testnet")


# -- units -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "unit", "minor"),
    [("0.01", "BTC", 1_000_000), ("0.00000001", "BTC", 1), ("650.123", "USDT", 65_012_300_000),
     ("-0.5", "ETH", -50_000_000), ("1000", "KRW", 1000), ("12.34", "USD", 1234)],
)  # fmt: skip
def test_decimal_amounts_convert_exactly_to_minor_units(amount, unit, minor):
    assert decimal_to_minor(Decimal(amount), unit) == minor
    assert minor_to_decimal(minor, unit) == Decimal(amount)


@pytest.mark.parametrize(
    ("amount", "unit"), [("0.000000001", "BTC"), ("0.5", "KRW"), ("123456789012.1", "SHIB")]
)
def test_amounts_that_do_not_fit_are_refused_never_rounded(amount, unit):
    with pytest.raises(UnrepresentableAmountError):
        decimal_to_minor(Decimal(amount), unit)


def test_crypto_units_format_with_their_code():
    assert format_amount(1_000_000, "BTC") == "0.01000000 BTC"
    assert format_amount(-65_012_300_000, "USDT") == "-650.12300000 USDT"


# -- activity --------------------------------------------------------------------------------------


def test_a_buy_moves_both_assets_and_the_fee():
    activity = act.trade_activity(
        CTX,
        symbol="BTCUSDT",
        trade_id=42,
        side="BUY",
        base_asset="BTC",
        quote_asset="USDT",
        qty=Decimal("0.01"),
        quote_qty=Decimal("650"),
        commission=Decimal("0.00001"),
        commission_asset="BTC",
        executed_at=NOW,
    )
    assert activity.kind is ExchangeActivityKind.TRADE
    assert [(m.asset, m.amount, m.role) for m in activity.movements] == [
        ("BTC", 1_000_000, MovementRole.TRADE),
        ("USDT", -65_000_000_000, MovementRole.TRADE),
        ("BTC", -1_000, MovementRole.FEE),
    ]
    assert activity.reference == f"binance:{CTX.connection_id.hex}:trade:BTCUSDT:42:B"


def test_a_sell_is_the_mirror_image_and_a_zero_fee_is_no_movement():
    activity = act.trade_activity(
        CTX,
        symbol="BTCUSDT",
        trade_id=43,
        side="SELL",
        base_asset="BTC",
        quote_asset="USDT",
        qty=Decimal("0.01"),
        quote_qty=Decimal("660"),
        commission=Decimal("0"),
        commission_asset="USDT",
        executed_at=NOW,
    )
    assert [(m.asset, m.amount) for m in activity.movements] == [
        ("BTC", -1_000_000),
        ("USDT", 66_000_000_000),
    ]
    assert activity.reference.endswith(":43:S")  # each side of a self-trade is its own record


def test_a_completed_withdrawal_takes_amount_and_fee():
    activity = act.withdrawal_activity(
        CTX,
        external_id="wd1",
        coin="USDT",
        network="TRX",
        amount=Decimal("50"),
        fee=Decimal("1"),
        completed_at=NOW,
    )
    assert [(m.amount, m.role) for m in activity.movements] == [
        (-5_000_000_000, MovementRole.TRANSFER),
        (-100_000_000, MovementRole.FEE),
    ]


def test_a_returned_withdrawal_gives_both_back_under_its_own_reference():
    activity = act.withdrawal_return_activity(
        CTX,
        external_id="wd1",
        coin="USDT",
        amount=Decimal("50"),
        fee=Decimal("1"),
        status="FAILED",
        returned_at=NOW,
    )
    assert sum(m.amount for m in activity.movements) == 5_100_000_000
    assert activity.reference != act.withdrawal_reference(CTX.connection_id, "wd1")


def test_the_opening_lists_what_it_cannot_mirror_instead_of_rounding_it():
    activity, unmirrored = act.opening_activity(
        CTX,
        {"BTC": Decimal("1.5"), "USDT": Decimal("0"), "SHIB": Decimal("123456789012.5")},
        NOW,
    )
    assert activity is not None
    assert [(m.asset, m.amount) for m in activity.movements] == [("BTC", 150_000_000)]
    assert [u.asset for u in unmirrored] == ["SHIB"]


def test_an_empty_wallet_has_no_opening_activity():
    activity, unmirrored = act.opening_activity(CTX, {"BTC": Decimal("0")}, NOW)
    assert activity is None and unmirrored == []


# -- ledger legs -----------------------------------------------------------------------------------


def state(balance: int, kind=LedgerAccountKind.EXTERNAL, unit="BTC") -> AccountState:
    return AccountState(account_id=uuid.uuid4(), kind=kind, currency=unit, balance=balance)


def test_a_positive_movement_credits_the_wallet_and_debits_its_contra_account():
    wallet, contra = state(0), state(0, LedgerAccountKind.SYSTEM)
    debit, credit = plan_external_leg(wallet=wallet, contra=contra, amount=1_000_000)
    assert (debit.account_id, debit.direction, debit.balance_after) == (
        contra.account_id,
        Direction.DEBIT,
        -1_000_000,
    )
    assert (credit.account_id, credit.balance_after) == (wallet.account_id, 1_000_000)


def test_a_negative_movement_debits_the_wallet_even_below_zero():
    # The exchange already did it: the mirror records it, and reconciliation
    # (not a decline) is what flags books that are missing something.
    wallet, contra = state(500), state(0, LedgerAccountKind.SYSTEM)
    debit, credit = plan_external_leg(wallet=wallet, contra=contra, amount=-1_000)
    assert (debit.account_id, debit.balance_after) == (wallet.account_id, -500)
    assert (credit.account_id, credit.balance_after) == (contra.account_id, 1_000)
    assert debit.amount == credit.amount == 1_000


def test_legs_in_different_units_are_refused():
    with pytest.raises(ValueError, match="holds"):
        plan_external_leg(wallet=state(0), contra=state(0, unit="ETH"), amount=1)


def test_fees_have_their_own_transaction_kind():
    assert (
        external_transaction_kind(ExchangeActivityKind.TRADE, MovementRole.FEE)
        is TransactionKind.EXCHANGE_FEE
    )
    assert (
        external_transaction_kind(ExchangeActivityKind.OPENING_BALANCE, MovementRole.OPENING)
        is TransactionKind.EXCHANGE_OPENING
    )


def test_leg_references_fit_the_ledger_column():
    reference = act.withdrawal_return_reference(uuid.uuid4(), "b6ae22b3aa844210a7041aee7589627c")
    leg = external_leg_reference(reference.ljust(160, "x"), 99, MovementRole.TRANSFER, "A" * 16)
    assert len(leg) <= 200


def test_each_connection_and_asset_gets_its_own_accounts():
    a, b = uuid.uuid4(), uuid.uuid4()
    assert exchange_wallet_account_id(a, "BTC") == exchange_wallet_account_id(a, "BTC")
    assert exchange_wallet_account_id(a, "BTC") != exchange_wallet_account_id(b, "BTC")
    ids = {exchange_contra_account_id(a, "BTC", role) for role in MovementRole}
    assert len(ids | {exchange_wallet_account_id(a, "BTC")}) == len(MovementRole) + 1


# -- reconciliation --------------------------------------------------------------------------------


def test_queued_movements_and_withdrawals_in_flight_are_accounted_for():
    lines = compare(
        binance={"BTC": 1_000, "USDT": 900},
        ledger={"BTC": 400, "USDT": 1_000},
        queued={"BTC": 600},  # a trade on its way to the ledger
        in_flight={"USDT": 100},  # deducted at Binance, posted when it completes
    )
    assert [(line.asset, line.difference, line.status) for line in lines] == [
        ("BTC", 0, "MATCHED"),
        ("USDT", 0, "MATCHED"),
    ]
    assert (
        next_status(lines, previous_status=None, previous_binance_time=None, binance_time=NOW)
        is ReconciliationStatus.MATCHED
    )


def test_a_difference_is_checked_against_a_newer_snapshot_before_it_is_a_mismatch():
    lines = compare(binance={"BTC": 900}, ledger={"BTC": 1_000}, queued={}, in_flight={})
    assert lines[0].difference == -100
    first = next_status(lines, previous_status=None, previous_binance_time=None, binance_time=NOW)
    assert first is ReconciliationStatus.CHECKING
    same_snapshot = next_status(
        lines, previous_status=first, previous_binance_time=NOW, binance_time=NOW
    )
    assert same_snapshot is ReconciliationStatus.CHECKING  # a ledger reply, no new evidence
    newer = next_status(
        lines,
        previous_status=first,
        previous_binance_time=NOW,
        binance_time=NOW + timedelta(minutes=1),
    )
    assert newer is ReconciliationStatus.MISMATCH


def test_live_evidence_is_as_old_as_the_older_of_snapshot_and_wallet_history():
    # A deposit moves the balance at once but is seen only when history is read:
    # a snapshot newer than the history is not evidence of a mismatch yet.
    history = NOW
    later_snapshot = NOW + timedelta(seconds=30)
    assert evidence_time(later_snapshot, history) == history
    assert evidence_time(later_snapshot, None) == later_snapshot  # testnet: no history


def test_unmirrored_assets_are_reported_but_never_mismatch():
    lines = compare(binance={"SHIB": 5}, ledger={}, queued={}, in_flight={}, unmirrored={"SHIB"})
    assert lines[0].status == "NOT_MIRRORED"
    assert (
        next_status(lines, previous_status=None, previous_binance_time=None, binance_time=NOW)
        is ReconciliationStatus.MATCHED
    )


# -- settings --------------------------------------------------------------------------------------


def test_binance_is_off_unless_configured_and_secrets_stay_secret(monkeypatch):
    for name in ("BINANCE_ENVIRONMENT", "BINANCE_API_KEY", "BINANCE_API_SECRET"):
        monkeypatch.delenv(name, raising=False)
    assert ExchangeSettings().binance_environment is BinanceEnvironment.OFF
    monkeypatch.setenv("BINANCE_ENVIRONMENT", "TestNet")
    monkeypatch.setenv("BINANCE_API_KEY", "k")
    monkeypatch.setenv("BINANCE_API_SECRET", "super-secret")
    monkeypatch.setenv("BINANCE_SYMBOLS", "btcusdt, ETHUSDT,btcusdt,")
    settings = ExchangeSettings()
    assert settings.binance_environment is BinanceEnvironment.TESTNET
    assert settings.rest_url == "https://testnet.binance.vision"
    assert settings.symbols == ["BTCUSDT", "ETHUSDT"]
    assert "super-secret" not in repr(settings) and "super-secret" not in str(settings)
    assert settings.binance_config_error is None


@pytest.mark.parametrize(
    ("value", "says"),
    [
        # Key and secret pasted onto the environment's line, as one comma-separated value.
        ("testnet,KEYKEYKEY123,SECRETSECRET456", "several values on one line"),
        ("testnet KEYKEYKEY123", "several values on one line"),
        ("production", "it holds 10 other characters"),
        # A key that happens to contain an environment's name is still not shown.
        ("liveKEYKEYKEY123", "it holds 16 other characters"),
        ("testnet;KEYKEYKEY123", "it holds 20 other characters"),
        # Stray characters that cannot belong to a key are named, invisible ones too.
        ("testnet;", "holds testnet plus ';' (U+003B SEMICOLON)"),
        ("Testnet,", "holds testnet plus ',' (U+002C COMMA)"),
        ("testnet​", "holds testnet plus an invisible U+200B ZERO WIDTH SPACE"),
        ('"live', "holds live plus '\"' (U+0022 QUOTATION MARK)"),
        # Short misspellings get a suggestion, never an echo.
        ("tesnet", "did you mean testnet?"),
        ("test-net", "did you mean testnet?"),
        ("testnet1", "did you mean testnet?"),
    ],
)
def test_unreadable_binance_settings_switch_binance_off_without_echoing_them(
    monkeypatch, value, says
):
    monkeypatch.setenv("BINANCE_ENVIRONMENT", value)
    monkeypatch.setenv("BINANCE_API_KEY", "k")
    monkeypatch.setenv("BINANCE_API_SECRET", "s")
    settings = ExchangeSettings()  # no ValidationError: the service still starts
    assert settings.binance_environment is BinanceEnvironment.OFF
    assert not settings.enabled
    assert says in settings.binance_config_error
    for secret in ("KEYKEYKEY123", "SECRETSECRET456", "production", "tesnet", "test-net"):
        assert secret.lower() not in settings.binance_config_error.lower()
    assert value not in settings.binance_config_error


def test_the_config_error_cannot_be_set_from_outside(monkeypatch):
    monkeypatch.setenv("BINANCE_ENVIRONMENT", "testnet")
    monkeypatch.setenv("BINANCE_CONFIG_ERROR", "injected")
    assert ExchangeSettings().binance_config_error is None
