"""Alembic environment for the Ledger Service (schema ``ledger``)."""

from services.ledger_service.app.models import SCHEMA, Base
from shared.utilities.migrations import run_migrations

run_migrations(target_metadata=Base.metadata, schema=SCHEMA)
