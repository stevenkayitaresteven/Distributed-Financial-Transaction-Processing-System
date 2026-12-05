"""Ledger Service: the double-entry book of record (schema ``ledger``).

Phase 1: infrastructure wiring and a diagnostics consumer on the event bus.
Next:    immutable journal entries, where every transfer posts a debit and a
         credit that sum to zero, written in one atomic database transaction.
         Account balances are derived from these postings.
"""

from shared.events.consumers import diagnostics_consumers
from shared.utilities.app_factory import create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="ledger-service", db_schema="ledger")

app = create_service_app(
    settings,
    title="Ledger Service",
    description="Double-entry ledger: the immutable record of every financial operation.",
    consumers=diagnostics_consumers(settings),
)
