"""Names of the Redis Streams used as topics.

Keep every stream name here, so producers and consumers can never disagree on a
string. Business streams (payments, ledger, risk, settlement) are added with
the phases that produce them.

Each business stream has exactly one producer, which writes to it only through
its transactional outbox (see ``shared/events/outbox.py``).
"""

from __future__ import annotations

from typing import Final

PREFIX: Final = "dfps"

# Infrastructure diagnostics: proves fan-out from one producer to many groups.
DIAGNOSTICS: Final = f"{PREFIX}.diagnostics"

# Business streams (Phase 2), named after their producer.
ACCOUNTS: Final = f"{PREFIX}.accounts"  # account-service: account.opened
PAYMENTS: Final = f"{PREFIX}.payments"  # payment-service: payment.created / completed / declined
LEDGER: Final = f"{PREFIX}.ledger"  # ledger-service: ledger.transaction.posted / rejected
RISK: Final = f"{PREFIX}.risk"  # risk-service: risk.assessed
NOTIFICATIONS: Final = f"{PREFIX}.notifications"  # notification-service: notification.sent
# Phase 4: what happened at an external exchange (Binance): exchange-service.
EXCHANGE: Final = f"{PREFIX}.exchange"

# Every business stream, in the order money flows through them (dashboards, event log).
BUSINESS: Final = (ACCOUNTS, PAYMENTS, RISK, LEDGER, NOTIFICATIONS, EXCHANGE)

# The single service allowed to write to each stream.
PRODUCERS: Final[dict[str, str]] = {
    ACCOUNTS: "account-service",
    PAYMENTS: "payment-service",
    RISK: "risk-service",
    LEDGER: "ledger-service",
    NOTIFICATIONS: "notification-service",
    EXCHANGE: "exchange-service",
    DIAGNOSTICS: "payment-service",
}


def dead_letter(stream: str) -> str:
    """Where messages go that can never be processed (e.g. malformed JSON)."""
    return f"{stream}.dead-letter"
