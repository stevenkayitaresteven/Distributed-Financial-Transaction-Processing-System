"""Exchange-service settings: which Binance, which key, how often.

The key and secret are read from the environment (``.env``, never committed)
and held as ``SecretStr``: they do not appear in logs, reprs or API answers.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, SecretStr, field_validator

from shared.utilities.config import ServiceSettings


class BinanceEnvironment(StrEnum):
    OFF = "off"  # no Binance at all: the service runs, reports "not configured"
    TESTNET = "testnet"  # https://testnet.binance.vision: play money, any key permissions
    LIVE = "live"  # the real account: READ-ONLY keys only, enforced at every sync


DEFAULT_URLS: dict[BinanceEnvironment, tuple[str, str]] = {
    BinanceEnvironment.TESTNET: (
        "https://testnet.binance.vision",
        "wss://ws-api.testnet.binance.vision/ws-api/v3",
    ),
    BinanceEnvironment.LIVE: (
        "https://api.binance.com",
        "wss://ws-api.binance.com:443/ws-api/v3",
    ),
}


class ExchangeSettings(ServiceSettings):
    binance_environment: BinanceEnvironment = BinanceEnvironment.OFF
    binance_api_key: SecretStr = SecretStr("")
    binance_api_secret: SecretStr = SecretStr("")
    # Overrides, e.g. the fake Binance used by tests and CI.
    binance_rest_url: str | None = None
    binance_ws_api_url: str | None = None
    # Spot pairs whose trades are mirrored. Trades on other pairs are not
    # fetched, so reconciliation would report the assets they touch.
    binance_symbols: str = "BTCUSDT,ETHUSDT,BNBUSDT"
    binance_sync_interval_seconds: float = Field(default=60.0, ge=5.0)
    # Fastest the user stream or POST /sync may trigger a sync.
    binance_min_sync_gap_seconds: float = Field(default=5.0, ge=1.0)
    # Deposit and withdrawal history (live only) is fetched this far back,
    # at most once a minute: Binance weighs withdrawal history heavily.
    binance_lookback_days: int = Field(default=30, ge=1, le=89)
    binance_history_interval_seconds: float = Field(default=60.0, ge=30.0)
    binance_recv_window_ms: int = Field(default=5000, ge=1000, le=60000)
    binance_user_stream_enabled: bool = True

    # Reconciliation reads the mirrored balances from the ledger.
    ledger_service_url: str = "http://localhost:8003"

    @field_validator("binance_environment", mode="before")
    @classmethod
    def _lower(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @property
    def enabled(self) -> bool:
        return self.binance_environment is not BinanceEnvironment.OFF

    @property
    def has_credentials(self) -> bool:
        return bool(
            self.binance_api_key.get_secret_value() and self.binance_api_secret.get_secret_value()
        )

    @property
    def symbols(self) -> list[str]:
        seen: dict[str, None] = {}
        for raw in self.binance_symbols.split(","):
            if symbol := raw.strip().upper():
                seen[symbol] = None
        return list(seen)

    @property
    def rest_url(self) -> str:
        if self.binance_rest_url:
            return self.binance_rest_url.rstrip("/")
        return DEFAULT_URLS[self.binance_environment][0]

    @property
    def ws_api_url(self) -> str:
        if self.binance_ws_api_url:
            return self.binance_ws_api_url
        return DEFAULT_URLS[self.binance_environment][1]

    @property
    def account_label(self) -> str:
        return f"Binance {self.binance_environment.value}"
