"""Risk rule engine v1 (pure functions: no database needed)."""

import pytest

from services.risk_service.app.rules import (
    RULES,
    Features,
    assess,
    combine,
    large_amount_threshold,
    level_for,
)
from shared.events.contracts import PaymentKind, RiskLevel


def transfer(amount: int, **overrides) -> Features:
    base = {
        "kind": PaymentKind.TRANSFER,
        "amount": amount,
        "currency": "KRW",
        "prior_count": 0,
        "prior_median": None,
        "velocity_60s": 1,
        "counterparty_seen": True,
    }
    return Features(**{**base, **overrides})


def codes(features: Features) -> list[str]:
    return [hit.code for hit in assess(features).hits]


def test_an_ordinary_transfer_is_low_risk():
    result = assess(transfer(100_000, prior_count=5, prior_median=80_000))
    assert result.score == 0.0
    assert result.level is RiskLevel.LOW
    assert result.recommendation == "No action"
    assert result.hits == ()


def test_the_briefs_example_large_amount_is_flagged_and_explained():
    result = assess(transfer(5_000_000))
    assert codes(transfer(5_000_000)) == ["LARGE_AMOUNT"]
    assert result.score == 0.6
    assert result.level is RiskLevel.MEDIUM
    assert "Unusual transaction amount: ₩5,000,000" in result.hits[0].detail


def test_signals_combine_like_independent_probabilities():
    # Large, 25x the account's median, a burst of payments and a brand-new recipient:
    # 1 - (0.4 * 0.5 * 0.6 * 0.7) = 0.916, the spec's "0.92 HIGH: flag for manual review".
    features = transfer(
        5_000_000,
        prior_count=10,
        prior_median=200_000,
        velocity_60s=6,
        counterparty_seen=False,
    )
    result = assess(features)
    assert codes(features) == [
        "LARGE_AMOUNT",
        "AMOUNT_SPIKE",
        "HIGH_VELOCITY",
        "NEW_COUNTERPARTY_LARGE",
    ]
    assert result.score == pytest.approx(0.916)
    assert result.level is RiskLevel.HIGH
    assert result.recommendation == "Flag for manual review"
    assert "25.0x this account's median transfer" in result.hits[1].detail


def test_a_spike_needs_enough_history_to_mean_anything():
    assert "AMOUNT_SPIKE" not in codes(transfer(1_000_000, prior_count=2, prior_median=10_000))
    assert "AMOUNT_SPIKE" in codes(transfer(1_000_000, prior_count=3, prior_median=10_000))
    assert "AMOUNT_SPIKE" not in codes(transfer(49_999, prior_count=3, prior_median=10_000))


def test_velocity_weight_grows_with_a_burst():
    [five] = assess(transfer(1_000, velocity_60s=5)).hits
    [ten] = assess(transfer(1_000, velocity_60s=10)).hits
    assert (five.code, five.weight) == ("HIGH_VELOCITY", 0.4)
    assert ten.weight == 0.6
    assert "10 payments from this account in 60 seconds" in ten.detail
    assert assess(transfer(1_000, velocity_60s=4)).hits == ()


def test_new_counterparty_matters_only_for_large_transfers():
    assert codes(transfer(999_999, counterparty_seen=False)) == []
    assert codes(transfer(1_000_000, counterparty_seen=False)) == ["NEW_COUNTERPARTY_LARGE"]
    deposit = transfer(1_000_000, kind=PaymentKind.DEPOSIT, counterparty_seen=None)
    assert codes(deposit) == []


@pytest.mark.parametrize(
    ("currency", "threshold"),
    [("KRW", 5_000_000), ("JPY", 500_000), ("USD", 500_000), ("EUR", 500_000)],
)
def test_large_amount_threshold_is_in_minor_units(currency, threshold):
    assert large_amount_threshold(currency) == threshold


def test_usd_large_amount_detail_is_formatted_in_dollars():
    [hit] = assess(transfer(500_000, currency="USD")).hits
    assert "$5,000.00" in hit.detail


def test_score_and_level_boundaries():
    assert combine([]) == 0.0
    assert combine([0.6, 0.5]) == 0.8
    assert level_for(0.3999) is RiskLevel.LOW
    assert level_for(0.4) is RiskLevel.MEDIUM
    assert level_for(0.7) is RiskLevel.HIGH


def test_features_record_what_a_model_would_train_on():
    data = transfer(1_000_000, prior_count=4, prior_median=250_000).as_dict()
    assert data["kind"] == "TRANSFER"
    assert data["amount_log10"] == 6.0
    assert data["ratio_to_median"] == 4.0


def test_every_rule_is_documented():
    assert {rule.code for rule in RULES} == {
        "LARGE_AMOUNT",
        "AMOUNT_SPIKE",
        "HIGH_VELOCITY",
        "NEW_COUNTERPARTY_LARGE",
    }
    assert all(rule.description and 0 < rule.weight < 1 for rule in RULES)
