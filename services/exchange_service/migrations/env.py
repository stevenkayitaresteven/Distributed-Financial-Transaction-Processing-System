"""Alembic environment for the Exchange Service (schema ``exchange``)."""

from services.exchange_service.app.models import SCHEMA, Base
from shared.utilities.migrations import run_migrations

run_migrations(target_metadata=Base.metadata, schema=SCHEMA)
