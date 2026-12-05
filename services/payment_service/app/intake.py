"""Intake rules, as pure functions: idempotency fingerprints and account checks.

Intake runs synchronously while the client waits. It checks what the payment
service can know for sure (the accounts exist, are active, use the payment's
currency). The funds check is left to the ledger, where it runs under a row
lock in the same transaction that moves the money: checking funds here would
race with every other payment from the same account.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from shared.events.contracts import DeclineReason


@dataclass(frozen=True)
class AccountSnapshot:
    """What intake needs to know about an account, as account-service reports it."""

    id: UUID
    currency: str
    status: str


@dataclass(frozen=True)
class IntakeDecline:
    reason: DeclineReason
    detail: str


def request_fingerprint(kind: str, body: dict[str, Any]) -> str:
    """Stable hash of a request, so an Idempotency-Key can only replay the same request."""
    canonical = json.dumps({"kind": kind, "body": body}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def check_accounts(
    *, currency: str, destination: AccountSnapshot, source: AccountSnapshot | None
) -> IntakeDecline | None:
    """None if the accounts can take part in a payment in ``currency``."""
    parties = [("source", source), ("destination", destination)]
    for role, account in parties:
        if account is not None and account.status != "ACTIVE":
            return IntakeDecline(
                DeclineReason.ACCOUNT_NOT_ACTIVE,
                f"{role} account {account.id} is {account.status}",
            )
    for role, account in parties:
        if account is not None and account.currency != currency:
            return IntakeDecline(
                DeclineReason.CURRENCY_MISMATCH,
                f"{role} account {account.id} holds {account.currency}; "
                f"the payment is in {currency}",
            )
    return None
