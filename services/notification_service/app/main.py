"""Notification Service: tells the outside world what happened (schema ``notifications``).

Phase 1: infrastructure wiring and a diagnostics consumer on the event bus.
Next:    signed webhooks (HMAC) with retries and a delivery log, driven by
         payment and ledger events.
"""

from shared.events.consumers import diagnostics_consumers
from shared.utilities.app_factory import create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="notification-service", db_schema="notifications")

app = create_service_app(
    settings,
    title="Notification Service",
    description="Delivers webhooks and notifications for financial events.",
    consumers=diagnostics_consumers(settings),
)
