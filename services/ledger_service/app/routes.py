"""Ledger Service HTTP API (read-only: money moves only through events)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import BigInteger, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from services.ledger_service.app.models import LedgerAccount, LedgerTransaction, Posting
from services.ledger_service.app.schemas import (
    BalanceRead,
    CurrencyTotals,
    PostingRead,
    RunningBalanceMismatch,
    Statement,
    StatementLine,
    TransactionRead,
    TrialBalance,
)
from shared.utilities.database import get_session

balances_router = APIRouter(prefix="/v1/balances", tags=["balances"])
ledger_router = APIRouter(prefix="/v1/ledger", tags=["ledger"])


async def _ledger_account(session: AsyncSession, account_id: UUID) -> LedgerAccount:
    account = await session.get(LedgerAccount, account_id)
    if account is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail=f"the ledger has no account {account_id}",
        )
    return account


@balances_router.get("/{account_id}", response_model=BalanceRead)
async def get_balance(
    account_id: UUID, session: AsyncSession = Depends(get_session)
) -> BalanceRead:
    account = await _ledger_account(session, account_id)
    newest = (
        await session.execute(
            select(Posting.id, Posting.balance_after, Posting.created_at)
            .where(Posting.account_id == account_id)
            .order_by(Posting.id.desc())
            .limit(1)
        )
    ).first()
    return BalanceRead(
        account_id=account.id,
        kind=account.kind,
        currency=account.currency,
        balance=newest.balance_after if newest else 0,
        last_posting_id=newest.id if newest else None,
        as_of=newest.created_at if newest else None,
    )


@ledger_router.get("/accounts/{account_id}/postings", response_model=Statement)
async def get_statement(
    account_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> Statement:
    account = await _ledger_account(session, account_id)
    rows = await session.execute(
        select(Posting, LedgerTransaction.payment_id, LedgerTransaction.kind)
        .join(LedgerTransaction, LedgerTransaction.id == Posting.transaction_id)
        .where(Posting.account_id == account_id)
        .order_by(Posting.id.desc())
        .limit(limit)
        .offset(offset)
    )
    items = [
        StatementLine(
            **PostingRead.model_validate(posting).model_dump(), payment_id=payment_id, kind=kind
        )
        for posting, payment_id, kind in rows
    ]
    return Statement(
        account_id=account.id, currency=account.currency, items=items, limit=limit, offset=offset
    )


@ledger_router.get("/transactions/{transaction_id}", response_model=TransactionRead)
async def get_transaction(
    transaction_id: UUID, session: AsyncSession = Depends(get_session)
) -> TransactionRead:
    transaction = await session.get(LedgerTransaction, transaction_id)
    if transaction is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"ledger transaction {transaction_id} not found"
        )
    postings = await session.scalars(
        select(Posting).where(Posting.transaction_id == transaction_id).order_by(Posting.id)
    )
    return TransactionRead(
        id=transaction.id,
        payment_id=transaction.payment_id,
        kind=transaction.kind,
        status=transaction.status,
        amount=transaction.amount,
        currency=transaction.currency,
        reject_reason=transaction.reject_reason,
        reject_detail=transaction.reject_detail,
        created_at=transaction.created_at,
        postings=[PostingRead.model_validate(posting) for posting in postings],
    )


@ledger_router.get("/trial-balance", response_model=TrialBalance)
async def trial_balance(session: AsyncSession = Depends(get_session)) -> TrialBalance:
    """Audit the whole ledger. Scans every posting: an operator tool, not a hot path."""
    # SUM(bigint) is NUMERIC in PostgreSQL; cast back so the API returns integers.
    debit = func.coalesce(func.sum(Posting.amount).filter(Posting.direction == "DEBIT"), 0).cast(
        BigInteger
    )
    credit = func.coalesce(func.sum(Posting.amount).filter(Posting.direction == "CREDIT"), 0).cast(
        BigInteger
    )
    totals = await session.execute(
        select(LedgerAccount.currency, debit, credit, func.count(Posting.id))
        .join(LedgerAccount, LedgerAccount.id == Posting.account_id)
        .group_by(LedgerAccount.currency)
        .order_by(LedgerAccount.currency)
    )
    currencies = [
        CurrencyTotals(
            currency=currency,
            total_debits=debits,
            total_credits=credits,
            postings=count,
            balanced=debits == credits,
        )
        for currency, debits, credits, count in totals
    ]

    # Each account's newest balance_after must equal the sum of all its postings.
    signed = case((Posting.direction == "CREDIT", Posting.amount), else_=-Posting.amount)
    per_account = (
        select(
            Posting.account_id,
            func.sum(signed).cast(BigInteger).label("computed"),
            func.max(Posting.id).label("newest_id"),
        )
        .group_by(Posting.account_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(per_account.c.account_id, per_account.c.computed, Posting.balance_after).join(
                Posting, Posting.id == per_account.c.newest_id
            )
        )
    ).all()
    mismatches = [
        RunningBalanceMismatch(
            account_id=account_id, recorded_balance=recorded, computed_balance=computed
        )
        for account_id, computed, recorded in rows
        if computed != recorded
    ]
    return TrialBalance(
        balanced=all(c.balanced for c in currencies) and not mismatches,
        currencies=currencies,
        accounts_checked=len(rows),
        mismatches=mismatches,
    )
