"""Exchange-service settings: which Binance, which key, how often.

The key is held by dftps-signer (``BINANCE_SIGNER_SOCKET``), sealed with the
owner's passphrase: this service only asks it for signatures. While
``BINANCE_API_SECRET`` is set in ``.env``, that HMAC key is used instead (the
original setup), held as ``SecretStr``: never in logs, reprs or API answers.
"""

from __future__ import annotations

import difflib
import unicodedata
from enum import StrEnum
from typing import Any

from pydantic import Field, SecretStr, model_validator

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


ONE_SETTING_PER_LINE = (
    "BINANCE_ENVIRONMENT=testnet\nBINANCE_API_KEY=<API Key>\nBINANCE_API_SECRET=<Secret Key>"
)
# A misspelt environment name is short; a key (64 characters) never is.
MAX_TYPO_LENGTH = 12


def _name_character(char: str) -> str:
    code = f"U+{ord(char):04X} {unicodedata.name(char, 'unnamed character')}"
    if char.isprintable() and not char.isspace():
        return f"{char!r} ({code})"
    return f"an invisible {code}"


def describe_bad_environment(raw: str) -> str:
    """Why BINANCE_ENVIRONMENT was refused, without repeating what it holds.

    The value is a key or a secret more often than not, so it is never shown.
    Only what cannot belong to a key is named: the environment the value holds
    or resembles, and stray characters that are neither letters nor digits
    (Binance keys are made of letters and digits only).
    """
    value = raw.strip().casefold()
    names = [member.value for member in BinanceEnvironment]
    for name in names:
        rest = value.replace(name, "", 1)
        if rest != value and not any(char.isalnum() for char in rest):
            stray = ", ".join(_name_character(char) for char in dict.fromkeys(rest))
            return (
                f"BINANCE_ENVIRONMENT holds {name} plus {stray}, so Binance is off. "
                f"Leave only {name} after the = sign."
            )
    if "," in raw or len(raw.split()) > 1:
        return (
            "BINANCE_ENVIRONMENT holds several values on one line, so Binance is off. "
            "Put each setting on its own line in .env."
        )
    if len(value) <= MAX_TYPO_LENGTH and (
        guess := difflib.get_close_matches(value, names, n=1, cutoff=0.75)
    ):
        return (
            f"BINANCE_ENVIRONMENT must be off, testnet or live; did you mean {guess[0]}? "
            "Binance is off until the value is exactly that."
        )
    return (
        f"BINANCE_ENVIRONMENT must be off, testnet or live; it holds {len(raw)} other "
        "characters (not shown, in case they are a key), so Binance is off."
    )


class ExchangeSettings(ServiceSettings):
    binance_environment: BinanceEnvironment = BinanceEnvironment.OFF
    binance_api_key: SecretStr = SecretStr("")
    binance_api_secret: SecretStr = SecretStr("")
    # dftps-signer's socket. Used unless BINANCE_API_SECRET is set (empty: no signer).
    binance_signer_socket: str = ""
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

    # Why the Binance settings were not understood, if they were not. Derived
    # here, never read from the environment. The service then runs with
    # Binance off and says why, instead of refusing to start: one wrong line in
    # .env must not take the gateway (and the whole platform) down with it.
    binance_config_error: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _check_environment(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = {key: value for key, value in data.items() if key != "binance_config_error"}
        raw = data.get("binance_environment")
        if not isinstance(raw, str):
            return data
        value = raw.strip().lower()
        if value in {member.value for member in BinanceEnvironment}:
            data["binance_environment"] = value
            return data
        # Never echo the value: it is a key or a secret more often than not.
        data["binance_environment"] = BinanceEnvironment.OFF.value
        data["binance_config_error"] = describe_bad_environment(raw)
        return data

    @property
    def enabled(self) -> bool:
        return self.binance_environment is not BinanceEnvironment.OFF

    @property
    def has_credentials(self) -> bool:
        """An HMAC key and secret in .env (the fallback to the signer)."""
        return bool(
            self.binance_api_key.get_secret_value() and self.binance_api_secret.get_secret_value()
        )

    @property
    def key_source(self) -> str | None:
        """Who signs: ``env`` while BINANCE_API_SECRET is set, else ``signer``, else nobody."""
        if self.has_credentials:
            return "env"
        if self.binance_signer_socket:
            return "signer"
        return None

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
