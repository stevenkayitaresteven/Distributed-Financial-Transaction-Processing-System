"""Risk Engine: scores every payment for fraud risk (schema ``risk``).

Phase 3a (now): a transparent rule engine (large amounts, spikes against the
account's own history, velocity, new counterparties) in *shadow mode*: every
``payment.created`` is scored, explained, recorded and published as
``risk.assessed``, but no payment is ever held or blocked.

Phase 3b: a PyTorch model trained on the recorded features and outcomes,
evaluated against these rules before it may decline anything.
"""

from services.risk_service.app.consumer import handle_payment_event
from services.risk_service.app.models import outbox
from services.risk_service.app.routes import router
from shared.events import streams
from shared.events.consumers import diagnostics_consumers
from shared.utilities.app_factory import ConsumerSpec, create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="risk-service", db_schema="risk")

app = create_service_app(
    settings,
    title="Risk Engine",
    description="Scores payments for fraud risk and explains why (shadow mode).",
    routers=[router],
    consumers=[
        ConsumerSpec(stream=streams.PAYMENTS, handler=handle_payment_event),
        *diagnostics_consumers(settings),
    ],
    outbox=outbox,
)
