"""Payment statistics for the dashboard and reports.

Everything is computed from payment-service's own tables with aggregate SQL, so
the numbers are exact (no sampling) and always agree with GET /v1/payments.

Time buckets are UTC. ``bucket_starts`` fills gaps, so a quiet hour shows as
zero instead of disappearing from a chart.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import BigInteger, Float, Numeric, and_, func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from services.payment_service.app.models import Payment, PaymentStatus, PaymentStatusChange
from services.payment_service.app.schemas import (
    AccountActivity,
    AmountBand,
    DeclineReasonCount,
    LatencySummary,
    PaymentStats,
    SeriesPoint,
    StatusTotal,
)

MAX_SERIES_POINTS = 1_500
TOP_ACCOUNTS = 10


class StatsBucket(StrEnum):
    MINUTE = "minute"
    HOUR = "hour"
    DAY = "day"
    MONTH = "month"


def truncate(moment: datetime, bucket: StatsBucket) -> datetime:
    moment = moment.astimezone(UTC).replace(second=0, microsecond=0)
    if bucket is StatsBucket.MINUTE:
        return moment
    moment = moment.replace(minute=0)
    if bucket is StatsBucket.HOUR:
        return moment
    moment = moment.replace(hour=0)
    if bucket is StatsBucket.DAY:
        return moment
    return moment.replace(day=1)


def next_bucket(moment: datetime, bucket: StatsBucket) -> datetime:
    if bucket is StatsBucket.MINUTE:
        return moment + timedelta(minutes=1)
    if bucket is StatsBucket.HOUR:
        return moment + timedelta(hours=1)
    if bucket is StatsBucket.DAY:
        return moment + timedelta(days=1)
    year, month = (moment.year + 1, 1) if moment.month == 12 else (moment.year, moment.month + 1)
    return moment.replace(year=year, month=month)


def bucket_starts(start: datetime, end: datetime, bucket: StatsBucket) -> Iterator[datetime]:
    """Every bucket that overlaps [start, end], oldest first."""
    moment = truncate(start, bucket)
    while moment <= end:
        yield moment
        moment = next_bucket(moment, bucket)


def count_buckets(start: datetime, end: datetime, bucket: StatsBucket) -> int:
    return sum(1 for _ in bucket_starts(start, end, bucket))


def _bucket_expr(bucket: StatsBucket):
    # timezone('UTC', timestamptz) gives the UTC wall-clock time, so buckets do
    # not depend on the database session's TimeZone setting.
    return func.date_trunc(bucket.value, func.timezone("UTC", Payment.created_at))


def _as_utc(naive: datetime) -> datetime:
    return naive.replace(tzinfo=UTC)


async def _status_totals(session: AsyncSession, *conditions) -> list[StatusTotal]:
    rows = await session.execute(
        select(
            Payment.status,
            Payment.kind,
            Payment.currency,
            func.count(),
            func.coalesce(func.sum(Payment.amount), 0).cast(BigInteger),
        )
        .where(*conditions)
        .group_by(Payment.status, Payment.kind, Payment.currency)
        .order_by(Payment.currency, Payment.kind, Payment.status)
    )
    return [
        StatusTotal(status=status, kind=kind, currency=currency, payments=count, amount=amount)
        for status, kind, currency, count, amount in rows
    ]


def _latency_ms():
    """PENDING -> decided, measured from creation to the ledger's verdict being applied.

    Payments declined at intake never were PENDING, so they have no latency.
    """
    return (
        func.extract("epoch", PaymentStatusChange.occurred_at - Payment.created_at) * 1000
    ).cast(Float)


def _decided_join():
    return and_(
        PaymentStatusChange.payment_id == Payment.id,
        PaymentStatusChange.from_status == PaymentStatus.PENDING.value,
        PaymentStatusChange.to_status.in_(
            [PaymentStatus.COMPLETED.value, PaymentStatus.DECLINED.value]
        ),
    )


async def compute_stats(
    session: AsyncSession, *, window_start: datetime, window_end: datetime, bucket: StatsBucket
) -> PaymentStats:
    in_window = Payment.created_at >= window_start
    bucket_col = _bucket_expr(bucket)

    totals = await _status_totals(session)
    window_totals = await _status_totals(session, in_window)

    # -- series: counts and completed volume per bucket ---------------------------------
    points: dict[datetime, SeriesPoint] = {
        moment: SeriesPoint(bucket_start=moment)
        for moment in bucket_starts(window_start, window_end, bucket)
    }
    rows = await session.execute(
        select(
            bucket_col,
            Payment.status,
            Payment.kind,
            Payment.currency,
            func.count(),
            func.coalesce(func.sum(Payment.amount), 0).cast(BigInteger),
        )
        .where(in_window)
        .group_by(bucket_col, Payment.status, Payment.kind, Payment.currency)
    )
    for moment, status, kind, currency, count, amount in rows:
        point = points.get(_as_utc(moment))
        if point is None:  # created after window_end was computed: next refresh shows it
            continue
        point.payments += count
        if kind == "TRANSFER":
            point.transfers += count
        else:
            point.deposits += count
        if status == PaymentStatus.COMPLETED.value:
            point.completed += count
            point.completed_amount[currency] = point.completed_amount.get(currency, 0) + amount
        elif status == PaymentStatus.DECLINED.value:
            point.declined += count
        else:
            point.pending += count

    latency = _latency_ms()
    per_bucket_latency = await session.execute(
        select(
            bucket_col,
            func.percentile_cont(0.5).within_group(latency),
            func.percentile_cont(0.95).within_group(latency),
        )
        .select_from(Payment)
        .join(PaymentStatusChange, _decided_join())
        .where(in_window)
        .group_by(bucket_col)
    )
    for moment, p50, p95 in per_bucket_latency:
        point = points.get(_as_utc(moment))
        if point is not None:
            point.latency_p50_ms = round(p50, 1)
            point.latency_p95_ms = round(p95, 1)

    # -- latency over the whole window ---------------------------------------------------
    samples, p50, p95, p99, slowest = (
        await session.execute(
            select(
                func.count(),
                func.percentile_cont(0.5).within_group(latency),
                func.percentile_cont(0.95).within_group(latency),
                func.percentile_cont(0.99).within_group(latency),
                func.max(latency),
            )
            .select_from(Payment)
            .join(PaymentStatusChange, _decided_join())
            .where(in_window)
        )
    ).one()

    def rounded(value: float | None) -> float | None:
        return None if value is None else round(value, 1)

    # -- why payments were declined ------------------------------------------------------
    reasons = await session.execute(
        select(Payment.decline_reason, func.count())
        .where(in_window, Payment.status == PaymentStatus.DECLINED.value)
        .group_by(Payment.decline_reason)
        .order_by(func.count().desc())
    )

    # -- most active accounts (either side of a completed payment) ----------------------
    completed_in_window = and_(in_window, Payment.status == PaymentStatus.COMPLETED.value)
    sides = union_all(
        select(
            Payment.source_account_id.label("account_id"), Payment.currency, Payment.amount
        ).where(completed_in_window, Payment.source_account_id.is_not(None)),
        select(
            Payment.destination_account_id.label("account_id"), Payment.currency, Payment.amount
        ).where(completed_in_window),
    ).subquery()
    top = await session.execute(
        select(
            sides.c.account_id,
            sides.c.currency,
            func.count(),
            func.sum(sides.c.amount).cast(BigInteger),
        )
        .group_by(sides.c.account_id, sides.c.currency)
        .order_by(func.count().desc(), func.sum(sides.c.amount).desc())
        .limit(TOP_ACCOUNTS)
    )

    # -- amount distribution: payments per order of magnitude --------------------------
    magnitude = func.floor(func.log(Payment.amount.cast(Numeric))).cast(BigInteger)
    bands = await session.execute(
        select(Payment.currency, magnitude, func.count())
        .where(in_window)
        .group_by(Payment.currency, magnitude)
        .order_by(Payment.currency, magnitude)
    )

    by_reason: defaultdict[str, int] = defaultdict(int)
    for reason, count in reasons:
        by_reason[reason or "UNKNOWN"] += count

    return PaymentStats(
        generated_at=datetime.now(UTC),
        window_start=window_start,
        window_end=window_end,
        bucket=bucket.value,
        totals=totals,
        window_totals=window_totals,
        series=list(points.values()),
        latency=LatencySummary(
            samples=samples,
            p50_ms=rounded(p50),
            p95_ms=rounded(p95),
            p99_ms=rounded(p99),
            max_ms=rounded(slowest),
        ),
        decline_reasons=[
            DeclineReasonCount(reason=reason, payments=count) for reason, count in by_reason.items()
        ],
        top_accounts=[
            AccountActivity(account_id=account_id, currency=currency, payments=count, amount=amount)
            for account_id, currency, count, amount in top
        ],
        amount_histogram=[
            AmountBand(currency=currency, magnitude=band, payments=count)
            for currency, band, count in bands
        ],
    )
