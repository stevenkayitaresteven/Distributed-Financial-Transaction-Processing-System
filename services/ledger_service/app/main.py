"""Ledger Service: the double-entry book of record (schema ``ledger``).

Consumes ``payment.created``: authorizes the payment (funds check under row
locks), then writes the debit, the credit and the reply event in ONE database
transaction. Account balances are derived from these postings, never stored
as a mutable number. Also consumes ``account.opened`` to open ledger accounts,
and (Phase 4) exchange activity, which it mirrors into EXTERNAL accounts.

HTTP API is read-only: balances, statements, transactions, trial balance.
"""

from services.ledger_service.app.consumer import (
    handle_account_event,
    handle_exchange_event,
    handle_payment_event,
)
from services.ledger_service.app.models import outbox
from services.ledger_service.app.routes import balances_router, ledger_router
from shared.events import streams
from shared.events.consumers import diagnostics_consumers
from shared.utilities.app_factory import ConsumerSpec, create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="ledger-service", db_schema="ledger")

app = create_service_app(
    settings,
    title="Ledger Service",
    description="Double-entry ledger: the immutable record of every financial operation.",
    routers=[balances_router, ledger_router],
    consumers=[
        ConsumerSpec(stream=streams.PAYMENTS, handler=handle_payment_event),
        ConsumerSpec(stream=streams.ACCOUNTS, handler=handle_account_event),
        ConsumerSpec(stream=streams.EXCHANGE, handler=handle_exchange_event),
        *diagnostics_consumers(settings),
    ],
    outbox=outbox,
)
