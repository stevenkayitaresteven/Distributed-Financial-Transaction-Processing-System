"""The ledger's guarantees, tested directly against PostgreSQL.

These bypass the HTTP API on purpose: they prove the *database* enforces
double entry and immutability, and that row locks keep concurrent payments
correct even when many run at the same instant.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from services.ledger_service.app.book import Posted, Rejected, apply_payment, current_balance
from services.ledger_service.app.models import LedgerTransaction, Posting
from shared.events.contracts import PaymentCreated, PaymentKind
from shared.utilities.database import Database


def payment(kind: PaymentKind, destination: uuid.UUID, amount: int, source=None) -> PaymentCreated:
    return PaymentCreated(
        payment_id=uuid.uuid4(),
        kind=kind,
        source_account_id=source,
        destination_account_id=destination,
        amount=amount,
        currency="KRW",
    )


async def apply(db: Database, order: PaymentCreated) -> Posted | Rejected:
    async with db.session_factory() as session, session.begin():
        return await apply_payment(session, order)


async def balance_of(db: Database, account_id: uuid.UUID) -> int:
    async with db.session_factory() as session:
        return await current_balance(session, account_id)


async def funded_account(db: Database, amount: int) -> uuid.UUID:
    account = uuid.uuid4()
    outcome = await apply(db, payment(PaymentKind.DEPOSIT, account, amount))
    assert isinstance(outcome, Posted)
    return account


# -- concurrency ----------------------------------------------------------------------


async def test_twenty_simultaneous_debits_never_overdraw(ledger_db):
    a, b = await funded_account(ledger_db, 1_000_000), uuid.uuid4()

    outcomes = await asyncio.gather(
        *(apply(ledger_db, payment(PaymentKind.TRANSFER, b, 100_000, source=a)) for _ in range(20))
    )

    assert sum(isinstance(o, Posted) for o in outcomes) == 10
    assert sum(isinstance(o, Rejected) for o in outcomes) == 10
    assert await balance_of(ledger_db, a) == 0
    assert await balance_of(ledger_db, b) == 1_000_000


async def test_opposite_transfers_at_the_same_time_do_not_deadlock(ledger_db):
    a = await funded_account(ledger_db, 500_000)
    b = await funded_account(ledger_db, 500_000)

    orders = [payment(PaymentKind.TRANSFER, b, 50_000, source=a) for _ in range(10)]
    orders += [payment(PaymentKind.TRANSFER, a, 50_000, source=b) for _ in range(10)]
    # Locks are always taken in ascending account ID order, so A->B and B->A
    # queue for the same first lock instead of each holding what the other needs.
    outcomes = await asyncio.gather(*(apply(ledger_db, order) for order in orders))

    assert all(isinstance(o, Posted) for o in outcomes)  # no deadlock errors, no declines
    assert await balance_of(ledger_db, a) + await balance_of(ledger_db, b) == 1_000_000


# -- invariants enforced by PostgreSQL ------------------------------------------------


async def test_postings_cannot_be_updated_or_deleted(ledger_db):
    account = await funded_account(ledger_db, 1_000)
    for statement in (
        "UPDATE postings SET amount = amount + 1 WHERE account_id = :account",
        "DELETE FROM postings WHERE account_id = :account",
    ):
        async with ledger_db.session_factory() as session:
            with pytest.raises(DBAPIError, match="append-only"):
                async with session.begin():
                    await session.execute(text(statement), {"account": account})
    assert await balance_of(ledger_db, account) == 1_000


async def test_decided_transactions_cannot_be_rewritten(ledger_db):
    account = await funded_account(ledger_db, 1_000)
    async with ledger_db.session_factory() as session:
        with pytest.raises(DBAPIError, match="append-only"):
            async with session.begin():
                await session.execute(
                    text(
                        "UPDATE transactions SET status = 'REJECTED', reject_reason = 'X' "
                        "WHERE id IN (SELECT transaction_id FROM postings WHERE account_id = :a)"
                    ),
                    {"a": account},
                )


async def test_an_unbalanced_transaction_cannot_be_committed(ledger_db):
    debit_side, credit_side = (
        await funded_account(ledger_db, 1_000),
        await funded_account(ledger_db, 1_000),
    )
    transaction_id = uuid.uuid4()
    async with ledger_db.session_factory() as session:
        with pytest.raises(DBAPIError, match="unbalanced"):
            async with session.begin():  # the check runs at COMMIT
                session.add(
                    LedgerTransaction(
                        id=transaction_id,
                        payment_id=uuid.uuid4(),
                        kind="TRANSFER",
                        status="POSTED",
                        amount=500,
                        currency="KRW",
                    )
                )
                await session.flush()
                session.add_all(
                    [
                        Posting(
                            transaction_id=transaction_id,
                            account_id=debit_side,
                            direction="DEBIT",
                            amount=500,
                            balance_after=500,
                        ),
                        # A bug that credits more than it debits: money from nowhere.
                        Posting(
                            transaction_id=transaction_id,
                            account_id=credit_side,
                            direction="CREDIT",
                            amount=5_000,
                            balance_after=6_000,
                        ),
                    ]
                )
    async with ledger_db.session_factory() as session:
        assert await session.get(LedgerTransaction, transaction_id) is None  # nothing committed
    assert await balance_of(ledger_db, credit_side) == 1_000


async def test_a_posted_transaction_needs_postings(ledger_db):
    async with ledger_db.session_factory() as session:
        with pytest.raises(DBAPIError, match="at least 2 needed"):
            async with session.begin():
                session.add(
                    LedgerTransaction(
                        payment_id=uuid.uuid4(),
                        kind="DEPOSIT",
                        status="POSTED",
                        amount=1,
                        currency="KRW",
                    )
                )


async def test_a_payment_can_be_decided_only_once(ledger_db):
    account = uuid.uuid4()
    order = payment(PaymentKind.DEPOSIT, account, 1_000)
    await apply(ledger_db, order)
    with pytest.raises(DBAPIError, match="uq_transactions_payment_id"):
        await apply(ledger_db, order)  # the same payment again
    async with ledger_db.session_factory() as session:
        decided = await session.scalars(
            select(LedgerTransaction.id).where(LedgerTransaction.payment_id == order.payment_id)
        )
        assert len(decided.all()) == 1
    assert await balance_of(ledger_db, account) == 1_000
