"""Notification Service HTTP API."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.notification_service.app.models import Notification, NotificationKind
from shared.utilities.database import get_session

router = APIRouter(prefix="/v1/notifications", tags=["notifications"])


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_id: UUID
    payment_id: UUID
    account_id: UUID
    kind: NotificationKind
    amount: int
    currency: str
    balance_after: int | None
    message: str
    created_at: datetime


class NotificationPage(BaseModel):
    items: list[NotificationRead]  # newest first
    limit: int
    offset: int


@router.get("", response_model=NotificationPage)
async def list_notifications(
    account_id: UUID | None = Query(default=None),
    payment_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> NotificationPage:
    query = select(Notification)
    if account_id is not None:
        query = query.where(Notification.account_id == account_id)
    if payment_id is not None:
        query = query.where(Notification.payment_id == payment_id)
    rows = await session.scalars(
        query.order_by(Notification.created_at.desc(), Notification.id).limit(limit).offset(offset)
    )
    return NotificationPage(
        items=[NotificationRead.model_validate(row) for row in rows], limit=limit, offset=offset
    )
