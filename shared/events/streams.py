"""Names of the Redis Streams used as topics.

Keep every stream name here, so producers and consumers can never disagree on a
string. Business streams (payments, ledger, risk, settlement) are added with
the phases that produce them.
"""

from __future__ import annotations

from typing import Final

PREFIX: Final = "dfps"

# Infrastructure diagnostics: proves fan-out from one producer to many groups.
DIAGNOSTICS: Final = f"{PREFIX}.diagnostics"


def dead_letter(stream: str) -> str:
    """Where messages go that can never be processed (e.g. malformed JSON)."""
    return f"{stream}.dead-letter"
