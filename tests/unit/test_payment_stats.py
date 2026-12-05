"""Time buckets for payment statistics (pure functions)."""

from datetime import UTC, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from services.payment_service.app.stats import (
    StatsBucket,
    bucket_starts,
    count_buckets,
    next_bucket,
    truncate,
)

T = datetime(2026, 12, 5, 14, 37, 21, 123456, tzinfo=UTC)


def test_truncate_to_each_bucket():
    assert truncate(T, StatsBucket.MINUTE) == datetime(2026, 12, 5, 14, 37, tzinfo=UTC)
    assert truncate(T, StatsBucket.HOUR) == datetime(2026, 12, 5, 14, tzinfo=UTC)
    assert truncate(T, StatsBucket.DAY) == datetime(2026, 12, 5, tzinfo=UTC)
    assert truncate(T, StatsBucket.MONTH) == datetime(2026, 12, 1, tzinfo=UTC)


def test_truncate_converts_to_utc_first():
    seoul = T.astimezone(ZoneInfo("Asia/Seoul"))  # 23:37 local
    assert truncate(seoul, StatsBucket.DAY) == datetime(2026, 12, 5, tzinfo=UTC)


def test_months_roll_over_the_year():
    december = datetime(2026, 12, 1, tzinfo=UTC)
    assert next_bucket(december, StatsBucket.MONTH) == datetime(2027, 1, 1, tzinfo=UTC)


def test_a_day_in_hours_has_25_buckets_including_both_ends():
    starts = list(bucket_starts(T - timedelta(hours=24), T, StatsBucket.HOUR))
    assert len(starts) == 25
    assert starts[0] == datetime(2026, 12, 4, 14, tzinfo=UTC)
    assert starts[-1] == datetime(2026, 12, 5, 14, tzinfo=UTC)
    assert all(b - a == timedelta(hours=1) for a, b in pairwise(starts))


def test_a_year_in_months():
    assert count_buckets(T - timedelta(days=366), T, StatsBucket.MONTH) == 13
