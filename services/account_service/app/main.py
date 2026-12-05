"""Account Service: owns financial accounts (schema ``accounts``).

Phase 1: create / read / list accounts.
Next:    balances derived from ledger postings, freeze/close lifecycle.
"""

from services.account_service.app.routes import router
from shared.utilities.app_factory import create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="account-service", db_schema="accounts")

app = create_service_app(
    settings,
    title="Account Service",
    description="Creates and manages financial accounts.",
    routers=[router],
)
