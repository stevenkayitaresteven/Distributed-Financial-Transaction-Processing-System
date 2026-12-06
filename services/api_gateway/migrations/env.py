"""Alembic environment for the API Gateway (schema ``auth``: the owner's sign-in)."""

from services.api_gateway.app.auth.models import SCHEMA, metadata
from shared.utilities.migrations import run_migrations

run_migrations(target_metadata=metadata, schema=SCHEMA)
