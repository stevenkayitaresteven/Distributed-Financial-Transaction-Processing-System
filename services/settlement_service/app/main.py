"""Settlement Service: batches ledger postings into settlement records (schema ``settlement``).

Phase 1: infrastructure wiring (Postgres, Redis) and health checks.
Next:    settlement batches built from ledger events, and a reconciliation
         engine that matches internal postings against settlement records and
         flags every break.
"""

from shared.utilities.app_factory import create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="settlement-service", db_schema="settlement")

app = create_service_app(
    settings,
    title="Settlement Service",
    description="Settlement batches and reconciliation.",
)
