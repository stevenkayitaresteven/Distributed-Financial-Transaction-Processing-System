"""Who signs DFTPS's Binance requests.

Two signers, one interface:

* :class:`SocketSigner`, the default: **dftps-signer** (Rust, ``signer/``) holds
  the key, sealed on disk with the owner's passphrase (Argon2id +
  XChaCha20-Poly1305), and signs only DFTPS's read-only requests. This service
  sends it the request and gets back the signed query: it never sees the
  private key or the secret. The key is Ed25519 (Binance's recommended type)
  or an imported HMAC key.
* :class:`HmacSigner`: ``BINANCE_API_KEY`` + ``BINANCE_API_SECRET`` from ``.env``,
  signed here with HMAC-SHA256. The secret is then in this process's memory,
  so it is the fallback, used only while ``BINANCE_API_SECRET`` is set.

Both produce byte-for-byte what Binance verifies: the query string exactly as
sent, ``&signature=`` last (hex for HMAC, base64 percent-encoded for
Ed25519); for the WebSocket API, the parameters sorted by name.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlencode

from services.exchange_service.app.binance.client import (
    SignerError,
    SignerLockedError,
    SignerRefusedError,
    SignerUnavailableError,
    key_fingerprint,
    sign,
)

__all__ = [
    "DEFAULT_SOCKET",
    "LOCKED",
    "NO_API_KEY",
    "HmacSigner",
    "KeyInfo",
    "Signer",
    "SignerError",
    "SignerLockedError",
    "SignerRefusedError",
    "SignerUnavailableError",
    "SocketSigner",
]

# Its group (10100) lets this service open the socket; nothing else in DFTPS has it.
DEFAULT_SOCKET = "/run/dftps-signer/signer.sock"
MAX_ANSWER_BYTES = 256 * 1024

LOCKED = "The Binance key is locked: run make binance-unlock (after each start of DFTPS)."
NO_API_KEY = "Add the API key Binance issued for this key: make binance-api-key."


@dataclass(frozen=True)
class KeyInfo:
    """What DFTPS may know about the key: never the key material."""

    source: str  # "signer" or "env"
    key_type: str  # "ed25519" or "hmac"
    fingerprint: str | None  # sha256 prefix of the API key; None until Binance issued one
    locked: bool
    environment: str | None = None  # the signer's key is made for one: testnet or live
    public_key_pem: str | None = None  # Ed25519: what is registered on Binance (not secret)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "key_type": self.key_type,
            "fingerprint": self.fingerprint,
            "locked": self.locked,
            "environment": self.environment,
            "public_key_pem": self.public_key_pem,
        }


class Signer(Protocol):
    source: str

    async def key_info(self) -> KeyInfo: ...

    async def sign_query(self, path: str, params: Sequence[tuple[str, str]]) -> tuple[str, str]:
        """``(query with &signature=..., api_key)`` for a signed GET of ``path``."""
        ...

    async def sign_ws(self, method: str, params: dict[str, str | int]) -> dict[str, Any]:
        """``params`` plus ``apiKey`` and ``signature`` for a WebSocket API request."""
        ...


class HmacSigner:
    """Signs here, with the secret from ``.env``: the original setup, kept as a fallback."""

    source = "env"

    def __init__(self, api_key: str, api_secret: str) -> None:
        if not api_key or not api_secret:
            raise ValueError("a Binance API key and secret are required")
        self._api_key = api_key
        self._secret = api_secret

    async def key_info(self) -> KeyInfo:
        return KeyInfo(
            source=self.source,
            key_type="hmac",
            fingerprint=key_fingerprint(self._api_key),
            locked=False,
        )

    async def sign_query(self, path: str, params: Sequence[tuple[str, str]]) -> tuple[str, str]:
        query = urlencode(list(params))
        return f"{query}&signature={sign(self._secret, query)}", self._api_key

    async def sign_ws(self, method: str, params: dict[str, str | int]) -> dict[str, Any]:
        signed: dict[str, Any] = {**params, "apiKey": self._api_key}
        payload = "&".join(f"{name}={signed[name]}" for name in sorted(signed))
        signed["signature"] = sign(self._secret, payload)
        return signed


class SocketSigner:
    """Asks dftps-signer over its Unix socket: one JSON line out, one JSON line back."""

    source = "signer"

    def __init__(self, socket_path: str = DEFAULT_SOCKET, *, timeout_s: float = 5.0) -> None:
        self.socket_path = socket_path
        self._timeout_s = timeout_s

    async def key_info(self) -> KeyInfo:
        status = await self._call({"op": "status"}, check=False)
        key = status.get("key")
        if not key:
            raise SignerUnavailableError(
                "The signer holds no Binance key yet: run make binance-key."
            )
        return KeyInfo(
            source=self.source,
            key_type=str(key.get("key_type")),
            fingerprint=key.get("api_key_fingerprint"),
            locked=bool(status.get("locked", True)),
            environment=key.get("environment"),
            public_key_pem=key.get("public_key_pem"),
        )

    async def sign_query(self, path: str, params: Sequence[tuple[str, str]]) -> tuple[str, str]:
        answer = await self._call(
            {"op": "sign_rest", "path": path, "params": [[name, value] for name, value in params]}
        )
        return str(answer["query"]), str(answer["api_key"])

    async def sign_ws(self, method: str, params: dict[str, str | int]) -> dict[str, Any]:
        answer = await self._call({"op": "sign_ws", "method": method, "params": params})
        return dict(answer["params"])

    async def audit_tail(self, limit: int = 50) -> dict[str, Any]:
        """The signer's key-use log: its chain as the signer checked it, and the newest
        entries (at most 500), as ``{"chain": {...}, "entries": [...]}``."""
        answer = await self._call({"op": "audit_tail", "limit": limit})
        return {"chain": answer.get("chain"), "entries": answer.get("entries") or []}

    async def _call(self, request: dict[str, Any], *, check: bool = True) -> dict[str, Any]:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(self.socket_path, limit=MAX_ANSWER_BYTES),
                self._timeout_s,
            )
        except PermissionError as exc:
            raise SignerUnavailableError(
                "No permission to open the signer's socket: exchange-service must be in "
                "the signer's group (group_add 10100 in docker-compose.yml)."
            ) from exc
        except (OSError, TimeoutError) as exc:
            raise SignerUnavailableError(
                f"The signer is not running ({self.socket_path}: {type(exc).__name__}); "
                "start DFTPS with make up."
            ) from exc
        try:
            writer.write(json.dumps(request).encode() + b"\n")
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), self._timeout_s)
        except (OSError, TimeoutError, ValueError) as exc:
            raise SignerUnavailableError(
                f"The signer did not answer ({type(exc).__name__})."
            ) from exc
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
        try:
            answer = json.loads(line)
        except ValueError as exc:
            raise SignerUnavailableError("The signer answered something unexpected.") from exc
        if not isinstance(answer, dict):
            raise SignerUnavailableError("The signer answered something unexpected.")
        if check and answer.get("ok") is not True:
            code = answer.get("error")
            message = str(answer.get("message") or code)[:300]
            if code == "locked":
                raise SignerLockedError(message)
            if code == "no_key":
                raise SignerUnavailableError(message)
            raise SignerRefusedError(message)
        return answer
