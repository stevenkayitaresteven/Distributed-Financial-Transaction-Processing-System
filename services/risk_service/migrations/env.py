"""Alembic environment for the Risk Engine (schema ``risk``)."""

from services.risk_service.app.models import SCHEMA, Base
from shared.utilities.migrations import run_migrations

run_migrations(target_metadata=Base.metadata, schema=SCHEMA)
