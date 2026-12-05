"""Stable IDs of the ledger accounts that mirror an external exchange account.

Both exchange-service (which reads their balances to reconcile) and
ledger-service (which posts to them) derive the IDs from the same inputs, so
neither has to ask the other. Every connection (one API key, one Binance
account) gets its own set: two keys never share a balance.

Per asset, one connection has:

* a **wallet** account (kind EXTERNAL): the mirror of what the exchange holds
  for us. Its balance must equal what the exchange reports, and
  reconciliation checks exactly that.
* one **contra** account per kind of movement (kind SYSTEM), where the other
  side of each double entry goes: the opening balance, transfers in and out of
  the exchange, trading, and fees. Their balances answer "how much BTC came
  from deposits?" or "how much was paid in fees?".
"""

from __future__ import annotations

import uuid
from enum import StrEnum


class MovementRole(StrEnum):
    """Why an exchange balance changed. Each role has its own contra account."""

    OPENING = "OPENING"  # the balance found when the connection was first synced
    TRANSFER = "TRANSFER"  # deposits into and withdrawals out of the exchange
    TRADE = "TRADE"  # the two legs of a trade
    FEE = "FEE"  # trading commission and withdrawal fees


CONTRA_LABELS: dict[MovementRole, str] = {
    MovementRole.OPENING: "opening balance",
    MovementRole.TRANSFER: "transfers in/out",
    MovementRole.TRADE: "trading",
    MovementRole.FEE: "fees",
}


def exchange_wallet_account_id(connection_id: uuid.UUID, asset: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"dfps:ledger:exchange:{connection_id}:wallet:{asset}")


def exchange_contra_account_id(
    connection_id: uuid.UUID, asset: str, role: MovementRole
) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL, f"dfps:ledger:exchange:{connection_id}:{role.value.lower()}:{asset}"
    )
