"""The sync engine: Binance's REST API, read on a schedule, mirrored into the ledger.

One run:

0. **Signer**: which key signs (the signer may have been unlocked, locked or
   given a new key since the last run). Locked: nothing is sent to Binance;
   the engine checks again every few seconds and syncs once it is unlocked.
1. **Key check** (live): ``apiRestrictions``. A key that can trade, transfer
   or withdraw blocks the connection: nothing is read with it, nothing synced.
2. **Snapshot**: ``/api/v3/account``, every asset free + locked. Changes are
   kept in ``balance_snapshots``.
3. **Opening balance** (first run only): the snapshot becomes the ledger's
   opening balance, and its ``updateTime`` the *cutoff*. Only activity after
   the cutoff is posted, so nothing is counted twice. On live, deposit and
   withdrawal history are read before AND after the snapshot; if anything
   changed in between, the opening is retried at the next run.
4. **History**: new trades per configured symbol (``fromId`` cursors); on live,
   deposits and withdrawals (at most once a minute: Binance weighs them).
5. **Write**: in ONE database transaction, every record, its ledger status and
   the events that post it (transactional outbox). A crash anywhere before
   COMMIT leaves nothing behind; the next run fetches the same records again.

Reconciliation (reconciliation.py) then compares the ledger with the snapshot.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from services.exchange_service.app import activity as act
from services.exchange_service.app.audit import ExchangeAudit, short
from services.exchange_service.app.binance import models as bm
from services.exchange_service.app.binance.client import (
    MAX_PAGE,
    BinanceAuthError,
    BinanceClient,
    BinanceError,
    BinanceRateLimitError,
    SignerError,
    SignerLockedError,
    SignerUnavailableError,
    describe,
)
from services.exchange_service.app.binance.signer import LOCKED, NO_API_KEY
from services.exchange_service.app.config import BinanceEnvironment, ExchangeSettings
from services.exchange_service.app.models import (
    Balance,
    BalanceSnapshot,
    Connection,
    ConnectionStatus,
    Deposit,
    LedgerStatus,
    OpeningStatus,
    SyncCursor,
    SyncRun,
    Trade,
    Withdrawal,
    outbox,
)
from shared.events import streams
from shared.events.contracts import (
    EXCHANGE_CONNECTION_CHANGED,
    ExchangeActivity,
    ExchangeConnectionChanged,
    build_event,
)
from shared.events.outbox import add_to_outbox
from shared.utilities.app_factory import ServiceRuntime

logger = logging.getLogger(__name__)

HISTORY_MAX_WINDOW = timedelta(days=89)  # Binance refuses windows of 90 days or more
TRADE_PAGES_PER_RUN = 10  # a long backlog is caught up over several runs
CLOCK_RESYNC_SECONDS = 600
# updateTime before Binance existed means "never updated": use the fetch time.
EARLIEST_PLAUSIBLE = datetime(2017, 1, 1, tzinfo=UTC)
# Triggers after which wallet history (live: deposits, withdrawals) is read at once.
# Binance sends balanceUpdate for deposits and withdrawals; a (re)subscription or
# an operator's "sync now" may follow one that was missed.
WALLET_TRIGGERS = frozenset(
    {"startup", "api", "rebaseline", "user-stream:subscribed", "user-stream:balanceUpdate"}
)
# Waiting for the signer (locked, not up yet): a local check, so it can be frequent,
# and a sync starts within seconds of make binance-unlock.
SIGNER_POLL_SECONDS = 5.0
WAITING_FOR_SIGNER = frozenset({"LOCKED", "NO_SIGNER"})


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class SyncReport:
    trigger: str
    # OK, BLOCKED, ERROR, RATE_LIMITED; LOCKED (the signer's key is locked),
    # NO_SIGNER (the signer is not running or holds no usable key yet)
    outcome: str = "OK"
    detail: str = ""
    new_trades: int = 0
    new_deposits: int = 0
    new_withdrawals: int = 0
    events_queued: int = 0
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None


@dataclass(frozen=True)
class History:
    deposits: list[bm.Deposit]
    withdrawals: list[bm.Withdrawal]

    def signature(self) -> frozenset[tuple[str, str, str]]:
        """What the opening depends on: which records exist, in which state."""
        return frozenset(
            [("deposit", d.id, d.normalized_status.value) for d in self.deposits]
            + [("withdrawal", w.id, w.normalized_status.value) for w in self.withdrawals]
        )


def _movements_json(activity: ExchangeActivity) -> list[dict[str, Any]]:
    return [m.model_dump(mode="json") for m in activity.movements]


class SyncEngine:
    def __init__(
        self,
        *,
        settings: ExchangeSettings,
        runtime: ServiceRuntime,
        client: BinanceClient,
        on_synced: Callable[[], None] = lambda: None,
        audit: ExchangeAudit | None = None,
    ) -> None:
        self.settings = settings
        self.runtime = runtime
        self.client = client
        self.audit = audit if audit is not None else ExchangeAudit()
        self._on_synced = on_synced
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._reason = "startup"
        # Set by a trigger that can mean a deposit or withdrawal: the next live sync
        # reads wallet history too, instead of waiting for the history interval.
        self._history_requested = True
        self._task: asyncio.Task[None] | None = None
        self._last_started = -1e9

        self.symbols: dict[str, bm.SymbolInfo] = {}
        self.unknown_symbols: list[str] = []
        self.not_before = 0.0  # monotonic time before which Binance must not be called
        self.connection_id: UUID | None = None
        self.last_report: SyncReport | None = None
        self.next_run_at: datetime | None = None
        self.running = False

    @property
    def environment(self) -> BinanceEnvironment:
        return self.settings.binance_environment

    @property
    def live(self) -> bool:
        return self.environment is BinanceEnvironment.LIVE

    def context(self, connection_id: UUID) -> act.ConnectionContext:
        return act.ConnectionContext(
            connection_id=connection_id,
            environment=self.environment.value,
            account_label=self.settings.account_label,
        )

    # -- scheduling ---------------------------------------------------------------------------

    def trigger(self, reason: str) -> None:
        """Ask for a sync soon (debounced: at most one per minimum gap)."""
        self._reason = reason
        if reason in WALLET_TRIGGERS:
            self._history_requested = True
        self._wake.set()

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="binance-sync")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task

    async def _loop(self) -> None:
        interval = self.settings.binance_sync_interval_seconds
        reason = "startup"
        while True:
            wait_s = (
                max(
                    self._last_started + self.settings.binance_min_sync_gap_seconds,
                    self.not_before,
                )
                - time.monotonic()
            )
            if wait_s > 0:
                await asyncio.sleep(wait_s)
            self._wake.clear()  # triggers that arrived while waiting are served by this run
            await self.run_once(reason)
            waiting = (
                self.last_report is not None and self.last_report.outcome in WAITING_FOR_SIGNER
            )
            wait = min(interval, SIGNER_POLL_SECONDS) if waiting else interval
            self.next_run_at = utcnow() + timedelta(seconds=wait)
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=wait)
                reason = self._reason
            except TimeoutError:
                reason = "schedule"

    # -- one run ------------------------------------------------------------------------------

    async def run_once(self, trigger: str) -> SyncReport:
        """Sync now. Never raises: the outcome is in the report (and in ``sync_runs``)."""
        async with self._lock:
            self._last_started = time.monotonic()
            self.running = True
            report = SyncReport(trigger=trigger)
            try:
                await self._sync(report)
            except SignerLockedError:
                report.outcome, report.detail = "LOCKED", LOCKED
            except SignerUnavailableError as exc:
                report.outcome, report.detail = "NO_SIGNER", describe(exc)
            except BinanceRateLimitError as exc:
                self.not_before = time.monotonic() + exc.retry_after
                report.outcome = "RATE_LIMITED"
                report.detail = (
                    f"Binance {'banned this IP' if exc.banned else 'asked us to slow down'}: "
                    f"no request for {exc.retry_after:g}s."
                )
            except BinanceAuthError as exc:
                report.outcome = "ERROR"
                report.detail = f"Binance refused the API key ({exc.message or exc.code}). " + (
                    "Check that the public key (make binance-status) is the one registered on "
                    "Binance for this API key, the key's IP allow-list, and that it is a key for "
                    "this environment."
                    if self.client.key is not None and self.client.key.key_type == "ed25519"
                    else "Check the key, its secret, its IP allow-list and that it is a key for "
                    "this environment."
                )
            except (BinanceError, ValidationError) as exc:
                report.outcome = "ERROR"
                report.detail = describe(exc)
            except Exception as exc:  # the database, a bug: logged, retried at the next run
                logger.exception("exchange sync failed")
                report.outcome = "ERROR"
                report.detail = f"{type(exc).__name__}: {exc}"[:300]
            finally:
                self.running = False
            report.finished_at = utcnow()
            previous = self.last_report
            # While waiting for the signer, the engine checks every few seconds: store
            # the first such run, not one every few seconds.
            if not (
                report.outcome in WAITING_FOR_SIGNER
                and previous is not None
                and (previous.outcome, previous.detail) == (report.outcome, report.detail)
            ):
                await self._record(report)
            await self.audit.safely("sync", self._audit_run(report))
            self.last_report = report
            log = logger.info if report.outcome == "OK" else logger.warning
            log(
                "exchange sync finished",
                extra={
                    "trigger": trigger,
                    "outcome": report.outcome,
                    "detail": report.detail,
                    "new_trades": report.new_trades,
                    "events_queued": report.events_queued,
                },
            )
            if report.outcome == "OK":
                self._on_synced()
            return report

    async def _audit_run(self, report: SyncReport) -> None:
        """Into the audit log: a new key or lock state, a new outcome, new activity."""
        key = self.client.key
        if key is not None:
            await self.audit.state(
                "key",
                {
                    "source": key.source,
                    "key_type": key.key_type,
                    "api_key": key.fingerprint,
                    "environment": key.environment,
                    "locked": key.locked,
                },
            )
        await self.audit.state(
            "sync_outcome",
            {"outcome": report.outcome, "detail": short(report.detail), "trigger": report.trigger},
            compare=["outcome"],
        )
        if report.new_trades or report.new_deposits or report.new_withdrawals:
            await self.audit.record(
                "mirrored",
                {
                    "connection": str(self.connection_id),
                    "trades": report.new_trades,
                    "deposits": report.new_deposits,
                    "withdrawals": report.new_withdrawals,
                },
            )

    async def _sync(self, report: SyncReport) -> None:
        client = self.client
        key = await client.refresh_key()
        if key.locked:
            raise SignerLockedError(LOCKED)
        if key.fingerprint is None:
            raise SignerUnavailableError(NO_API_KEY)
        if key.environment is not None and key.environment != self.environment.value:
            raise SignerError(
                f"The signer's key is for Binance {key.environment}, but "
                f"BINANCE_ENVIRONMENT={self.environment.value}. Make a key for "
                f"{self.environment.value} (make binance-key) or change BINANCE_ENVIRONMENT."
            )
        if client.clock_synced_at is None or time.time() - client.clock_synced_at > (
            CLOCK_RESYNC_SECONDS
        ):
            await client.sync_time()
        connection = await self._ensure_connection()
        self.connection_id = connection.id

        warnings: list[str] = []
        if self.live:
            restrictions = await client.api_restrictions()
            permissions: dict[str, Any] = restrictions.model_dump(mode="json")
            unsafe = restrictions.unsafe_permissions()
            if unsafe:
                detail = (
                    f"This API key can do more than read ({', '.join(unsafe)}). DFTPS only "
                    "accepts read-only keys on live: create one with 'Enable Reading' only. "
                    "Nothing is synced until then."
                )
                await self._update_connection(
                    connection.id, ConnectionStatus.BLOCKED, detail, permissions=permissions
                )
                report.outcome, report.detail = "BLOCKED", detail
                return
            if not restrictions.ip_restrict:
                warnings.append("Restrict this key to your IP address in Binance API management.")
        else:
            permissions = {"environment": "testnet", "note": "testnet keys hold no real funds"}

        if not self.symbols:
            self.symbols = await client.exchange_info(self.settings.symbols)
            self.unknown_symbols = [s for s in self.settings.symbols if s not in self.symbols]
        if self.unknown_symbols:
            warnings.append(
                f"Not listed on Binance {self.environment.value}: "
                f"{', '.join(self.unknown_symbols)}."
            )

        opening_needed = connection.opening_status == OpeningStatus.NOT_TAKEN.value
        history_requested, self._history_requested = self._history_requested, False
        history_due = self.live and (
            opening_needed
            or history_requested
            or connection.last_history_sync_at is None
            or utcnow() - connection.last_history_sync_at
            >= timedelta(seconds=self.settings.binance_history_interval_seconds)
        )
        before = await self._fetch_history(connection) if self.live and opening_needed else None
        snapshot = await client.account()
        snapshot_at = utcnow()
        history = await self._fetch_history(connection) if history_due else None
        if before is not None and history is not None and before.signature() != history.signature():
            report.detail = (
                "Deposits or withdrawals changed while the opening balance was taken; "
                "it is taken again at the next sync."
            )
            return

        if opening_needed:
            cutoff = (
                snapshot.update_time if snapshot.update_time >= EARLIEST_PLAUSIBLE else snapshot_at
            )
        else:
            cutoff = connection.opening_cutoff or snapshot.update_time
        trades = await self._fetch_trades(connection.id, first_run=opening_needed)

        async with self.runtime.require_db().session_factory() as session, session.begin():
            locked = await session.get(Connection, connection.id, with_for_update=True)
            if locked is None or locked.status == ConnectionStatus.RETIRED.value:
                report.detail = "The connection was re-baselined during this sync."
                return
            await self._store_balances(session, locked, snapshot)
            if opening_needed:
                await self._take_opening(session, locked, snapshot, cutoff, snapshot_at, report)
            await self._store_trades(session, locked, trades, cutoff, report)
            if history is not None:
                await self._store_history(session, locked, history, report, opening=opening_needed)
                locked.last_history_sync_at = snapshot_at
            locked.key_permissions = permissions
            locked.last_sync_at = snapshot_at
            await self._set_status(
                session,
                locked,
                ConnectionStatus.ACTIVE,
                " ".join(warnings) or "Mirroring the Spot wallet into the ledger.",
            )
        self.runtime.notify_outbox()

    # -- Binance reads ------------------------------------------------------------------------

    async def _fetch_history(self, connection: Connection) -> History:
        end = utcnow()
        anchor = connection.opening_cutoff or end
        start = max(
            end - HISTORY_MAX_WINDOW,
            anchor - timedelta(days=self.settings.binance_lookback_days),
        )
        deposits = await self._paged(
            lambda offset: self.client.deposit_history(start=start, end=end, offset=offset)
        )
        withdrawals = await self._paged(
            lambda offset: self.client.withdraw_history(start=start, end=end, offset=offset)
        )
        return History(deposits=deposits, withdrawals=withdrawals)

    @staticmethod
    async def _paged(fetch: Callable[[int], Any]) -> list[Any]:
        items: list[Any] = []
        for _ in range(20):  # 20,000 records: far beyond a personal account's 89 days
            page = await fetch(len(items))
            items.extend(page)
            if len(page) < MAX_PAGE:
                break
        return items

    async def _fetch_trades(self, connection_id: UUID, *, first_run: bool) -> dict[str, list]:
        async with self.runtime.require_db().session_factory() as session:
            cursors = {
                row.name: row.value
                for row in await session.scalars(
                    select(SyncCursor).where(SyncCursor.connection_id == connection_id)
                )
            }
        trades: dict[str, list[bm.Trade]] = {}
        for symbol in self.symbols:
            cursor = cursors.get(f"trades:{symbol}")
            if cursor is None and first_run:
                # Before the opening, history is only context: the newest page will do.
                trades[symbol] = await self.client.my_trades(symbol)
                continue
            from_id = 0 if cursor is None else cursor + 1  # a symbol added later: from the start
            collected: list[bm.Trade] = []
            for _ in range(TRADE_PAGES_PER_RUN):
                page = await self.client.my_trades(symbol, from_id=from_id)
                collected.extend(page)
                if len(page) < MAX_PAGE:
                    break
                from_id = max(trade.id for trade in page) + 1
            trades[symbol] = collected
        return trades

    # -- database writes (inside the run's transaction) ---------------------------------------

    async def _ensure_connection(self) -> Connection:
        db = self.runtime.require_db()
        fingerprint = self.client.fingerprint
        if fingerprint is None:
            raise SignerUnavailableError(NO_API_KEY)
        for _attempt in range(2):
            try:
                async with db.session_factory() as session, session.begin():
                    connection = await session.scalar(
                        select(Connection).where(
                            Connection.venue == act.VENUE,
                            Connection.environment == self.environment.value,
                            Connection.key_fingerprint == fingerprint,
                            Connection.status != ConnectionStatus.RETIRED.value,
                        )
                    )
                    created = connection is None
                    if connection is None:
                        await self._retire_replaced(session, fingerprint)
                        connection = Connection(
                            id=uuid4(),
                            venue=act.VENUE,
                            environment=self.environment.value,
                            key_fingerprint=fingerprint,
                            label=self.settings.account_label,
                            status=ConnectionStatus.PENDING.value,
                            status_detail="Waiting for the first sync.",
                            key_permissions={},
                            opening_status=OpeningStatus.NOT_TAKEN.value,
                            opening_movements=[],
                            unmirrored_assets=[],
                        )
                        session.add(connection)
                if created:
                    self.runtime.notify_outbox()  # a replaced mirror was retired
                return connection
            except IntegrityError:
                continue  # another instance created it at the same moment: read it
        raise RuntimeError("could not create the exchange connection")

    async def _retire_replaced(self, session: AsyncSession, fingerprint: str) -> None:
        """A new API key for this environment replaces the previous mirror (one Binance
        account per stack): retire it, as a rebaseline would, so two mirrors of the same
        account are never both counted. The ledger keeps its accounts and history."""
        previous = await session.scalars(
            select(Connection)
            .where(
                Connection.venue == act.VENUE,
                Connection.environment == self.environment.value,
                Connection.key_fingerprint != fingerprint,
                Connection.status != ConnectionStatus.RETIRED.value,
            )
            .with_for_update()
        )
        for connection in previous:
            await self._set_status(
                session,
                connection,
                ConnectionStatus.RETIRED,
                f"Replaced by API key {fingerprint} on {utcnow():%Y-%m-%d %H:%M} "
                "UTC; history kept.",
            )

    async def _update_connection(
        self,
        connection_id: UUID,
        status: ConnectionStatus,
        detail: str,
        *,
        permissions: dict[str, Any] | None = None,
    ) -> None:
        async with self.runtime.require_db().session_factory() as session, session.begin():
            connection = await session.get(Connection, connection_id, with_for_update=True)
            if connection is None or connection.status == ConnectionStatus.RETIRED.value:
                return
            if permissions is not None:
                connection.key_permissions = permissions
            await self._set_status(session, connection, status, detail)
        self.runtime.notify_outbox()

    async def _set_status(
        self, session: AsyncSession, connection: Connection, status: ConnectionStatus, detail: str
    ) -> None:
        """Change the status; a change (not a repeat) is announced on ``dfps.exchange``
        and written to the audit log, in the same transaction."""
        was = connection.status
        changed = was != status.value
        connection.status = status.value
        connection.status_detail = detail[:500]
        if changed:
            await self.audit.record(
                "connection",
                {
                    "connection": str(connection.id),
                    "environment": connection.environment,
                    "status": status.value,
                    "was": was,
                    "detail": short(detail),
                },
                using=session,
            )
            event = build_event(
                EXCHANGE_CONNECTION_CHANGED,
                ExchangeConnectionChanged(
                    connection_id=connection.id,
                    venue=connection.venue,
                    environment=connection.environment,
                    status=status.value,
                    detail=connection.status_detail,
                ),
                source=self.settings.service_name,
            )
            await add_to_outbox(session, outbox, streams.EXCHANGE, event)

    async def _store_balances(
        self, session: AsyncSession, connection: Connection, snapshot: bm.AccountSnapshot
    ) -> None:
        existing = {
            row.asset: row
            for row in await session.scalars(
                select(Balance).where(Balance.connection_id == connection.id)
            )
        }
        reported = {balance.asset: balance for balance in snapshot.balances}
        zero = Decimal(0)
        for asset in sorted(set(existing) | set(reported)):
            free = reported[asset].free if asset in reported else zero
            locked = reported[asset].locked if asset in reported else zero
            row = existing.get(asset)
            if row is None:
                if free == zero and locked == zero:
                    continue
                session.add(
                    Balance(
                        connection_id=connection.id,
                        asset=asset,
                        free=free,
                        locked=locked,
                        exchange_time=snapshot.update_time,
                    )
                )
            elif row.free == free and row.locked == locked:
                continue
            else:
                row.free, row.locked, row.exchange_time = free, locked, snapshot.update_time
            session.add(
                BalanceSnapshot(
                    connection_id=connection.id,
                    asset=asset,
                    free=free,
                    locked=locked,
                    exchange_time=snapshot.update_time,
                )
            )

    async def _take_opening(
        self,
        session: AsyncSession,
        connection: Connection,
        snapshot: bm.AccountSnapshot,
        cutoff: datetime,
        taken_at: datetime,
        report: SyncReport,
    ) -> None:
        totals = {balance.asset: balance.total for balance in snapshot.balances}
        activity, unmirrored = act.opening_activity(self.context(connection.id), totals, cutoff)
        connection.opening_cutoff = cutoff
        connection.opening_taken_at = taken_at
        connection.unmirrored_assets = [{"asset": u.asset, "reason": u.reason} for u in unmirrored]
        if activity is None:
            connection.opening_status = OpeningStatus.EMPTY.value
            return
        await self._queue_event(session, activity, report)
        connection.opening_movements = _movements_json(activity)
        connection.opening_status = OpeningStatus.QUEUED.value

    async def _store_trades(
        self,
        session: AsyncSession,
        connection: Connection,
        trades: dict[str, list[bm.Trade]],
        cutoff: datetime,
        report: SyncReport,
    ) -> None:
        ctx = self.context(connection.id)
        for symbol, items in trades.items():
            if not items:
                continue
            info = self.symbols[symbol]
            known = {
                (trade_id, side)
                for trade_id, side in await session.execute(
                    select(Trade.trade_id, Trade.side).where(
                        Trade.connection_id == connection.id,
                        Trade.symbol == symbol,
                        Trade.trade_id.in_({t.id for t in items}),
                    )
                )
            }
            for fill in sorted(items, key=lambda t: (t.time, t.id)):
                side = "BUY" if fill.is_buyer else "SELL"
                if (fill.id, side) in known:
                    continue
                known.add((fill.id, side))
                row = Trade(
                    connection_id=connection.id,
                    symbol=symbol,
                    trade_id=fill.id,
                    order_id=fill.order_id,
                    side=side,
                    base_asset=info.base_asset,
                    quote_asset=info.quote_asset,
                    price=fill.price,
                    qty=fill.qty,
                    quote_qty=fill.quote_qty,
                    commission=fill.commission,
                    commission_asset=fill.commission_asset,
                    is_maker=fill.is_maker,
                    executed_at=fill.time,
                    ledger_status=LedgerStatus.IN_OPENING.value,
                )
                session.add(row)
                report.new_trades += 1
                if fill.time <= cutoff:
                    continue  # already in the opening balance
                await self._queue(
                    session,
                    row,
                    lambda fill=fill, side=side, symbol=symbol, info=info: act.trade_activity(
                        ctx,
                        symbol=symbol,
                        trade_id=fill.id,
                        side=side,
                        base_asset=info.base_asset,
                        quote_asset=info.quote_asset,
                        qty=fill.qty,
                        quote_qty=fill.quote_qty,
                        commission=fill.commission,
                        commission_asset=fill.commission_asset,
                        executed_at=fill.time,
                    ),
                    report,
                )
            await self._set_cursor(
                session, connection.id, f"trades:{symbol}", max(t.id for t in items)
            )

    async def _store_history(
        self,
        session: AsyncSession,
        connection: Connection,
        history: History,
        report: SyncReport,
        *,
        opening: bool,
    ) -> None:
        """Deposits and withdrawals. ``opening``: this run takes the opening balance."""
        ctx = self.context(connection.id)
        now = utcnow()

        deposits = await _existing(
            session, Deposit, connection.id, (d.id for d in history.deposits)
        )
        for item in history.deposits:
            status = item.normalized_status
            row = deposits.get(item.id)
            credited_at = item.complete_time or item.insert_time
            if row is None:
                credited = status is bm.DepositStatus.CREDITED
                row = Deposit(
                    connection_id=connection.id,
                    external_id=item.id,
                    coin=item.coin,
                    network=item.network,
                    amount=item.amount,
                    status_code=item.status,
                    status=status.value,
                    tx_id=item.tx_id[:160],
                    inserted_at=item.insert_time,
                    completed_at=item.complete_time,
                    in_opening=opening and credited,
                    ledger_status=(
                        LedgerStatus.IN_OPENING.value
                        if opening and credited
                        else LedgerStatus.NO_EFFECT.value
                        if status is bm.DepositStatus.REJECTED
                        else LedgerStatus.WAITING.value
                    ),
                )
                session.add(row)
                report.new_deposits += 1
            else:
                row.status_code, row.status = item.status, status.value
                row.completed_at, row.tx_id = item.complete_time, item.tx_id[:160]
            if row.ledger_status != LedgerStatus.WAITING.value:
                continue
            if status is bm.DepositStatus.CREDITED:
                await self._queue(
                    session,
                    row,
                    lambda item=item, credited_at=credited_at: act.deposit_activity(
                        ctx,
                        external_id=item.id,
                        coin=item.coin,
                        network=item.network,
                        amount=item.amount,
                        credited_at=credited_at,
                    ),
                    report,
                )
            elif status is bm.DepositStatus.REJECTED:
                row.ledger_status = LedgerStatus.NO_EFFECT.value

        withdrawals = await _existing(
            session, Withdrawal, connection.id, (w.id for w in history.withdrawals)
        )
        for item in history.withdrawals:
            status = item.normalized_status
            returned = status in bm.RETURNED_WITHDRAWAL
            row = withdrawals.get(item.id)
            if row is None:
                row = Withdrawal(
                    connection_id=connection.id,
                    external_id=item.id,
                    coin=item.coin,
                    network=item.network,
                    amount=item.amount,
                    fee=item.transaction_fee,
                    status_code=item.status,
                    status=status.value,
                    tx_id=item.tx_id[:160],
                    applied_at=item.apply_time,
                    completed_at=item.complete_time,
                    # Seen at the opening: its deduction is already in the snapshot.
                    in_opening=opening,
                    ledger_status=(
                        LedgerStatus.NO_EFFECT.value
                        if returned
                        else LedgerStatus.IN_OPENING.value
                        if opening
                        else LedgerStatus.WAITING.value
                    ),
                )
                session.add(row)
                report.new_withdrawals += 1
            else:
                row.status_code, row.status = item.status, status.value
                row.completed_at, row.tx_id = item.complete_time, item.tx_id[:160]

            if row.ledger_status == LedgerStatus.WAITING.value:
                if status is bm.WithdrawalStatus.COMPLETED:
                    await self._queue(
                        session,
                        row,
                        lambda item=item: act.withdrawal_activity(
                            ctx,
                            external_id=item.id,
                            coin=item.coin,
                            network=item.network,
                            amount=item.amount,
                            fee=item.transaction_fee,
                            completed_at=item.complete_time or item.apply_time,
                        ),
                        report,
                    )
                elif returned:
                    row.ledger_status = LedgerStatus.NO_EFFECT.value
            elif row.ledger_status == LedgerStatus.IN_OPENING.value and returned:
                # Deducted in the opening balance, then it failed: the funds came back.
                await self._queue(
                    session,
                    row,
                    lambda item=item, status=status: act.withdrawal_return_activity(
                        ctx,
                        external_id=item.id,
                        coin=item.coin,
                        amount=item.amount,
                        fee=item.transaction_fee,
                        status=status.value,
                        returned_at=item.complete_time or now,
                    ),
                    report,
                )

    async def _queue(
        self,
        session: AsyncSession,
        row: Trade | Deposit | Withdrawal,
        build: Callable[[], ExchangeActivity],
        report: SyncReport,
    ) -> None:
        """Build the record's activity and queue it for the ledger, or flag it."""
        try:
            activity = build()
        except ValueError as exc:  # unrepresentable amount, unsupported asset code
            row.ledger_status = LedgerStatus.UNREPRESENTABLE.value
            row.ledger_detail = str(exc)[:300]
            return
        await self._queue_event(session, activity, report)
        row.reference = activity.reference
        row.movements = _movements_json(activity)
        row.ledger_status = LedgerStatus.QUEUED.value
        row.ledger_detail = None

    async def _queue_event(
        self, session: AsyncSession, activity: ExchangeActivity, report: SyncReport
    ) -> None:
        event = build_event(
            act.EVENT_TYPES[activity.kind], activity, source=self.settings.service_name
        )
        await add_to_outbox(session, outbox, streams.EXCHANGE, event)
        report.events_queued += 1

    @staticmethod
    async def _set_cursor(
        session: AsyncSession, connection_id: UUID, name: str, value: int
    ) -> None:
        cursor = await session.get(SyncCursor, (connection_id, name))
        if cursor is None:
            session.add(SyncCursor(connection_id=connection_id, name=name, value=value))
        elif value > cursor.value:
            cursor.value = value

    async def _record(self, report: SyncReport) -> None:
        """Store the run; an error moves the connection to ERROR (until a run succeeds)."""
        if self.connection_id is None:
            return
        try:
            async with self.runtime.require_db().session_factory() as session, session.begin():
                session.add(
                    SyncRun(
                        connection_id=self.connection_id,
                        trigger=report.trigger[:64],
                        outcome=report.outcome,
                        detail=report.detail[:500],
                        new_trades=report.new_trades,
                        new_deposits=report.new_deposits,
                        new_withdrawals=report.new_withdrawals,
                        events_queued=report.events_queued,
                        used_weight_1m=self.client.used_weight_1m,
                        started_at=report.started_at,
                        finished_at=report.finished_at or utcnow(),
                    )
                )
                if report.outcome == "ERROR":
                    connection = await session.get(
                        Connection, self.connection_id, with_for_update=True
                    )
                    if connection is not None and connection.status not in (
                        ConnectionStatus.RETIRED.value,
                        ConnectionStatus.BLOCKED.value,
                    ):
                        await self._set_status(
                            session, connection, ConnectionStatus.ERROR, report.detail
                        )
            self.runtime.notify_outbox()
        except Exception:
            logger.exception("could not record the sync run")

    # -- re-baseline ----------------------------------------------------------------------------

    async def rebaseline(self) -> UUID | None:
        """Retire the current connection; the next sync starts a new one with a new opening.

        For when Binance's own history no longer matches the books, e.g. after
        the testnet's periodic reset. The ledger keeps the old accounts and
        their postings: nothing is deleted.
        """
        async with self._lock:
            async with self.runtime.require_db().session_factory() as session, session.begin():
                connection = await session.scalar(
                    select(Connection)
                    .where(
                        Connection.venue == act.VENUE,
                        Connection.environment == self.environment.value,
                        Connection.key_fingerprint == self.client.fingerprint,
                        Connection.status != ConnectionStatus.RETIRED.value,
                    )
                    .with_for_update()
                )
                if connection is None:
                    return None
                await self._set_status(
                    session,
                    connection,
                    ConnectionStatus.RETIRED,
                    f"Re-baselined on {utcnow():%Y-%m-%d %H:%M} UTC; history kept.",
                )
            self.connection_id = None
        self.runtime.notify_outbox()
        self.trigger("rebaseline")
        return connection.id


async def _existing(
    session: AsyncSession,
    model: type[Deposit] | type[Withdrawal],
    connection_id: UUID,
    external_ids: Iterable[str],
) -> dict[str, Any]:
    ids = list(external_ids)
    if not ids:
        return {}
    rows = await session.scalars(
        select(model).where(model.connection_id == connection_id, model.external_id.in_(ids))
    )
    return {row.external_id: row for row in rows}
