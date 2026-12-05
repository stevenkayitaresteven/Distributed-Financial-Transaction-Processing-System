"""Account Service: owns financial accounts (schema ``accounts``).

Creates, reads, lists, freezes and unfreezes accounts. Every new account is
announced as ``account.opened`` through the transactional outbox, so the
ledger opens a matching ledger account. Balances live in the ledger-service.
"""

from services.account_service.app.models import outbox
from services.account_service.app.routes import router
from shared.utilities.app_factory import create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="account-service", db_schema="accounts")

app = create_service_app(
    settings,
    title="Account Service",
    description="Creates and manages financial accounts.",
    routers=[router],
    outbox=outbox,
)
