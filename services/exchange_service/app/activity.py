"""Turning Binance records into ledger activity: pure functions, no I/O.

Each record becomes an ``ExchangeActivity``: a list of signed movements, one
per asset and reason, in the asset's minor units (8 decimals for crypto)::

    BUY 0.01 BTC for 650 USDT, commission 0.00001 BTC
      +1_000_000      BTC   TRADE
      -65_000_000_000 USDT  TRADE
      -1_000          BTC   FEE

An amount that does not convert exactly (more decimals than the unit has, or
too large) raises ``UnrepresentableAmountError``: such a record is flagged,
never rounded into the books.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from shared.events.contracts import (
    EXCHANGE_DEPOSIT_CREDITED,
    EXCHANGE_OPENING_BALANCE_RECORDED,
    EXCHANGE_TRADE_EXECUTED,
    EXCHANGE_WITHDRAWAL_COMPLETED,
    BalanceMovement,
    ExchangeActivity,
    ExchangeActivityKind,
)
from shared.schemas.ledger_accounts import MovementRole
from shared.schemas.money import UnrepresentableAmountError, decimal_to_minor

VENUE = "binance"

EVENT_TYPES = {
    ExchangeActivityKind.OPENING_BALANCE: EXCHANGE_OPENING_BALANCE_RECORDED,
    ExchangeActivityKind.DEPOSIT: EXCHANGE_DEPOSIT_CREDITED,
    ExchangeActivityKind.WITHDRAWAL: EXCHANGE_WITHDRAWAL_COMPLETED,
    ExchangeActivityKind.TRADE: EXCHANGE_TRADE_EXECUTED,
}


@dataclass(frozen=True)
class ConnectionContext:
    connection_id: UUID
    environment: str  # testnet or live
    account_label: str  # "Binance testnet"


# -- references: unique across every connection, stable across re-syncs ---------------------


def _prefix(connection_id: UUID) -> str:
    return f"{VENUE}:{connection_id.hex}"


def opening_reference(connection_id: UUID) -> str:
    return f"{_prefix(connection_id)}:opening"


def trade_reference(connection_id: UUID, symbol: str, trade_id: int, side: str) -> str:
    return f"{_prefix(connection_id)}:trade:{symbol}:{trade_id}:{side[0]}"


def deposit_reference(connection_id: UUID, external_id: str) -> str:
    return f"{_prefix(connection_id)}:deposit:{external_id}"


def withdrawal_reference(connection_id: UUID, external_id: str) -> str:
    return f"{_prefix(connection_id)}:withdrawal:{external_id}"


def withdrawal_return_reference(connection_id: UUID, external_id: str) -> str:
    return f"{_prefix(connection_id)}:withdrawal-returned:{external_id}"


# -- movements --------------------------------------------------------------------------------


def _fmt(amount: Decimal) -> str:
    return f"{amount.normalize():f}"


def movement(asset: str, amount: Decimal, role: MovementRole) -> BalanceMovement:
    """A signed movement; raises UnrepresentableAmountError (or ValueError for a bad asset)."""
    return BalanceMovement(asset=asset, amount=decimal_to_minor(amount, asset), role=role)


def trade_movements(
    *,
    side: str,
    base_asset: str,
    quote_asset: str,
    qty: Decimal,
    quote_qty: Decimal,
    commission: Decimal,
    commission_asset: str,
) -> list[BalanceMovement]:
    sign = 1 if side == "BUY" else -1
    legs = [
        (base_asset, sign * qty, MovementRole.TRADE),
        (quote_asset, -sign * quote_qty, MovementRole.TRADE),
        (commission_asset, -commission, MovementRole.FEE),
    ]
    return [movement(asset, amount, role) for asset, amount, role in legs if amount != 0]


def trade_activity(
    ctx: ConnectionContext,
    *,
    symbol: str,
    trade_id: int,
    side: str,
    base_asset: str,
    quote_asset: str,
    qty: Decimal,
    quote_qty: Decimal,
    commission: Decimal,
    commission_asset: str,
    executed_at: datetime,
) -> ExchangeActivity:
    verb = "Bought" if side == "BUY" else "Sold"
    description = f"{verb} {_fmt(qty)} {base_asset} for {_fmt(quote_qty)} {quote_asset} on {symbol}"
    if commission > 0:
        description += f" (fee {_fmt(commission)} {commission_asset})"
    return ExchangeActivity(
        connection_id=ctx.connection_id,
        venue=VENUE,
        environment=ctx.environment,
        account_label=ctx.account_label,
        kind=ExchangeActivityKind.TRADE,
        reference=trade_reference(ctx.connection_id, symbol, trade_id, side),
        occurred_at=executed_at,
        description=description,
        movements=trade_movements(
            side=side,
            base_asset=base_asset,
            quote_asset=quote_asset,
            qty=qty,
            quote_qty=quote_qty,
            commission=commission,
            commission_asset=commission_asset,
        ),
    )


def deposit_activity(
    ctx: ConnectionContext,
    *,
    external_id: str,
    coin: str,
    network: str,
    amount: Decimal,
    credited_at: datetime,
) -> ExchangeActivity:
    return ExchangeActivity(
        connection_id=ctx.connection_id,
        venue=VENUE,
        environment=ctx.environment,
        account_label=ctx.account_label,
        kind=ExchangeActivityKind.DEPOSIT,
        reference=deposit_reference(ctx.connection_id, external_id),
        occurred_at=credited_at,
        description=f"Deposit of {_fmt(amount)} {coin}" + (f" via {network}" if network else ""),
        movements=[movement(coin, amount, MovementRole.TRANSFER)],
    )


def withdrawal_activity(
    ctx: ConnectionContext,
    *,
    external_id: str,
    coin: str,
    network: str,
    amount: Decimal,
    fee: Decimal,
    completed_at: datetime,
) -> ExchangeActivity:
    """A completed withdrawal: the balance went down by amount + fee."""
    movements = [movement(coin, -amount, MovementRole.TRANSFER)]
    if fee > 0:
        movements.append(movement(coin, -fee, MovementRole.FEE))
    return ExchangeActivity(
        connection_id=ctx.connection_id,
        venue=VENUE,
        environment=ctx.environment,
        account_label=ctx.account_label,
        kind=ExchangeActivityKind.WITHDRAWAL,
        reference=withdrawal_reference(ctx.connection_id, external_id),
        occurred_at=completed_at,
        description=(
            f"Withdrawal of {_fmt(amount)} {coin}"
            + (f" via {network}" if network else "")
            + (f" (fee {_fmt(fee)} {coin})" if fee > 0 else "")
        ),
        movements=movements,
    )


def withdrawal_return_activity(
    ctx: ConnectionContext,
    *,
    external_id: str,
    coin: str,
    amount: Decimal,
    fee: Decimal,
    status: str,
    returned_at: datetime,
) -> ExchangeActivity:
    """A withdrawal already deducted in the opening balance came back (it failed)."""
    movements = [movement(coin, amount, MovementRole.TRANSFER)]
    if fee > 0:
        movements.append(movement(coin, fee, MovementRole.FEE))
    return ExchangeActivity(
        connection_id=ctx.connection_id,
        venue=VENUE,
        environment=ctx.environment,
        account_label=ctx.account_label,
        kind=ExchangeActivityKind.WITHDRAWAL,
        reference=withdrawal_return_reference(ctx.connection_id, external_id),
        occurred_at=returned_at,
        description=f"Withdrawal of {_fmt(amount)} {coin} {status.lower()}: funds returned",
        movements=movements,
    )


@dataclass(frozen=True)
class Unmirrored:
    asset: str
    reason: str


def opening_activity(
    ctx: ConnectionContext, balances: dict[str, Decimal], taken_at: datetime
) -> tuple[ExchangeActivity | None, list[Unmirrored]]:
    """The wallet as found at the cutoff: one OPENING movement per asset held.

    Returns no activity when the wallet is empty. Assets whose balance cannot
    be represented are left out and listed, so the dashboard can say so.
    """
    movements: list[BalanceMovement] = []
    unmirrored: list[Unmirrored] = []
    for asset in sorted(balances):
        total = balances[asset]
        if total == 0:
            continue
        try:
            movements.append(movement(asset, total, MovementRole.OPENING))
        except UnrepresentableAmountError as exc:
            unmirrored.append(Unmirrored(asset, str(exc)))
        except ValueError as exc:  # an asset code outside the ledger's unit pattern
            unmirrored.append(Unmirrored(asset, f"asset code not supported: {exc}"[:200]))
    if not movements:
        return None, unmirrored
    return (
        ExchangeActivity(
            connection_id=ctx.connection_id,
            venue=VENUE,
            environment=ctx.environment,
            account_label=ctx.account_label,
            kind=ExchangeActivityKind.OPENING_BALANCE,
            reference=opening_reference(ctx.connection_id),
            occurred_at=taken_at,
            description=f"Opening balance of {ctx.account_label}: {len(movements)} asset(s)",
            movements=movements,
        ),
        unmirrored,
    )
