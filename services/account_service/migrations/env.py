"""Alembic environment for the Account Service (schema ``accounts``)."""

from services.account_service.app.models import SCHEMA, Base
from shared.utilities.migrations import run_migrations

run_migrations(target_metadata=Base.metadata, schema=SCHEMA)
