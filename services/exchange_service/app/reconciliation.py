"""Reconciliation: does the ledger agree with what Binance says it holds?

For every asset, in minor units::

    expected at Binance = ledger wallet balance        (posted)
                        + movements queued for the ledger, not posted yet
                        - withdrawals in flight         (Binance has deducted them;
                                                         the ledger posts them on completion)
    difference          = Binance free + locked - expected

All zero: MATCHED. A difference can be timing (a trade fetched after the
snapshot), so the first one is CHECKING; it becomes MISMATCH only if it is
still there against a *newer* Binance snapshot (live: and newer wallet
history, see ``evidence_time``). A mismatch means something
changed the balance that DFTPS does not mirror (Earn, Convert, a pair not in
BINANCE_SYMBOLS...): it is reported, never absorbed by a silent adjustment.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select

from services.exchange_service.app.audit import ExchangeAudit
from services.exchange_service.app.models import (
    Balance,
    Connection,
    ConnectionStatus,
    Deposit,
    LedgerStatus,
    OpeningStatus,
    ReconciliationRun,
    ReconciliationStatus,
    Trade,
    Withdrawal,
    outbox,
)
from shared.events import streams
from shared.events.contracts import (
    EXCHANGE_RECONCILIATION_CHANGED,
    ExchangeReconciliationChanged,
    build_event,
)
from shared.events.outbox import add_to_outbox
from shared.schemas.ledger_accounts import exchange_wallet_account_id
from shared.schemas.money import decimal_to_minor
from shared.utilities.app_factory import ServiceRuntime

logger = logging.getLogger(__name__)

DEBOUNCE_SECONDS = 1.0
IN_FLIGHT_WITHDRAWAL = frozenset({"PENDING", "UNKNOWN"})


@dataclass(frozen=True)
class AssetLine:
    asset: str
    binance: int  # free + locked, as reported
    ledger: int  # posted
    queued: int  # sent to the ledger, not posted yet
    in_flight: int  # withdrawals deducted at Binance, not completed yet
    difference: int  # binance - (ledger + queued - in_flight)
    status: str  # MATCHED, DIFFERENT, NOT_MIRRORED


def compare(
    *,
    binance: Mapping[str, int],
    ledger: Mapping[str, int],
    queued: Mapping[str, int],
    in_flight: Mapping[str, int],
    unmirrored: Iterable[str] = (),
) -> list[AssetLine]:
    skipped = set(unmirrored)
    lines = []
    for asset in sorted(set(binance) | set(ledger) | set(queued) | set(in_flight) | skipped):
        held = binance.get(asset, 0)
        posted, pending, out = ledger.get(asset, 0), queued.get(asset, 0), in_flight.get(asset, 0)
        difference = held - (posted + pending - out)
        if asset in skipped:
            status = "NOT_MIRRORED"
        else:
            status = "MATCHED" if difference == 0 else "DIFFERENT"
        lines.append(AssetLine(asset, held, posted, pending, out, difference, status))
    return lines


def next_status(
    lines: list[AssetLine],
    *,
    previous_status: ReconciliationStatus | None,
    previous_binance_time: datetime | None,
    binance_time: datetime,
) -> ReconciliationStatus:
    if all(line.status != "DIFFERENT" for line in lines):
        return ReconciliationStatus.MATCHED
    if previous_status is ReconciliationStatus.MISMATCH:
        return ReconciliationStatus.MISMATCH
    if (
        previous_status is ReconciliationStatus.CHECKING
        and previous_binance_time is not None
        and binance_time > previous_binance_time
    ):
        return ReconciliationStatus.MISMATCH  # confirmed by a newer snapshot
    return ReconciliationStatus.CHECKING


def evidence_time(last_sync_at: datetime, last_history_sync_at: datetime | None) -> datetime:
    """How fresh what we know about Binance is.

    Live, a balance moves the moment a deposit is credited, but deposits are only
    seen when the wallet history is read. A difference is confirmed only by a
    newer snapshot *and* newer history, so a deposit that history has not shown
    yet stays CHECKING instead of becoming a false MISMATCH. (The testnet has no
    wallet history: there, the snapshot alone is the evidence.)
    """
    if last_history_sync_at is None:
        return last_sync_at
    return min(last_sync_at, last_history_sync_at)


def _sum_movements(target: defaultdict[str, int], movements: Iterable[Mapping[str, Any]]) -> None:
    for item in movements:
        target[str(item["asset"])] += int(item["amount"])


class Reconciler:
    def __init__(
        self,
        *,
        runtime: ServiceRuntime,
        ledger_url: str,
        http: httpx.AsyncClient,
        connection_id: Any,  # callable returning the current connection ID, or None
        source: str,
        audit: ExchangeAudit | None = None,
    ) -> None:
        self._runtime = runtime
        self._audit = audit if audit is not None else ExchangeAudit()
        self._ledger_url = ledger_url.rstrip("/")
        self._http = http
        self._connection_id = connection_id
        self._source = source
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.last_error: str | None = None
        self.last_run_at: datetime | None = None

    def request(self) -> None:
        self._wake.set()

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="exchange-reconciliation")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task

    async def _loop(self) -> None:
        while True:
            await self._wake.wait()
            await asyncio.sleep(DEBOUNCE_SECONDS)  # a burst of ledger replies: one run
            self._wake.clear()
            try:
                await self.reconcile_once()
                self.last_error = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                logger.warning("reconciliation skipped", extra={"error": self.last_error})

    async def ledger_balances(self, account_ids: list[UUID]) -> dict[UUID, int]:
        balances: dict[UUID, int] = {}
        for start in range(0, len(account_ids), 500):
            chunk = account_ids[start : start + 500]
            response = await self._http.get(
                f"{self._ledger_url}/v1/balances",
                params=[("account_id", str(i)) for i in chunk] + [("limit", "500")],
            )
            response.raise_for_status()
            for item in response.json()["items"]:
                balances[UUID(item["account_id"])] = int(item["balance"])
        return balances

    async def reconcile_once(self) -> ReconciliationRun | None:
        connection_id = self._connection_id()
        if connection_id is None:
            return None
        db = self._runtime.require_db()
        async with db.session_factory() as session:
            connection = await session.get(Connection, connection_id)
            if (
                connection is None
                or connection.status != ConnectionStatus.ACTIVE.value
                or connection.opening_status == OpeningStatus.NOT_TAKEN.value
                or connection.last_sync_at is None
            ):
                return None
            unmirrored = {item["asset"] for item in connection.unmirrored_assets}
            binance: dict[str, int] = {}
            for row in await session.scalars(
                select(Balance).where(Balance.connection_id == connection_id)
            ):
                try:
                    binance[row.asset] = decimal_to_minor(row.free + row.locked, row.asset)
                except ValueError:
                    unmirrored.add(row.asset)

            queued: defaultdict[str, int] = defaultdict(int)
            if connection.opening_status == OpeningStatus.QUEUED.value:
                _sum_movements(queued, connection.opening_movements)
            touched: set[str] = set()
            for model in (Trade, Deposit, Withdrawal):
                for status, movements in await session.execute(
                    select(model.ledger_status, model.movements).where(
                        model.connection_id == connection_id, model.movements.is_not(None)
                    )
                ):
                    touched.update(str(item["asset"]) for item in movements)
                    if status == LedgerStatus.QUEUED.value:
                        _sum_movements(queued, movements)
            in_flight: defaultdict[str, int] = defaultdict(int)
            for coin, amount, fee in await session.execute(
                select(Withdrawal.coin, Withdrawal.amount, Withdrawal.fee).where(
                    Withdrawal.connection_id == connection_id,
                    Withdrawal.ledger_status == LedgerStatus.WAITING.value,
                    Withdrawal.status.in_(IN_FLIGHT_WITHDRAWAL),
                )
            ):
                try:
                    in_flight[coin] += decimal_to_minor(amount + fee, coin)
                except ValueError:
                    unmirrored.add(coin)
            previous = await session.scalar(
                select(ReconciliationRun)
                .where(ReconciliationRun.connection_id == connection_id)
                .order_by(ReconciliationRun.id.desc())
                .limit(1)
            )
            binance_time = evidence_time(connection.last_sync_at, connection.last_history_sync_at)

        assets = sorted(
            set(binance)
            | set(queued)
            | set(in_flight)
            | touched
            | {m["asset"] for m in connection.opening_movements}
        )
        wallet_ids = {exchange_wallet_account_id(connection_id, asset): asset for asset in assets}
        ledger_by_id = await self.ledger_balances(list(wallet_ids))
        ledger = {wallet_ids[account_id]: balance for account_id, balance in ledger_by_id.items()}

        lines = compare(
            binance=binance,
            ledger=ledger,
            queued=queued,
            in_flight=in_flight,
            unmirrored=unmirrored,
        )
        status = next_status(
            lines,
            previous_status=ReconciliationStatus(previous.status) if previous else None,
            previous_binance_time=previous.binance_time if previous else None,
            binance_time=binance_time,
        )
        line_dicts = [asdict(line) for line in lines]
        mismatched = [line.asset for line in lines if line.status == "DIFFERENT"]
        now = datetime.now(UTC)
        self.last_run_at = now

        async with db.session_factory() as session, session.begin():
            if (
                previous is not None
                and previous.status == status.value
                and previous.lines == line_dicts
            ):
                # Same result as last time: count it, do not store it again.
                stored = await session.get(ReconciliationRun, previous.id, with_for_update=True)
                if stored is not None:
                    stored.checks += 1
                    stored.last_checked_at = now
                return stored
            run = ReconciliationRun(
                connection_id=connection_id,
                status=status.value,
                assets_checked=sum(1 for line in lines if line.status != "NOT_MIRRORED"),
                mismatched_assets=mismatched,
                lines=line_dicts,
                binance_time=binance_time,
                checks=1,
                last_checked_at=now,
            )
            session.add(run)
            if previous is None or previous.status != status.value:
                await self._audit.record(
                    "reconciliation",
                    {
                        "connection": str(connection_id),
                        "status": status.value,
                        "was": previous.status if previous is not None else None,
                        "assets_checked": run.assets_checked,
                        "mismatched_assets": mismatched,
                    },
                    using=session,
                )
                await add_to_outbox(
                    session,
                    outbox,
                    streams.EXCHANGE,
                    build_event(
                        EXCHANGE_RECONCILIATION_CHANGED,
                        ExchangeReconciliationChanged(
                            connection_id=connection_id,
                            status=status.value,
                            assets_checked=run.assets_checked,
                            mismatched_assets=mismatched,
                        ),
                        source=self._source,
                    ),
                )
        self._runtime.notify_outbox()
        log = logger.info if status is ReconciliationStatus.MATCHED else logger.warning
        log(
            "exchange reconciliation",
            extra={"status": status.value, "mismatched_assets": mismatched},
        )
        return run
