"""Account Service HTTP API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.account_service.app.models import Account
from services.account_service.app.schemas import AccountCreate, AccountPage, AccountRead
from shared.utilities.database import get_session

router = APIRouter(prefix="/v1/accounts", tags=["accounts"])


@router.post("", response_model=AccountRead, status_code=status.HTTP_201_CREATED)
async def create_account(
    body: AccountCreate,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> Account:
    account = Account(owner_name=body.owner_name, currency=body.currency)
    async with session.begin():  # COMMIT on success, ROLLBACK on any exception
        session.add(account)
    response.headers["Location"] = f"/v1/accounts/{account.id}"
    return account


@router.get("/{account_id}", response_model=AccountRead)
async def get_account(account_id: UUID, session: AsyncSession = Depends(get_session)) -> Account:
    account = await session.get(Account, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"account {account_id} not found")
    return account


@router.get("", response_model=AccountPage)
async def list_accounts(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> AccountPage:
    rows = await session.scalars(
        select(Account).order_by(Account.created_at, Account.id).limit(limit).offset(offset)
    )
    return AccountPage(
        items=[AccountRead.model_validate(row) for row in rows], limit=limit, offset=offset
    )
