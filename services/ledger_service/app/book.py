"""Applying a payment to the books: authorize, debit and credit in ONE database transaction.

This is the answer to "what if the process crashes after debiting A but
before crediting B?". The debit, the credit, the decision record and the
outgoing event are all written inside the caller's transaction:

    BEGIN
      lock A and B                       -- concurrent payments on A or B wait here
      read balances                      -- cannot go stale while we hold the locks
      check funds                        -- authorize or decline
      INSERT transaction (POSTED)        -- the decision
      INSERT posting  A  DEBIT  100,000  -- balance_after 900,000
      INSERT posting  B  CREDIT 100,000  -- balance_after 300,000
      INSERT outbox  ledger.transaction.posted
    COMMIT                               -- all of it, or (crash, error) none of it

A crash anywhere before COMMIT rolls everything back. The payment.created
event was never acknowledged, so it is redelivered and applied again from
scratch: no half-transfer can ever be observed.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from services.ledger_service.app.models import (
    LedgerAccount,
    LedgerAccountKind,
    LedgerTransaction,
    Posting,
    TransactionStatus,
    funding_account_id,
)
from services.ledger_service.app.posting import AccountState, Rejection, plan_postings
from shared.events.bus import PermanentEventError
from shared.events.contracts import DeclineReason, PaymentCreated, PaymentKind, PostingLine


@dataclass(frozen=True)
class Posted:
    transaction_id: UUID
    postings: list[PostingLine]


@dataclass(frozen=True)
class Rejected:
    transaction_id: UUID
    reason: DeclineReason
    detail: str


async def open_account(
    session: AsyncSession, account_id: UUID, *, currency: str, kind: LedgerAccountKind
) -> None:
    """Create the ledger account if it does not exist yet (idempotent)."""
    await session.execute(
        pg_insert(LedgerAccount)
        .values(id=account_id, kind=kind.value, currency=currency)
        .on_conflict_do_nothing(index_elements=["id"])
    )


async def current_balance(session: AsyncSession, account_id: UUID) -> int:
    """The newest posting's balance_after (0 before the first posting)."""
    balance = await session.scalar(
        select(Posting.balance_after)
        .where(Posting.account_id == account_id)
        .order_by(Posting.id.desc())
        .limit(1)
    )
    return balance or 0


async def apply_payment(session: AsyncSession, payment: PaymentCreated) -> Posted | Rejected:
    """Authorize and post ``payment`` inside the caller's (open) transaction."""
    if payment.kind is PaymentKind.DEPOSIT:
        debit_id = funding_account_id(payment.currency)
        debit_kind = LedgerAccountKind.SYSTEM
    else:
        if payment.source_account_id is None:
            raise PermanentEventError(f"transfer {payment.payment_id} has no source account")
        debit_id = payment.source_account_id
        debit_kind = LedgerAccountKind.CUSTOMER
    credit_id = payment.destination_account_id
    if debit_id == credit_id:
        raise PermanentEventError(f"payment {payment.payment_id} pays an account to itself")
    kinds = {debit_id: debit_kind, credit_id: LedgerAccountKind.CUSTOMER}

    # 1. Both ledger accounts must exist; account.opened may not have arrived yet.
    # 2. Lock them. Always in ascending ID order: a transfer A->B and a transfer
    #    B->A then queue for the same first lock instead of deadlocking.
    ordered_ids = sorted(kinds)
    for account_id in ordered_ids:
        await open_account(session, account_id, currency=payment.currency, kind=kinds[account_id])
    locked = (
        await session.scalars(
            select(LedgerAccount)
            .where(LedgerAccount.id.in_(ordered_ids))
            .order_by(LedgerAccount.id)
            .with_for_update()
        )
    ).all()

    # 3. Read balances under the locks, then authorize.
    states: dict[UUID, AccountState] = {}
    for account in locked:
        states[account.id] = AccountState(
            account_id=account.id,
            kind=LedgerAccountKind(account.kind),
            currency=account.currency,
            balance=await current_balance(session, account.id),
        )
    plan = plan_postings(
        debit=states[debit_id],
        credit=states[credit_id],
        amount=payment.amount,
        currency=payment.currency,
    )

    # 4. Record the decision, and the postings when authorized.
    transaction = LedgerTransaction(
        id=uuid4(),
        payment_id=payment.payment_id,
        kind=payment.kind.value,
        amount=payment.amount,
        currency=payment.currency,
        status=(
            TransactionStatus.REJECTED if isinstance(plan, Rejection) else TransactionStatus.POSTED
        ).value,
        reject_reason=plan.reason.value if isinstance(plan, Rejection) else None,
        reject_detail=plan.detail if isinstance(plan, Rejection) else None,
    )
    session.add(transaction)
    await session.flush()
    if isinstance(plan, Rejection):
        return Rejected(transaction_id=transaction.id, reason=plan.reason, detail=plan.detail)

    session.add_all(
        Posting(
            transaction_id=transaction.id,
            account_id=line.account_id,
            direction=line.direction.value,
            amount=line.amount,
            balance_after=line.balance_after,
        )
        for line in plan
    )
    await session.flush()
    return Posted(transaction_id=transaction.id, postings=plan)
