"""Exchange-service API contracts.

Binance amounts are returned as decimal strings ("0.01000000"), exactly as
reported: a JSON number would lose precision in JavaScript. ``*_minor``
fields carry the same amounts as integers in the ledger's units.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, PlainSerializer

T = TypeVar("T")

# "0.01000000" stored as NUMERIC(38, 18) reads back as 0.010000000000000000:
# serialize the plain value ("0.01"), never exponent notation ("1E-8").
Quantity = Annotated[
    Decimal, PlainSerializer(lambda d: format(d.normalize(), "f"), return_type=str)
]


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class ConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    venue: str
    environment: str
    label: str
    status: str
    status_detail: str
    key_fingerprint: str  # sha256 prefix of the API key: identifies it, reveals nothing
    key_permissions: dict[str, Any]
    opening_status: str
    opening_cutoff: datetime | None
    opening_taken_at: datetime | None
    unmirrored_assets: list[dict[str, str]]
    last_sync_at: datetime | None
    last_history_sync_at: datetime | None
    created_at: datetime


class SyncReportRead(BaseModel):
    trigger: str
    outcome: str
    detail: str
    new_trades: int
    new_deposits: int
    new_withdrawals: int
    events_queued: int
    started_at: datetime
    finished_at: datetime | None


class SyncState(BaseModel):
    running: bool
    interval_seconds: float
    next_run_at: datetime | None
    rate_limited_for_seconds: float
    used_weight_1m: int | None
    clock_offset_ms: int
    last: SyncReportRead | None


class UserStreamRead(BaseModel):
    state: str
    connected_since: datetime | None
    events_received: int
    last_event_type: str | None
    last_event_at: datetime | None
    last_error: str | None


class AssetLineRead(BaseModel):
    asset: str
    binance: int
    ledger: int
    queued: int
    in_flight: int
    difference: int
    status: str  # MATCHED, DIFFERENT, NOT_MIRRORED


class ReconciliationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    connection_id: UUID
    status: str  # MATCHED, CHECKING, MISMATCH
    assets_checked: int
    mismatched_assets: list[str]
    lines: list[AssetLineRead]
    binance_time: datetime
    checks: int
    last_checked_at: datetime
    created_at: datetime


class KeyRead(BaseModel):
    """The key that signs: never key material. ``source`` is ``signer`` (dftps-signer,
    sealed with the owner's passphrase) or ``env`` (an HMAC secret in .env)."""

    source: str
    key_type: str | None  # ed25519 or hmac; None until the signer has answered
    fingerprint: str | None  # sha256 prefix of the API key
    locked: bool | None  # the signer's key is sealed until make binance-unlock
    environment: str | None  # the environment the signer's key was made for
    public_key_pem: str | None  # Ed25519: the public key registered on Binance (not secret)


class ExchangeStatus(BaseModel):
    venue: str
    environment: str  # off, testnet, live
    configured: bool  # environment set and a key provided
    config_error: str | None  # the Binance settings in .env were not understood
    read_only_enforced: bool  # live: keys that can trade or withdraw are refused
    rest_url: str | None
    symbols: list[str]
    unknown_symbols: list[str]
    guidance: str  # what to do next, in one sentence
    notice: str | None  # e.g. the regulatory notice for live use from Korea
    key: KeyRead | None  # who signs, and whether the key is locked
    connection: ConnectionRead | None
    sync: SyncState | None
    user_stream: UserStreamRead | None
    reconciliation: ReconciliationRead | None


class BalanceRead(BaseModel):
    asset: str
    free: Quantity
    locked: Quantity
    total: Quantity
    total_minor: int | None  # None: cannot be represented in the ledger's units
    exchange_time: datetime
    ledger_account_id: UUID  # the EXTERNAL ledger account mirroring it
    reconciliation: AssetLineRead | None  # this asset's line in the latest reconciliation


class TradeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    symbol: str
    trade_id: int
    order_id: int
    side: str
    base_asset: str
    quote_asset: str
    price: Quantity
    qty: Quantity
    quote_qty: Quantity
    commission: Quantity
    commission_asset: str
    is_maker: bool
    executed_at: datetime
    ledger_status: str
    reference: str | None
    movements: list[dict[str, Any]] | None
    ledger_detail: str | None
    posted_at: datetime | None


class DepositRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_id: str
    coin: str
    network: str
    amount: Quantity
    status: str
    status_code: int
    tx_id: str
    inserted_at: datetime
    completed_at: datetime | None
    in_opening: bool
    ledger_status: str
    reference: str | None
    movements: list[dict[str, Any]] | None
    ledger_detail: str | None
    posted_at: datetime | None


class WithdrawalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_id: str
    coin: str
    network: str
    amount: Quantity
    fee: Quantity
    status: str
    status_code: int
    tx_id: str
    applied_at: datetime
    completed_at: datetime | None
    in_opening: bool
    ledger_status: str
    reference: str | None
    movements: list[dict[str, Any]] | None
    ledger_detail: str | None
    posted_at: datetime | None


class SyncRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    trigger: str
    outcome: str
    detail: str
    new_trades: int
    new_deposits: int
    new_withdrawals: int
    events_queued: int
    used_weight_1m: int | None
    started_at: datetime
    finished_at: datetime


class Accepted(BaseModel):
    status: str
    detail: str
