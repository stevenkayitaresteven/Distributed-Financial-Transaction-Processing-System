"""The owner's API token, for the scripts and tests that call the gateway.

DFTPS answers only its owner. ``make owner`` writes an API token to
``.dftps/api-token`` (readable by this computer's user only); scripts send it
as ``Authorization: Bearer``. ``DFTPS_API_TOKEN`` overrides the file.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TOKEN_FILE = Path(os.environ.get("DFTPS_API_TOKEN_FILE", REPO_ROOT / ".dftps" / "api-token"))
MISSING = "No API token for DFTPS. Create the owner first: make owner (it writes .dftps/api-token)."


def api_token() -> str | None:
    if token := os.environ.get("DFTPS_API_TOKEN", "").strip():
        return token
    try:
        return TOKEN_FILE.read_text().strip() or None
    except FileNotFoundError:
        return None


def auth_headers() -> dict[str, str]:
    token = api_token()
    return {"Authorization": f"Bearer {token}"} if token else {}
