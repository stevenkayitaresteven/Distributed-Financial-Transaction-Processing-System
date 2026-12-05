"""Payment Service: initiates payments and transfers (schema ``payments``).

* Intake (synchronous): validates the request, enforces the Idempotency-Key,
  verifies the accounts with account-service, then writes the payment (PENDING),
  its history and a ``payment.created`` event in one database transaction.
* Outcome (asynchronous): consumes the ledger's
  ``ledger.transaction.posted`` / ``rejected`` and moves the payment along its
  state machine to COMPLETED or DECLINED, emitting ``payment.completed`` /
  ``payment.declined`` for notifications (and, later, risk scoring).
"""

import httpx

from services.payment_service.app import diagnostics
from services.payment_service.app.accounts_client import AccountDirectory
from services.payment_service.app.config import PaymentSettings
from services.payment_service.app.consumer import handle_ledger_event
from services.payment_service.app.models import outbox
from services.payment_service.app.routes import router
from shared.events import streams
from shared.utilities.app_factory import ConsumerSpec, ServiceRuntime, create_service_app
from shared.utilities.config import load_settings

settings = load_settings(PaymentSettings, service_name="payment-service", db_schema="payments")


async def open_account_directory(runtime: ServiceRuntime) -> None:
    client = httpx.AsyncClient(
        timeout=settings.account_service_timeout_seconds,
        trust_env=False,  # internal traffic must never be routed through an HTTP proxy
    )
    runtime.resources["http"] = client
    runtime.resources["accounts"] = AccountDirectory(client, settings.account_service_url)


async def close_account_directory(runtime: ServiceRuntime) -> None:
    await runtime.resources["http"].aclose()


app = create_service_app(
    settings,
    title="Payment Service",
    description="Initiates payments and transfers between accounts.",
    routers=[router, *([diagnostics.router] if settings.diagnostics_enabled else [])],
    consumers=[ConsumerSpec(stream=streams.LEDGER, handler=handle_ledger_event)],
    outbox=outbox,
    on_startup=open_account_directory,
    on_shutdown=close_account_directory,
)
