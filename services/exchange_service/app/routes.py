"""Exchange-service HTTP API.

Read-only views of the mirrored Binance account, plus two operator actions:
``POST /sync`` (sync now) and ``POST /rebaseline`` (start a new opening
balance). Nothing here can place an order or move funds at Binance.
"""

from __future__ import annotations

import time
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from services.exchange_service.app.activity import VENUE
from services.exchange_service.app.config import BinanceEnvironment, ExchangeSettings
from services.exchange_service.app.models import (
    Balance,
    Connection,
    ConnectionStatus,
    Deposit,
    LedgerStatus,
    ReconciliationRun,
    SyncRun,
    Trade,
    Withdrawal,
)
from services.exchange_service.app.schemas import (
    Accepted,
    AssetLineRead,
    BalanceRead,
    ConnectionRead,
    DepositRead,
    ExchangeStatus,
    Page,
    ReconciliationRead,
    SyncReportRead,
    SyncRunRead,
    SyncState,
    TradeRead,
    UserStreamRead,
    WithdrawalRead,
)
from shared.schemas.ledger_accounts import exchange_wallet_account_id
from shared.schemas.money import decimal_to_minor
from shared.utilities.app_factory import get_runtime
from shared.utilities.database import get_session

router = APIRouter(prefix="/v1/exchange", tags=["exchange"])

LIVE_NOTICE = (
    "Binance is not registered with Korea's Financial Intelligence Unit (FIU). Mirroring "
    "your own account with a read-only key is your own decision and has no investor "
    "protection; DFTPS must not offer Binance-backed services to other people in Korea."
)


def _settings(request: Request) -> ExchangeSettings:
    return get_runtime(request).settings  # type: ignore[return-value]


def _guidance(settings: ExchangeSettings, connection: Connection | None) -> str:
    if settings.binance_config_error:
        return "Fix the Binance settings in .env (one setting per line), then run make up."
    if not settings.enabled:
        return (
            "Binance is off. Set BINANCE_ENVIRONMENT=testnet and a Spot Testnet key "
            "(testnet.binance.vision) in .env, then restart exchange-service."
        )
    if not settings.has_credentials:
        return "Set BINANCE_API_KEY and BINANCE_API_SECRET in .env, then restart exchange-service."
    if connection is None:
        return "Connecting to Binance: the first sync takes the opening balance."
    if connection.status == ConnectionStatus.BLOCKED.value:
        return "Replace the key with a read-only one (Enable Reading only), then restart."
    if connection.status == ConnectionStatus.ERROR.value:
        return "The last sync failed; it is retried automatically. See the detail."
    return "Syncing. Trades, deposits and withdrawals after the opening are posted to the ledger."


async def current_connection_id(request: Request, session: AsyncSession) -> UUID | None:
    """The connection being synced now, else the newest one that is not retired."""
    engine = get_runtime(request).resources.get("sync")
    if engine is not None and engine.connection_id is not None:
        return engine.connection_id
    settings = _settings(request)
    query = select(Connection.id).where(
        Connection.venue == VENUE, Connection.status != ConnectionStatus.RETIRED.value
    )
    if settings.enabled:
        query = query.where(Connection.environment == settings.binance_environment.value)
    return await session.scalar(query.order_by(Connection.created_at.desc()).limit(1))


async def _resolve(
    request: Request, session: AsyncSession, connection_id: UUID | None
) -> UUID | None:
    return connection_id or await current_connection_id(request, session)


async def _latest_run(session: AsyncSession, connection_id: UUID) -> ReconciliationRun | None:
    return await session.scalar(
        select(ReconciliationRun)
        .where(ReconciliationRun.connection_id == connection_id)
        .order_by(ReconciliationRun.id.desc())
        .limit(1)
    )


@router.get("/status", response_model=ExchangeStatus)
async def exchange_status(
    request: Request, session: AsyncSession = Depends(get_session)
) -> ExchangeStatus:
    settings = _settings(request)
    resources = get_runtime(request).resources
    engine = resources.get("sync")
    stream = resources.get("user_stream")

    connection_id = await current_connection_id(request, session)
    connection = await session.get(Connection, connection_id) if connection_id else None
    run = await _latest_run(session, connection_id) if connection_id else None

    sync_state = None
    if engine is not None:
        last = engine.last_report
        sync_state = SyncState(
            running=engine.running,
            interval_seconds=settings.binance_sync_interval_seconds,
            next_run_at=engine.next_run_at,
            rate_limited_for_seconds=round(max(0.0, engine.not_before - time.monotonic()), 1),
            used_weight_1m=engine.client.used_weight_1m,
            clock_offset_ms=engine.client.clock_offset_ms,
            last=SyncReportRead(**vars(last)) if last is not None else None,
        )
    return ExchangeStatus(
        venue=VENUE,
        environment=settings.binance_environment.value,
        configured=settings.enabled and settings.has_credentials,
        config_error=settings.binance_config_error,
        read_only_enforced=settings.binance_environment is BinanceEnvironment.LIVE,
        rest_url=settings.rest_url if settings.enabled else None,
        symbols=settings.symbols,
        unknown_symbols=engine.unknown_symbols if engine is not None else [],
        guidance=_guidance(settings, connection),
        notice=LIVE_NOTICE if settings.binance_environment is BinanceEnvironment.LIVE else None,
        connection=ConnectionRead.model_validate(connection) if connection else None,
        sync=sync_state,
        user_stream=UserStreamRead(**stream.status()) if stream is not None else None,
        reconciliation=ReconciliationRead.model_validate(run) if run else None,
    )


@router.get("/balances", response_model=list[BalanceRead])
async def list_balances(
    request: Request,
    connection_id: UUID | None = Query(default=None),
    include_zero: bool = Query(default=False),
    session: AsyncSession = Depends(get_session),
) -> list[BalanceRead]:
    connection_id = await _resolve(request, session, connection_id)
    if connection_id is None:
        return []
    run = await _latest_run(session, connection_id)
    lines = {line["asset"]: AssetLineRead(**line) for line in (run.lines if run else [])}
    rows = await session.scalars(
        select(Balance).where(Balance.connection_id == connection_id).order_by(Balance.asset)
    )
    items = []
    for row in rows:
        total = row.free + row.locked
        if total == 0 and not include_zero:
            continue
        try:
            total_minor: int | None = decimal_to_minor(total, row.asset)
        except ValueError:
            total_minor = None
        items.append(
            BalanceRead(
                asset=row.asset,
                free=row.free,
                locked=row.locked,
                total=total,
                total_minor=total_minor,
                exchange_time=row.exchange_time,
                ledger_account_id=exchange_wallet_account_id(connection_id, row.asset),
                reconciliation=lines.get(row.asset),
            )
        )
    return items


async def _page(
    session: AsyncSession, query: Any, order: Any, limit: int, offset: int
) -> tuple[list[Any], int]:
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await session.scalars(query.order_by(*order).limit(limit).offset(offset))).all()
    return list(rows), total or 0


@router.get("/trades", response_model=Page[TradeRead])
async def list_trades(
    request: Request,
    connection_id: UUID | None = Query(default=None),
    symbol: str | None = Query(default=None, max_length=20),
    ledger_status: LedgerStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> Page[TradeRead]:
    connection_id = await _resolve(request, session, connection_id)
    if connection_id is None:
        return Page(items=[], total=0, limit=limit, offset=offset)
    query = select(Trade).where(Trade.connection_id == connection_id)
    if symbol:
        query = query.where(Trade.symbol == symbol.upper())
    if ledger_status is not None:
        query = query.where(Trade.ledger_status == ledger_status.value)
    rows, total = await _page(
        session, query, (Trade.executed_at.desc(), Trade.id.desc()), limit, offset
    )
    return Page(
        items=[TradeRead.model_validate(r) for r in rows], total=total, limit=limit, offset=offset
    )


@router.get("/deposits", response_model=Page[DepositRead])
async def list_deposits(
    request: Request,
    connection_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> Page[DepositRead]:
    connection_id = await _resolve(request, session, connection_id)
    if connection_id is None:
        return Page(items=[], total=0, limit=limit, offset=offset)
    query = select(Deposit).where(Deposit.connection_id == connection_id)
    rows, total = await _page(
        session, query, (Deposit.inserted_at.desc(), Deposit.id.desc()), limit, offset
    )
    return Page(
        items=[DepositRead.model_validate(r) for r in rows], total=total, limit=limit, offset=offset
    )


@router.get("/withdrawals", response_model=Page[WithdrawalRead])
async def list_withdrawals(
    request: Request,
    connection_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> Page[WithdrawalRead]:
    connection_id = await _resolve(request, session, connection_id)
    if connection_id is None:
        return Page(items=[], total=0, limit=limit, offset=offset)
    query = select(Withdrawal).where(Withdrawal.connection_id == connection_id)
    rows, total = await _page(
        session, query, (Withdrawal.applied_at.desc(), Withdrawal.id.desc()), limit, offset
    )
    return Page(
        items=[WithdrawalRead.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/reconciliation", response_model=Page[ReconciliationRead])
async def list_reconciliation_runs(
    request: Request,
    connection_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> Page[ReconciliationRead]:
    """Each change of result (repeats only increase ``checks``), newest first."""
    connection_id = await _resolve(request, session, connection_id)
    if connection_id is None:
        return Page(items=[], total=0, limit=limit, offset=offset)
    query = select(ReconciliationRun).where(ReconciliationRun.connection_id == connection_id)
    rows, total = await _page(session, query, (ReconciliationRun.id.desc(),), limit, offset)
    return Page(
        items=[ReconciliationRead.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/sync-runs", response_model=Page[SyncRunRead])
async def list_sync_runs(
    request: Request,
    connection_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> Page[SyncRunRead]:
    connection_id = await _resolve(request, session, connection_id)
    if connection_id is None:
        return Page(items=[], total=0, limit=limit, offset=offset)
    query = select(SyncRun).where(SyncRun.connection_id == connection_id)
    rows, total = await _page(session, query, (SyncRun.id.desc(),), limit, offset)
    return Page(
        items=[SyncRunRead.model_validate(r) for r in rows], total=total, limit=limit, offset=offset
    )


def _engine_or_409(request: Request) -> Any:
    engine = get_runtime(request).resources.get("sync")
    if engine is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail=_guidance(_settings(request), connection=None)
        )
    return engine


@router.post("/sync", response_model=Accepted, status_code=status.HTTP_202_ACCEPTED)
async def request_sync(request: Request) -> Accepted:
    """Sync now instead of at the next interval (debounced; rate limits still apply)."""
    engine = _engine_or_409(request)
    engine.trigger("api")
    return Accepted(status="queued", detail="A sync will start within a few seconds.")


@router.post("/rebaseline", response_model=Accepted, status_code=status.HTTP_202_ACCEPTED)
async def rebaseline(
    request: Request,
    confirm: bool = Query(default=False, description="Must be true: this starts new books"),
) -> Accepted:
    """Retire the current connection and take a new opening balance.

    Use it when Binance's history no longer matches the books, e.g. after the
    Spot Testnet's periodic reset. Old ledger accounts and postings are kept.
    """
    if not confirm:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Pass confirm=true: re-baselining starts a new set of mirrored accounts.",
        )
    engine = _engine_or_409(request)
    retired = await engine.rebaseline()
    if retired is None:
        return Accepted(status="queued", detail="No connection yet: the next sync creates one.")
    return Accepted(
        status="queued",
        detail=f"Connection {retired} retired; the next sync takes a new opening balance.",
    )
