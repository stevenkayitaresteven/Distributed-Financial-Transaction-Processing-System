"""Alembic environment for the Notification Service (schema ``notifications``)."""

from services.notification_service.app.models import SCHEMA, Base
from shared.utilities.migrations import run_migrations

run_migrations(target_metadata=Base.metadata, schema=SCHEMA)
