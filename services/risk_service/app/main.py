"""Risk Engine: scores transactions for fraud (schema ``risk``).

Phase 1: infrastructure wiring and a diagnostics consumer on the event bus.
Next:    rule-based checks (velocity, amount limits), then an ML fraud model
         (PyTorch, trained offline) that emits approve / review / decline decisions.
"""

from shared.events.consumers import diagnostics_consumers
from shared.utilities.app_factory import create_service_app
from shared.utilities.config import load_settings

settings = load_settings(service_name="risk-service", db_schema="risk")

app = create_service_app(
    settings,
    title="Risk Engine",
    description="Detects suspicious transactions.",
    consumers=diagnostics_consumers(settings),
)
