"""Apply every service's Alembic migrations, one service at a time.

    DATABASE_URL=postgresql+asyncpg://... python -m shared.utilities.migrate_all

This is what the one-shot ``migrate`` job in docker-compose.yml runs. Each
service still owns its migrations (``services/<name>/migrations``); this only
finds them all (any ``services/*/alembic.ini``) and runs ``upgrade head``.
In production each service would migrate as part of its own deploy.
"""

from __future__ import annotations

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

REPO_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    configs = sorted(REPO_ROOT.glob("services/*/alembic.ini"))
    if not configs:
        print("no services/*/alembic.ini found", file=sys.stderr)
        return 1
    for ini in configs:
        print(f"==> migrating {ini.parent.name}", flush=True)
        command.upgrade(Config(str(ini)), "head")
    print(f"==> {len(configs)} service schemas are up to date", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
