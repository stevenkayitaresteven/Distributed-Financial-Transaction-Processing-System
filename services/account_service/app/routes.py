"""Account Service HTTP API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import String, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from services.account_service.app.models import Account, AccountStatus, outbox
from services.account_service.app.schemas import (
    AccountCreate,
    AccountPage,
    AccountRead,
    AccountStatusUpdate,
)
from shared.events import streams
from shared.events.contracts import ACCOUNT_OPENED, AccountOpened, build_event
from shared.events.outbox import add_to_outbox
from shared.utilities.app_factory import ServiceRuntime, get_runtime
from shared.utilities.database import get_session

router = APIRouter(prefix="/v1/accounts", tags=["accounts"])

# Status changes allowed through the API. Closing needs a zero ledger balance,
# which arrives with the account lifecycle work in a later phase.
_ALLOWED_STATUS_CHANGES = {
    AccountStatus.ACTIVE: {AccountStatus.FROZEN},
    AccountStatus.FROZEN: {AccountStatus.ACTIVE},
    AccountStatus.CLOSED: set(),
}


@router.post("", response_model=AccountRead, status_code=status.HTTP_201_CREATED)
async def create_account(
    body: AccountCreate,
    response: Response,
    session: AsyncSession = Depends(get_session),
    runtime: ServiceRuntime = Depends(get_runtime),
) -> Account:
    account = Account(owner_name=body.owner_name, currency=body.currency)
    async with session.begin():  # COMMIT on success, ROLLBACK on any exception
        session.add(account)
        await session.flush()
        # Same transaction: the account and its account.opened event exist together or not at all.
        event = build_event(
            ACCOUNT_OPENED,
            AccountOpened(account_id=account.id, currency=account.currency),
            source=runtime.settings.service_name,
        )
        await add_to_outbox(session, outbox, streams.ACCOUNTS, event)
    runtime.notify_outbox()
    response.headers["Location"] = f"/v1/accounts/{account.id}"
    return account


@router.get("/{account_id}", response_model=AccountRead)
async def get_account(account_id: UUID, session: AsyncSession = Depends(get_session)) -> Account:
    account = await session.get(Account, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"account {account_id} not found")
    return account


@router.patch("/{account_id}", response_model=AccountRead)
async def update_account_status(
    account_id: UUID,
    body: AccountStatusUpdate,
    session: AsyncSession = Depends(get_session),
) -> Account:
    async with session.begin():
        account = await session.get(Account, account_id, with_for_update=True)
        if account is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"account {account_id} not found")
        current = AccountStatus(account.status)
        if body.status != current:
            if body.status not in _ALLOWED_STATUS_CHANGES[current]:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    detail=f"cannot change account status from {current} to {body.status}",
                )
            account.status = body.status.value
    return account


@router.get("", response_model=AccountPage)
async def list_accounts(
    q: str | None = Query(
        default=None, max_length=200, description="Owner name contains, or account ID prefix"
    ),
    account_status: AccountStatus | None = Query(default=None, alias="status"),
    currency: str | None = Query(default=None, min_length=3, max_length=3),
    newest_first: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> AccountPage:
    query = select(Account)
    if q and q.strip():
        term = q.strip()
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(
            or_(
                Account.owner_name.ilike(f"%{escaped}%", escape="\\"),
                func.cast(Account.id, String).like(f"{escaped.lower()}%", escape="\\"),
            )
        )
    if account_status is not None:
        query = query.where(Account.status == account_status.value)
    if currency is not None:
        query = query.where(Account.currency == currency.upper())

    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    order = (
        (Account.created_at.desc(), Account.id.desc())
        if newest_first
        else (Account.created_at, Account.id)
    )
    rows = await session.scalars(query.order_by(*order).limit(limit).offset(offset))
    return AccountPage(
        items=[AccountRead.model_validate(row) for row in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
    )
