"""Ledger Service HTTP API (read-only: money moves only through events)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import BigInteger, case, exists, func, literal, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from services.ledger_service.app.models import (
    LedgerAccount,
    LedgerAccountKind,
    LedgerTransaction,
    Posting,
    TransactionKind,
    TransactionStatus,
    funding_account_id,
)
from services.ledger_service.app.schemas import (
    BalancePage,
    BalanceRead,
    CurrencyHoldings,
    CurrencyTotals,
    LedgerSummary,
    LedgerSummaryRow,
    PostingRead,
    RunningBalanceMismatch,
    Statement,
    StatementLine,
    TransactionPage,
    TransactionRead,
    TrialBalance,
)
from shared.utilities.database import get_session

MAX_BULK_ACCOUNTS = 500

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


def _newest_posting():
    """LATERAL subquery: each ledger account's newest posting (index-only lookup on
    ix_postings_account_id_id), which carries the account's current balance."""
    return (
        select(Posting.id, Posting.balance_after, Posting.created_at)
        .where(Posting.account_id == LedgerAccount.id)
        .order_by(Posting.id.desc())
        .limit(1)
        .correlate(LedgerAccount)
        .lateral("newest")
    )


@balances_router.get("", response_model=BalancePage)
async def list_balances(
    account_id: list[UUID] | None = Query(
        default=None, description="Repeat to fetch several accounts in one call"
    ),
    kind: LedgerAccountKind | None = Query(default=None),
    currency: str | None = Query(default=None, min_length=2, max_length=16),
    limit: int = Query(default=200, ge=1, le=MAX_BULK_ACCOUNTS),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> BalancePage:
    if account_id is not None and len(account_id) > MAX_BULK_ACCOUNTS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"at most {MAX_BULK_ACCOUNTS} account_id values per request",
        )
    newest = _newest_posting()
    query = select(
        LedgerAccount.id,
        LedgerAccount.kind,
        LedgerAccount.currency,
        LedgerAccount.label,
        newest.c.id.label("posting_id"),
        newest.c.balance_after,
        newest.c.created_at.label("as_of"),
    ).outerjoin(newest, true())
    if account_id:
        query = query.where(LedgerAccount.id.in_(account_id))
    if kind is not None:
        query = query.where(LedgerAccount.kind == kind.value)
    if currency is not None:
        query = query.where(LedgerAccount.currency == currency.upper())

    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    newest_first = (LedgerAccount.created_at.desc(), LedgerAccount.id)
    rows = await session.execute(query.order_by(*newest_first).limit(limit).offset(offset))
    items = [
        BalanceRead(
            account_id=row.id,
            kind=row.kind,
            currency=row.currency,
            label=row.label,
            balance=row.balance_after or 0,
            last_posting_id=row.posting_id,
            as_of=row.as_of,
        )
        for row in rows
    ]

    # Totals over every account (not just this page), from the same newest postings.
    # SYSTEM accounts are the funding accounts and (Phase 4) exchange contra
    # accounts; only the funding accounts measure money deposited from outside.
    currencies = (await session.scalars(select(LedgerAccount.currency).distinct())).all()
    funding_ids = [funding_account_id(code) for code in currencies]
    role = case(
        (LedgerAccount.id.in_(funding_ids), literal("FUNDING")), else_=LedgerAccount.kind
    ).label("role")
    totals_newest = _newest_posting()
    held = func.coalesce(func.sum(func.coalesce(totals_newest.c.balance_after, 0)), 0)
    grouped = await session.execute(
        select(LedgerAccount.currency, role, held.cast(BigInteger), func.count())
        .outerjoin(totals_newest, true())
        .group_by(LedgerAccount.currency, role)
    )
    holdings: dict[str, CurrencyHoldings] = {}
    for row_currency, row_role, balance, accounts in grouped:
        entry = holdings.setdefault(
            row_currency,
            CurrencyHoldings(
                currency=row_currency,
                customer_balance=0,
                customer_accounts=0,
                external_funding=0,
                exchange_balance=0,
                exchange_accounts=0,
            ),
        )
        if row_role == LedgerAccountKind.CUSTOMER.value:
            entry.customer_balance += balance
            entry.customer_accounts += accounts
        elif row_role == LedgerAccountKind.EXTERNAL.value:
            entry.exchange_balance += balance
            entry.exchange_accounts += accounts
        elif row_role == "FUNDING":
            entry.external_funding -= balance  # the funding account goes negative as money enters
    return BalancePage(
        items=items,
        totals=sorted(holdings.values(), key=lambda h: h.currency),
        total=total or 0,
        limit=limit,
        offset=offset,
    )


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
        label=account.label,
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
        select(Posting, LedgerTransaction)
        .join(LedgerTransaction, LedgerTransaction.id == Posting.transaction_id)
        .where(Posting.account_id == account_id)
        .order_by(Posting.id.desc())
        .limit(limit)
        .offset(offset)
    )
    items = [
        StatementLine(
            **PostingRead.model_validate(posting).model_dump(),
            payment_id=transaction.payment_id,
            reference=transaction.reference,
            kind=transaction.kind,
            description=transaction.description,
            occurred_at=transaction.occurred_at,
        )
        for posting, transaction in rows
    ]
    return Statement(
        account_id=account.id, currency=account.currency, items=items, limit=limit, offset=offset
    )


def _transaction_read(transaction: LedgerTransaction, postings: list[Posting]) -> TransactionRead:
    return TransactionRead(
        id=transaction.id,
        payment_id=transaction.payment_id,
        reference=transaction.reference,
        kind=transaction.kind,
        status=transaction.status,
        amount=transaction.amount,
        currency=transaction.currency,
        reject_reason=transaction.reject_reason,
        reject_detail=transaction.reject_detail,
        description=transaction.description,
        occurred_at=transaction.occurred_at,
        created_at=transaction.created_at,
        postings=[PostingRead.model_validate(posting) for posting in postings],
    )


@ledger_router.get("/transactions", response_model=TransactionPage)
async def list_transactions(
    account_id: UUID | None = Query(default=None, description="Transactions that post to it"),
    payment_id: UUID | None = Query(default=None),
    transaction_status: TransactionStatus | None = Query(default=None, alias="status"),
    kind: list[TransactionKind] | None = Query(default=None, description="Repeat for several"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> TransactionPage:
    """The journal: every decided payment and posted exchange leg, newest first, with postings."""
    query = select(LedgerTransaction)
    if account_id is not None:
        query = query.where(
            exists().where(
                Posting.transaction_id == LedgerTransaction.id, Posting.account_id == account_id
            )
        )
    if payment_id is not None:
        query = query.where(LedgerTransaction.payment_id == payment_id)
    if transaction_status is not None:
        query = query.where(LedgerTransaction.status == transaction_status.value)
    if kind:
        query = query.where(LedgerTransaction.kind.in_([k.value for k in kind]))

    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    transactions = (
        await session.scalars(
            query.order_by(LedgerTransaction.created_at.desc(), LedgerTransaction.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    by_transaction: dict[UUID, list[Posting]] = {t.id: [] for t in transactions}
    if by_transaction:
        postings = await session.scalars(
            select(Posting)
            .where(Posting.transaction_id.in_(list(by_transaction)))
            .order_by(Posting.id)
        )
        for posting in postings:
            by_transaction[posting.transaction_id].append(posting)
    return TransactionPage(
        items=[_transaction_read(t, by_transaction[t.id]) for t in transactions],
        total=total or 0,
        limit=limit,
        offset=offset,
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
    return _transaction_read(transaction, list(postings))


@ledger_router.get("/summary", response_model=LedgerSummary)
async def ledger_summary(session: AsyncSession = Depends(get_session)) -> LedgerSummary:
    """Decided transactions per (currency, kind, status): what payment-service's
    completed and ledger-declined payments must reconcile against."""
    rows = await session.execute(
        select(
            LedgerTransaction.currency,
            LedgerTransaction.kind,
            LedgerTransaction.status,
            func.count(),
            func.coalesce(func.sum(LedgerTransaction.amount), 0).cast(BigInteger),
        )
        .group_by(LedgerTransaction.currency, LedgerTransaction.kind, LedgerTransaction.status)
        .order_by(LedgerTransaction.currency, LedgerTransaction.kind, LedgerTransaction.status)
    )
    return LedgerSummary(
        items=[
            LedgerSummaryRow(
                currency=currency, kind=kind, status=row_status, transactions=count, amount=amount
            )
            for currency, kind, row_status, count, amount in rows
        ]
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
