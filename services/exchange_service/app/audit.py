"""The exchange mirror's audit log (``exchange.audit_log``): what changed, as a hash chain.

The same format as the owner's sign-in log and the signer's key-use log
(shared/utilities/audit_chain.py). Changes are written, repeats are not:

================== ==============================================================
``configured``     how this service started: environment, key source, user stream
``key``            the key Binance requests are signed with, and whether it is
                   locked (from the signer): new key, new API key, lock, unlock
``sync_outcome``   the sync's outcome changed (OK, LOCKED, NO_SIGNER, ERROR...)
``mirrored``       a sync brought in new trades, deposits or withdrawals
``connection``     a mirror's status changed (ACTIVE, BLOCKED, ERROR, RETIRED)
``reconciliation`` the balances' check changed (MATCHED, CHECKING, MISMATCH)
================== ==============================================================

The last two are written in the same transaction as the change itself.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any

from shared.utilities.audit_chain import AuditLog, MemoryAuditLog, canonical_detail

logger = logging.getLogger(__name__)

DETAIL_CHARS = 200


def short(text: str) -> str:
    return text if len(text) <= DETAIL_CHARS else text[: DETAIL_CHARS - 1] + "…"


class ExchangeAudit:
    def __init__(self, log: AuditLog | None = None) -> None:
        self.log: AuditLog = log if log is not None else MemoryAuditLog()
        # The last value written for each state (event -> canonical JSON of the
        # compared fields), read back from the log after a restart.
        self._state: dict[str, str] = {}

    async def record(self, event: str, detail: Mapping[str, Any], *, using: Any = None) -> None:
        await self.log.append(event, detail, using=using)

    async def state(
        self, event: str, detail: Mapping[str, Any], *, compare: Sequence[str] | None = None
    ) -> bool:
        """Write ``event`` if its ``compare`` fields (all, by default) changed since
        the last time. Never inside another transaction: the memory of the last
        value would outlive a rollback."""
        fields = list(compare) if compare is not None else list(detail)
        current = canonical_detail({name: detail.get(name) for name in fields})
        if event not in self._state:
            last = await self.log.last(event)
            if last is not None:
                stored = json.loads(last.detail)
                self._state[event] = canonical_detail({name: stored.get(name) for name in fields})
        if self._state.get(event) == current:
            return False
        await self.log.append(event, detail)
        self._state[event] = current
        return True

    async def safely(self, what: str, coroutine: Any) -> None:
        """For writes that must not stop the work they describe (a sync, a start)."""
        try:
            await coroutine
        except Exception:
            logger.exception("could not write the exchange audit log", extra={"entry": what})
