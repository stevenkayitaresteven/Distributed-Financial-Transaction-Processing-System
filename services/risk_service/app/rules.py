"""Rule engine v1: transparent, explainable risk scoring (pure functions, no I/O).

Every rule that fires contributes a weight w in (0, 1). Weights combine like
independent probabilities of "this is suspicious":

    score = 1 - (1 - w1) * (1 - w2) * ...

so one strong signal scores high, several weak ones add up, and the score never
exceeds 1. The score maps to a level and a recommendation an analyst can act on.

These rules are the baseline the PyTorch model (Phase 3b) must beat, and the
``Features`` they read are stored with every assessment, so the model can be
trained on exactly what the rules saw.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from shared.events.contracts import PaymentKind, RiskLevel
from shared.schemas.money import MINOR_UNIT_EXPONENTS, format_amount

MODEL_VERSION = "rules-v1"

# "Large" in each currency's major unit (₩5,000,000 is roughly $3,600).
LARGE_AMOUNT_MAJOR_UNITS: dict[str, int] = {
    "KRW": 5_000_000,
    "JPY": 500_000,
    "USD": 5_000,
    "EUR": 5_000,
}

SPIKE_MIN_HISTORY = 3  # earlier payments needed before "unusual for this account" means anything
SPIKE_RATIO = 5.0  # amount >= 5x the account's median payment
VELOCITY_WINDOW_SECONDS = 60
VELOCITY_THRESHOLD = 5  # payments from one account within the window
VELOCITY_BURST = 10
NEW_COUNTERPARTY_SHARE = 0.2  # first payment to someone, and at least 20% of "large"

HIGH_THRESHOLD = 0.7
MEDIUM_THRESHOLD = 0.4


@dataclass(frozen=True)
class RuleSpec:
    code: str
    weight: float
    applies_to: tuple[PaymentKind, ...]
    description: str


RULES: tuple[RuleSpec, ...] = (
    RuleSpec(
        "LARGE_AMOUNT",
        0.6,
        (PaymentKind.TRANSFER, PaymentKind.DEPOSIT),
        "Amount at or above the review threshold for its currency "
        "(₩5,000,000 / ¥500,000 / $5,000 / €5,000).",
    ),
    RuleSpec(
        "AMOUNT_SPIKE",
        0.5,
        (PaymentKind.TRANSFER, PaymentKind.DEPOSIT),
        f"At least {SPIKE_RATIO:g}x the account's median payment of the same kind, "
        f"once it has {SPIKE_MIN_HISTORY}+ earlier payments.",
    ),
    RuleSpec(
        "HIGH_VELOCITY",
        0.4,
        (PaymentKind.TRANSFER, PaymentKind.DEPOSIT),
        f"{VELOCITY_THRESHOLD}+ payments by the account within {VELOCITY_WINDOW_SECONDS}s "
        f"(weight 0.6 at {VELOCITY_BURST}+).",
    ),
    RuleSpec(
        "NEW_COUNTERPARTY_LARGE",
        0.3,
        (PaymentKind.TRANSFER,),
        f"First transfer to this recipient, for at least {NEW_COUNTERPARTY_SHARE:.0%} "
        "of the large-amount threshold.",
    ),
)
_WEIGHTS = {rule.code: rule.weight for rule in RULES}

RECOMMENDATIONS: dict[RiskLevel, str] = {
    RiskLevel.HIGH: "Flag for manual review",
    RiskLevel.MEDIUM: "Monitor the account",
    RiskLevel.LOW: "No action",
}


@dataclass(frozen=True)
class Features:
    """What the rules (and later the model) know about one payment."""

    kind: PaymentKind
    amount: int
    currency: str
    prior_count: int  # earlier payments of the same kind and currency by the same account
    prior_median: int | None
    velocity_60s: int  # payments by the account in the last 60 s, this one included
    counterparty_seen: bool | None  # transfers only: has the sender paid this recipient before

    def as_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["kind"] = self.kind.value
        data["amount_log10"] = round(math.log10(self.amount), 4)
        data["ratio_to_median"] = (
            round(self.amount / self.prior_median, 4) if self.prior_median else None
        )
        return data


@dataclass(frozen=True)
class RuleHit:
    code: str
    weight: float
    detail: str


@dataclass(frozen=True)
class Assessment:
    score: float
    level: RiskLevel
    hits: tuple[RuleHit, ...]  # strongest first
    recommendation: str
    model_version: str = MODEL_VERSION


def large_amount_threshold(currency: str) -> int:
    """The LARGE_AMOUNT threshold in minor units."""
    major = LARGE_AMOUNT_MAJOR_UNITS.get(currency, 5_000)
    return major * 10 ** MINOR_UNIT_EXPONENTS.get(currency, 2)


def combine(weights: list[float]) -> float:
    remaining = 1.0
    for weight in weights:
        remaining *= 1.0 - weight
    return round(1.0 - remaining, 4)


def level_for(score: float) -> RiskLevel:
    if score >= HIGH_THRESHOLD:
        return RiskLevel.HIGH
    if score >= MEDIUM_THRESHOLD:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def evaluate(features: Features) -> list[RuleHit]:
    f = features
    money = lambda minor: format_amount(minor, f.currency)  # noqa: E731
    threshold = large_amount_threshold(f.currency)
    hits: list[RuleHit] = []

    if f.amount >= threshold:
        hits.append(
            RuleHit(
                "LARGE_AMOUNT",
                _WEIGHTS["LARGE_AMOUNT"],
                f"Unusual transaction amount: {money(f.amount)} is at or above the "
                f"{money(threshold)} review threshold",
            )
        )

    if (
        f.prior_count >= SPIKE_MIN_HISTORY
        and f.prior_median
        and f.amount >= SPIKE_RATIO * f.prior_median
    ):
        ratio = f.amount / f.prior_median
        hits.append(
            RuleHit(
                "AMOUNT_SPIKE",
                _WEIGHTS["AMOUNT_SPIKE"],
                f"{money(f.amount)} is {ratio:.1f}x this account's median "
                f"{f.kind.value.lower()} ({money(f.prior_median)}, {f.prior_count} earlier)",
            )
        )

    if f.velocity_60s >= VELOCITY_THRESHOLD:
        weight = 0.6 if f.velocity_60s >= VELOCITY_BURST else _WEIGHTS["HIGH_VELOCITY"]
        hits.append(
            RuleHit(
                "HIGH_VELOCITY",
                weight,
                f"Transaction frequency anomaly: {f.velocity_60s} payments from this account "
                f"in {VELOCITY_WINDOW_SECONDS} seconds",
            )
        )

    if (
        f.kind is PaymentKind.TRANSFER
        and f.counterparty_seen is False
        and f.amount >= NEW_COUNTERPARTY_SHARE * threshold
    ):
        hits.append(
            RuleHit(
                "NEW_COUNTERPARTY_LARGE",
                _WEIGHTS["NEW_COUNTERPARTY_LARGE"],
                f"First transfer to this recipient, and a large one ({money(f.amount)})",
            )
        )

    return sorted(hits, key=lambda hit: hit.weight, reverse=True)


def assess(features: Features) -> Assessment:
    hits = evaluate(features)
    score = combine([hit.weight for hit in hits])
    level = level_for(score)
    return Assessment(
        score=score, level=level, hits=tuple(hits), recommendation=RECOMMENDATIONS[level]
    )
