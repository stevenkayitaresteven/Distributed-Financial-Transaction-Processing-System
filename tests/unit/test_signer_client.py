"""The exchange-service's side of dftps-signer: SocketSigner, and Ed25519 end to end.

The first tests answer like the signer from a tiny in-process socket server.
The last one runs the real Rust signer (signer/: ``cargo build`` first; it is
skipped without the binary) against the fake Binance, which verifies Ed25519
signatures like Binance: a key made by the signer, registered, unlocked, used
for REST and the user data stream, refused for anything but reads, locked.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from services.exchange_service.app.audit import ExchangeAudit
from services.exchange_service.app.binance.client import BinanceClient, key_fingerprint
from services.exchange_service.app.binance.signer import (
    KeyInfo,
    SignerLockedError,
    SignerRefusedError,
    SignerUnavailableError,
    SocketSigner,
)
from services.exchange_service.app.binance.user_stream import UserDataStream
from services.exchange_service.app.config import ExchangeSettings
from services.exchange_service.app.sync import SyncEngine
from tests.support import ed25519_ref
from tests.support.fake_binance import ED25519_KEY_PREFIX, FakeBinance, create_app
from tests.unit.test_binance_client import serve, wait_for

ROOT = Path(__file__).resolve().parents[2]


@contextlib.contextmanager
def short_dir():
    # A Unix socket path must stay under ~100 bytes: pytest's tmp_path can be longer.
    path = Path(tempfile.mkdtemp(prefix="dsg-"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@contextlib.asynccontextmanager
async def answering(answers: dict[str, dict[str, Any]]):
    """A socket that answers each op like the signer would; records what it was sent."""
    received: list[dict[str, Any]] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request = json.loads(await reader.readline())
        received.append(request)
        writer.write(json.dumps(answers[request["op"]]).encode() + b"\n")
        await writer.drain()
        writer.close()

    with short_dir() as directory:
        path = str(directory / "signer.sock")
        server = await asyncio.start_unix_server(handle, path)
        async with server:
            yield path, received


STATUS_UNLOCKED = {
    "ok": True,
    "locked": False,
    "key": {
        "key_type": "ed25519",
        "environment": "testnet",
        "public_key_pem": "-----BEGIN PUBLIC KEY-----\n...\n-----END PUBLIC KEY-----\n",
        "api_key_fingerprint": "0123456789abcdef",
    },
}


async def test_the_key_is_described_without_key_material():
    async with answering({"status": STATUS_UNLOCKED}) as (path, _):
        key = await SocketSigner(path).key_info()
    assert (key.source, key.key_type, key.environment) == ("signer", "ed25519", "testnet")
    assert key.fingerprint == "0123456789abcdef" and not key.locked


async def test_requests_are_sent_as_the_signer_expects_them():
    answers = {
        "sign_rest": {"ok": True, "query": "a=1&timestamp=2&signature=x", "api_key": "k"},
        "sign_ws": {"ok": True, "params": {"timestamp": 2, "apiKey": "k", "signature": "s"}},
    }
    async with answering(answers) as (path, received):
        signer = SocketSigner(path)
        assert await signer.sign_query("/api/v3/account", [("a", "1"), ("timestamp", "2")]) == (
            "a=1&timestamp=2&signature=x",
            "k",
        )
        signed = await signer.sign_ws("userDataStream.subscribe.signature", {"timestamp": 2})
    assert signed["signature"] == "s"
    assert received[0] == {
        "op": "sign_rest",
        "path": "/api/v3/account",
        "params": [["a", "1"], ["timestamp", "2"]],
    }
    assert received[1]["params"] == {"timestamp": 2}


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"ok": False, "error": "locked", "message": "locked"}, SignerLockedError),
        ({"ok": False, "error": "refused", "message": "not a read"}, SignerRefusedError),
        ({"ok": False, "error": "no_key", "message": "no key"}, SignerUnavailableError),
    ],
)
async def test_the_signers_refusals_are_typed(answer, error):
    async with answering({"sign_rest": answer}) as (path, _):
        with pytest.raises(error):
            await SocketSigner(path).sign_query("/api/v3/account", [("timestamp", "1")])


async def test_no_signer_and_no_key_are_unavailable_not_crashes():
    with short_dir() as directory, pytest.raises(SignerUnavailableError) as caught:
        await SocketSigner(str(directory / "missing.sock")).key_info()
    assert "make up" in str(caught.value)
    async with answering({"status": {"ok": True, "locked": True, "key": None}}) as (path, _):
        with pytest.raises(SignerUnavailableError) as caught:
            await SocketSigner(path).key_info()
    assert "make binance-key" in str(caught.value)


# -- the real signer ---------------------------------------------------------------------------


def signer_binary() -> Path | None:
    candidates = [os.environ.get("DFTPS_SIGNER_BIN", "")] + [
        str(ROOT / "signer" / "target" / build / "dftps-signer") for build in ("release", "debug")
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


BINARY = signer_binary()
PASSPHRASE = "a passphrase only this test knows"


@pytest.mark.skipif(BINARY is None, reason="build the signer first: cargo build (in signer/)")
async def test_the_real_signer_signs_ed25519_reads_that_binance_accepts():
    fake = FakeBinance(api_key="unused-hmac-key", api_secret="unused", mode="testnet")
    app = create_app(fake)
    with short_dir() as directory:
        env = {
            **os.environ,
            "SIGNER_SOCKET": str(directory / "signer.sock"),
            "SIGNER_KEY_FILE": str(directory / "binance.key"),
            "SIGNER_AUDIT_FILE": str(directory / "key-use.log"),
            "SIGNER_PASSPHRASE": PASSPHRASE,
        }

        def cli(*args: str, **extra: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [str(BINARY), *args], env={**env, **extra}, capture_output=True, text=True
            )

        # Popen only starts it: the daemon runs beside this event loop, not in it.
        daemon = subprocess.Popen(  # noqa: ASYNC220
            [str(BINARY), "serve"], env=env, stderr=subprocess.DEVNULL
        )
        try:
            async with asyncio.timeout(10):
                while not (directory / "signer.sock").exists():  # noqa: ASYNC110
                    await asyncio.sleep(0.05)
            signer = SocketSigner(env["SIGNER_SOCKET"], timeout_s=30)
            with pytest.raises(SignerUnavailableError):
                await signer.key_info()  # no key yet

            made = cli("new-key", "--from-env", "--environment", "testnet")
            assert made.returncode == 0, made.stderr
            public = ed25519_ref.public_key_from_pem(made.stdout)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://binance.test"
            ) as http:
                registered = await http.post("/fake/api-keys", json={"public_key_pem": made.stdout})
            api_key = registered.json()["api_key"]
            assert api_key == ED25519_KEY_PREFIX + public.hex()
            added = cli("set-api-key", "--from-env", BINANCE_API_KEY=api_key)
            assert added.returncode == 0, added.stderr

            client = BinanceClient(
                signer=signer,
                rest_url="http://binance.test",
                http=httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://binance.test"
                ),
            )
            key = await client.refresh_key()
            assert (key.key_type, key.locked) == ("ed25519", False)
            assert key.fingerprint == key_fingerprint(api_key)
            fake.trade("BTCUSDT", "BUY", "0.01", "65000")
            snapshot = await client.account()  # the fake verified an Ed25519 signature
            assert {b.asset for b in snapshot.balances} >= {"BTC", "USDT"}
            assert len(await client.my_trades("BTCUSDT")) == 1

            rings: list[str] = []
            async with serve(fake) as ws_url:
                stream = UserDataStream(
                    ws_url=ws_url, signer=signer, on_event=rings.append, timestamp_ms=fake.now_ms
                )
                stream.start()
                try:
                    await wait_for(lambda: stream.state == "SUBSCRIBED", 30)
                finally:
                    await stream.stop()

            with pytest.raises(SignerRefusedError):  # anything but DFTPS's reads
                await signer.sign_query("/api/v3/order", [("timestamp", "1")])

            assert cli("lock").returncode == 0
            with pytest.raises(SignerLockedError):
                await client.account()
            await client.aclose()
        finally:
            daemon.send_signal(signal.SIGTERM)
            daemon.wait(timeout=10)
        log = json.loads(cli("audit", "--json", "--tail", "100").stdout)
        assert log["chain"]["intact"]
        events = [entry["event"] for entry in log["entries"]]
        for event in ("key_changed", "unlocked", "signed", "refused", "locked", "stopped"):
            assert event in events
        assert PASSPHRASE not in (directory / "key-use.log").read_text()
        assert PASSPHRASE.encode() not in (directory / "binance.key").read_bytes()


# -- the sync engine waits for the signer, without calling Binance -----------------------------


class StubSigner:
    source = "signer"

    def __init__(self, key: KeyInfo) -> None:
        self.key = key

    async def key_info(self) -> KeyInfo:
        return self.key

    async def sign_query(self, path, params):  # pragma: no cover - never reached here
        raise AssertionError("nothing may be signed")

    async def sign_ws(self, method, params):  # pragma: no cover
        raise AssertionError("nothing may be signed")


def engine_for(key: KeyInfo, environment: str = "testnet") -> tuple[SyncEngine, FakeBinance]:
    fake = FakeBinance(mode="testnet")
    client = BinanceClient(
        signer=StubSigner(key),
        rest_url="http://binance.test",
        http=httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(fake)), base_url="http://binance.test"
        ),
    )
    settings = ExchangeSettings(binance_environment=environment)
    return SyncEngine(settings=settings, runtime=SimpleNamespace(), client=client), fake


def key(**changes: Any) -> KeyInfo:
    return replace(
        KeyInfo(
            source="signer",
            key_type="ed25519",
            fingerprint="0123456789abcdef",
            locked=False,
            environment="testnet",
        ),
        **changes,
    )


@pytest.mark.parametrize(
    ("changes", "outcome", "says"),
    [
        ({"locked": True}, "LOCKED", "make binance-unlock"),
        ({"fingerprint": None}, "NO_SIGNER", "make binance-api-key"),
        ({"environment": "live"}, "ERROR", "BINANCE_ENVIRONMENT=testnet"),
    ],
)
async def test_the_engine_waits_for_a_usable_key_and_sends_binance_nothing(changes, outcome, says):
    engine, fake = engine_for(key(**changes))
    report = await engine.run_once("startup")
    assert report.outcome == outcome
    assert says in report.detail
    assert fake.requests == []  # not even the clock: nothing reaches Binance


async def test_key_and_outcome_changes_are_audited_once_each_even_across_restarts():
    engine, _ = engine_for(key(locked=True))
    for _ in range(3):
        await engine.run_once("timer")  # LOCKED three times: written once
    engine.client.signer.key = key(fingerprint=None)
    await engine.run_once("timer")
    log = engine.audit.log
    assert log.events() == ["key", "sync_outcome", "key", "sync_outcome"]
    details = [json.loads(entry.detail) for entry in log.chain]
    assert details[0]["locked"] is True and details[1]["outcome"] == "LOCKED"
    assert details[2]["api_key"] is None and details[3]["outcome"] == "NO_SIGNER"

    # A restarted service reads the last states back instead of writing them again.
    restarted, _ = engine_for(key(fingerprint=None))
    restarted.audit = ExchangeAudit(log)
    await restarted.run_once("startup")
    assert len(log.chain) == 4 and (await log.verify()).intact
