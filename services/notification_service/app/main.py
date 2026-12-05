"""Notification Service: tells account holders what happened (schema ``notifications``).

Consumes ``payment.completed`` and ``payment.declined`` and records one
notification per affected account: idempotently, so a redelivered event never
notifies anyone twice. Each one is announced as ``notification.sent``.
Delivery is a log line for now; signed webhooks (HMAC) with retries and a
delivery log come in a later phase.
"""

from services.notification_service.app.consumer import handle_payment_event
from services.notification_service.app.models import outbox
from services.notification_service.app.routes import router
from shared.events import streams
from shared.events.consumers import diagnostics_consumers
from shared.utilities.app_factory import ConsumerSpec, create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="notification-service", db_schema="notifications")

app = create_service_app(
    settings,
    title="Notification Service",
    description="Notifies account holders about payments; webhooks in a later phase.",
    routers=[router],
    consumers=[
        ConsumerSpec(stream=streams.PAYMENTS, handler=handle_payment_event),
        *diagnostics_consumers(settings),
    ],
    outbox=outbox,
)
