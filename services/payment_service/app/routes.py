"""Payment Service HTTP API.

POST /v1/transfers        move money between two accounts      (Idempotency-Key required)
POST /v1/deposits         money entering one account from outside (Idempotency-Key required)
GET  /v1/payments/{id}    a payment and its status history
GET  /v1/payments         list, filtered by account / status / kind
GET  /v1/payments/stats   counts, volume over time, latency percentiles

Status codes of the POSTs:
  202 Accepted   new payment, PENDING: the ledger is processing it asynchronously;
                 poll the Location header until it is COMPLETED or DECLINED
  201 Created    new payment that intake already DECLINED (e.g. a frozen account)
  200 OK         a retry with the same Idempotency-Key: the original payment, with
                 header ``Idempotent-Replayed: true``; no money moves again
  400            Idempotency-Key header missing
  422            invalid body, unknown account, or a key reused for another request
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from services.payment_service.app.accounts_client import AccountDirectory
from services.payment_service.app.models import Payment, PaymentStatus, PaymentStatusChange
from services.payment_service.app.schemas import (
    DepositCreate,
    PaymentDetail,
    PaymentPage,
    PaymentRead,
    PaymentStats,
    StatusChangeRead,
    TransferCreate,
)
from services.payment_service.app.service import (
    IdempotencyKeyReusedError,
    IntakeResult,
    PaymentOrder,
    UnknownAccountError,
    initiate_payment,
)
from services.payment_service.app.stats import (
    MAX_SERIES_POINTS,
    StatsBucket,
    compute_stats,
    count_buckets,
)
from shared.events.contracts import PaymentKind
from shared.utilities.app_factory import ServiceRuntime, get_runtime
from shared.utilities.database import get_session

router = APIRouter(prefix="/v1", tags=["payments"])

IDEMPOTENCY_HEADER = "Idempotency-Key"
MAX_IDEMPOTENCY_KEY_LENGTH = 255

_POST_RESPONSES: dict[int | str, dict] = {
    200: {"model": PaymentRead, "description": "Replay of an earlier request with this key"},
    201: {"model": PaymentRead, "description": "Created, but declined at intake"},
    400: {"description": "Idempotency-Key header missing or too long"},
    422: {"description": "Invalid body, unknown account, or key reused for another request"},
}


def idempotency_key(
    value: str | None = Header(
        default=None,
        alias=IDEMPOTENCY_HEADER,
        description="Unique per payment, e.g. a UUID. Retries must reuse it.",
    ),
) -> str:
    key = (value or "").strip()
    if not key:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail=f"the {IDEMPOTENCY_HEADER} header is required (e.g. a new UUID per payment)",
        )
    if len(key) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail=f"{IDEMPOTENCY_HEADER} must be at most {MAX_IDEMPOTENCY_KEY_LENGTH} characters",
        )
    return key


def get_accounts(runtime: ServiceRuntime = Depends(get_runtime)) -> AccountDirectory:
    return runtime.resources["accounts"]


async def _accept(
    order: PaymentOrder,
    key: str,
    response: Response,
    session: AsyncSession,
    accounts: AccountDirectory,
    runtime: ServiceRuntime,
) -> PaymentRead:
    try:
        result: IntakeResult = await initiate_payment(
            session=session, accounts=accounts, runtime=runtime, order=order, idempotency_key=key
        )
    except (UnknownAccountError, IdempotencyKeyReusedError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    payment = result.payment
    response.headers["Location"] = f"/v1/payments/{payment.id}"
    if result.replayed:
        response.status_code = status.HTTP_200_OK
        response.headers["Idempotent-Replayed"] = "true"
    elif payment.status == PaymentStatus.PENDING:
        response.status_code = status.HTTP_202_ACCEPTED
    else:
        response.status_code = status.HTTP_201_CREATED
    return PaymentRead.model_validate(payment)


@router.post(
    "/transfers",
    response_model=PaymentRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_POST_RESPONSES,
)
async def create_transfer(
    body: TransferCreate,
    response: Response,
    key: str = Depends(idempotency_key),
    session: AsyncSession = Depends(get_session),
    accounts: AccountDirectory = Depends(get_accounts),
    runtime: ServiceRuntime = Depends(get_runtime),
) -> PaymentRead:
    order = PaymentOrder(
        kind=PaymentKind.TRANSFER,
        source_account_id=body.source_account_id,
        destination_account_id=body.destination_account_id,
        amount=body.amount,
        currency=body.currency,
        description=body.description,
        request_body=body.model_dump(mode="json"),
    )
    return await _accept(order, key, response, session, accounts, runtime)


@router.post(
    "/deposits",
    response_model=PaymentRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_POST_RESPONSES,
)
async def create_deposit(
    body: DepositCreate,
    response: Response,
    key: str = Depends(idempotency_key),
    session: AsyncSession = Depends(get_session),
    accounts: AccountDirectory = Depends(get_accounts),
    runtime: ServiceRuntime = Depends(get_runtime),
) -> PaymentRead:
    order = PaymentOrder(
        kind=PaymentKind.DEPOSIT,
        source_account_id=None,
        destination_account_id=body.account_id,
        amount=body.amount,
        currency=body.currency,
        description=body.description,
        request_body=body.model_dump(mode="json"),
    )
    return await _accept(order, key, response, session, accounts, runtime)


@router.get("/payments/stats", response_model=PaymentStats)
async def payment_stats(
    window_hours: int = Query(default=24, ge=1, le=24 * 366, description="How far back"),
    bucket: StatsBucket = Query(default=StatsBucket.HOUR),
    session: AsyncSession = Depends(get_session),
) -> PaymentStats:
    """Totals, volume over time, latency percentiles and distributions.

    Registered before ``/payments/{payment_id}`` so that "stats" is not parsed as an ID.
    """
    window_end = datetime.now(UTC)
    window_start = window_end - timedelta(hours=window_hours)
    if count_buckets(window_start, window_end, bucket) > MAX_SERIES_POINTS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{window_hours}h in {bucket.value} buckets is more than "
            f"{MAX_SERIES_POINTS} points; use a larger bucket",
        )
    return await compute_stats(
        session, window_start=window_start, window_end=window_end, bucket=bucket
    )


@router.get("/payments/{payment_id}", response_model=PaymentDetail)
async def get_payment(
    payment_id: UUID, session: AsyncSession = Depends(get_session)
) -> PaymentDetail:
    payment = await session.get(Payment, payment_id)
    if payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"payment {payment_id} not found")
    history = await session.scalars(
        select(PaymentStatusChange)
        .where(PaymentStatusChange.payment_id == payment_id)
        .order_by(PaymentStatusChange.id)
    )
    return PaymentDetail(
        **PaymentRead.model_validate(payment).model_dump(),
        history=[StatusChangeRead.model_validate(change) for change in history],
    )


@router.get("/payments", response_model=PaymentPage)
async def list_payments(
    account_id: UUID | None = Query(default=None, description="As source or destination"),
    payment_status: PaymentStatus | None = Query(default=None, alias="status"),
    kind: PaymentKind | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> PaymentPage:
    query = select(Payment)
    if account_id is not None:
        query = query.where(
            or_(
                Payment.source_account_id == account_id,
                Payment.destination_account_id == account_id,
            )
        )
    if payment_status is not None:
        query = query.where(Payment.status == payment_status.value)
    if kind is not None:
        query = query.where(Payment.kind == kind.value)
    rows = await session.scalars(
        query.order_by(Payment.created_at.desc(), Payment.id).limit(limit).offset(offset)
    )
    return PaymentPage(
        items=[PaymentRead.model_validate(row) for row in rows], limit=limit, offset=offset
    )
