"""Alembic environment for the Payment Service (schema ``payments``)."""

from services.payment_service.app.models import SCHEMA, Base
from shared.utilities.migrations import run_migrations

run_migrations(target_metadata=Base.metadata, schema=SCHEMA)
