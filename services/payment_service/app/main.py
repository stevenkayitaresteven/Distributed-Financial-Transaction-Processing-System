"""Payment Service: initiates payments and transfers (schema ``payments``).

Phase 1: infrastructure wiring (Postgres, Redis) and the event-bus diagnostics producer.
Next:    transfers with idempotency keys, a transaction state machine
         (PENDING -> AUTHORIZED -> COMPLETED | DECLINED | FAILED) and a
         transactional outbox that publishes payment events to Redis Streams.
"""

from services.payment_service.app import diagnostics
from shared.utilities.app_factory import create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="payment-service", db_schema="payments")

app = create_service_app(
    settings,
    title="Payment Service",
    description="Initiates payments and transfers between accounts.",
    routers=[diagnostics.router] if settings.diagnostics_enabled else [],
)
