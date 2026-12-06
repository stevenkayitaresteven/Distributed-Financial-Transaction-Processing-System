"""Exchange Service: mirrors a Binance Spot account into the ledger (schema ``exchange``).

Binance is DFTPS's first external financial infrastructure. This service is
the only one that talks to Binance, and it only reads. It does not hold the
key: dftps-signer (``signer/``) does, and signs only these reads for it
(an HMAC secret in ``.env`` is still accepted as a fallback):

* a **sync engine** reads balances, trades and (live) deposits/withdrawals over
  REST, keeps them as evidence and sends each change to the ledger as an
  ``exchange.*`` event (transactional outbox);
* the **user data stream** (WebSocket API) rings a doorbell when the account
  changes, so a sync runs within seconds instead of at the next interval;
* **reconciliation** compares the ledger's mirrored balances with Binance's.

``BINANCE_ENVIRONMENT=off`` (the default) runs the service with Binance
disabled; ``testnet`` uses the Spot Testnet; ``live`` accepts read-only keys
only, checked before every sync.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from services.exchange_service.app.audit import ExchangeAudit
from services.exchange_service.app.binance.client import BinanceClient
from services.exchange_service.app.binance.signer import HmacSigner, Signer, SocketSigner
from services.exchange_service.app.binance.user_stream import UserDataStream
from services.exchange_service.app.config import ONE_SETTING_PER_LINE, ExchangeSettings
from services.exchange_service.app.consumer import handle_ledger_event
from services.exchange_service.app.models import audit_log, outbox
from services.exchange_service.app.reconciliation import Reconciler
from services.exchange_service.app.routes import router
from services.exchange_service.app.sync import SyncEngine
from shared.events import streams
from shared.utilities.app_factory import ConsumerSpec, ServiceRuntime, create_service_app
from shared.utilities.audit_chain import PgAuditLog
from shared.utilities.config import load_settings

logger = logging.getLogger(__name__)

settings = load_settings(ExchangeSettings, service_name="exchange-service", db_schema="exchange")


async def on_startup(runtime: ServiceRuntime) -> None:
    http = httpx.AsyncClient(
        timeout=httpx.Timeout(5.0, connect=2.0),
        trust_env=False,  # internal traffic (to the ledger) never goes through a proxy
    )
    runtime.resources["http"] = http
    audit: ExchangeAudit | None = None
    if runtime.db is not None:
        audit = ExchangeAudit(PgAuditLog(runtime.db.engine, audit_log))
        runtime.resources["audit"] = audit
        await audit.safely(
            "configured",
            audit.state(
                "configured",
                {
                    "environment": None
                    if settings.binance_config_error
                    else settings.binance_environment.value,
                    "key_source": settings.key_source,
                    "user_stream": settings.binance_user_stream_enabled,
                },
            ),
        )
    if settings.binance_config_error:
        logger.warning(
            settings.binance_config_error,
            extra={"expected_in_env": ONE_SETTING_PER_LINE.splitlines()},
        )
        return
    if not settings.enabled:
        logger.info("Binance integration is off (BINANCE_ENVIRONMENT=off)")
        return
    if settings.key_source is None:
        logger.warning(
            "BINANCE_ENVIRONMENT is set but there is no key: run make binance-key "
            "(or set BINANCE_API_KEY and BINANCE_API_SECRET in .env); nothing is synced"
        )
        return
    if runtime.db is None:
        logger.warning("DATABASE_URL is not configured: Binance sync is disabled")
        return

    signer: Signer
    if settings.key_source == "env":
        signer = HmacSigner(
            settings.binance_api_key.get_secret_value(),
            settings.binance_api_secret.get_secret_value(),
        )
        if settings.binance_signer_socket:
            logger.warning(
                "BINANCE_API_SECRET is set in .env, so it is used and the signer is not. "
                "Move the key into the signer (make binance-key-import, or make binance-key "
                "for a new Ed25519 key), then delete BINANCE_API_SECRET from .env"
            )
    else:
        signer = SocketSigner(settings.binance_signer_socket)
    client = BinanceClient(
        signer=signer,
        rest_url=settings.rest_url,
        recv_window_ms=settings.binance_recv_window_ms,
    )
    engine: SyncEngine | None = None
    reconciler = Reconciler(
        runtime=runtime,
        ledger_url=settings.ledger_service_url,
        http=http,
        connection_id=lambda: engine.connection_id if engine is not None else None,
        source=settings.service_name,
        audit=audit,
    )
    engine = SyncEngine(
        settings=settings,
        runtime=runtime,
        client=client,
        on_synced=reconciler.request,
        audit=audit,
    )
    runtime.resources.update(binance=client, sync=engine, reconciler=reconciler)
    reconciler.start()
    engine.start()
    if settings.binance_user_stream_enabled:
        stream = UserDataStream(
            ws_url=settings.ws_api_url,
            signer=signer,
            on_event=engine.trigger,
            timestamp_ms=client.timestamp_ms,
        )
        runtime.resources["user_stream"] = stream
        stream.start()
    logger.info(
        "Binance sync started",
        extra={
            "environment": settings.binance_environment.value,
            "rest_url": settings.rest_url,
            "symbols": settings.symbols,
            "key_source": signer.source,
        },
    )


async def on_shutdown(runtime: ServiceRuntime) -> None:
    for name in ("user_stream", "sync", "reconciler"):
        if (component := runtime.resources.get(name)) is not None:
            await component.stop()
    if (client := runtime.resources.get("binance")) is not None:
        await client.aclose()
    await runtime.resources["http"].aclose()


def binance_check(runtime: ServiceRuntime) -> Any:
    """Reports the Binance connection without ever failing readiness: Binance being
    down (or switched off) must not take this service's own API down with it."""

    async def check() -> dict[str, Any]:
        engine = runtime.resources.get("sync")
        if engine is None:
            return {
                "environment": settings.binance_environment.value,
                "syncing": False,
                "configured": settings.enabled and settings.key_source is not None,
            }
        last = engine.last_report
        stream = runtime.resources.get("user_stream")
        key = engine.client.key
        return {
            "environment": settings.binance_environment.value,
            "syncing": True,
            "key_source": settings.key_source,
            "key_locked": key.locked if key is not None else None,
            "last_outcome": last.outcome if last else None,
            "last_sync_at": last.finished_at.isoformat() if last and last.finished_at else None,
            "user_stream": stream.state if stream is not None else "disabled",
        }

    return check


app = create_service_app(
    settings,
    title="Exchange Service",
    description=(
        "Mirrors a Binance Spot account (testnet by default; live with read-only keys only) "
        "into the double-entry ledger, and reconciles the two."
    ),
    routers=[router],
    consumers=[ConsumerSpec(stream=streams.LEDGER, handler=handle_ledger_event)],
    outbox=outbox,
    extra_checks={"binance": binance_check},
    on_startup=on_startup,
    on_shutdown=on_shutdown,
)
