"""make verify's exchange check, against canned /v1/exchange/status answers."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import verify_infrastructure
from verify_infrastructure import CheckFailed, Verifier

KEY = {"source": "signer", "key_type": "ed25519", "fingerprint": "15136ca89575235a"}


def status(*, locked: bool | None, outcome: str, reconciliation: str, detail: str = "") -> dict:
    return {
        "configured": True,
        "environment": "testnet",
        "config_error": None,
        "key": {**KEY, "locked": locked} if locked is not None else None,
        "connection": {"status": "ACTIVE", "status_detail": ""},
        "sync": {"last": {"outcome": outcome, "detail": detail}},
        "reconciliation": {"status": reconciliation, "assets_checked": 3},
        "user_stream": {"state": "SUBSCRIBED"},
    }


def verifier(answers: list[dict], monkeypatch: pytest.MonkeyPatch, wait: float = 30) -> Verifier:
    replies: Iterator[dict] = iter(answers)
    last: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal last
        last = next(replies, last)
        return httpx.Response(200, json=last)

    monkeypatch.setattr(verify_infrastructure.time, "sleep", lambda _: None)
    checker = Verifier.__new__(Verifier)
    checker.client = httpx.Client(base_url="http://dftps", transport=httpx.MockTransport(handler))
    checker.wait_seconds = wait
    return checker


def test_a_run_from_before_the_key_was_unlocked_is_waited_out(monkeypatch):
    # CI: the key is made and unlocked a second before make verify, the last run
    # (5 s earlier) still says NO_SIGNER, and the old connection still shows MATCHED.
    stale = status(locked=False, outcome="NO_SIGNER", reconciliation="MATCHED", detail="no key")
    synced = status(locked=False, outcome="OK", reconciliation="MATCHED")
    checker = verifier([stale, stale, synced], monkeypatch)
    assert checker.exchange_mirror().startswith("Binance testnet: 3 assets reconciled")


def test_no_usable_key_now_fails_at_once_with_the_reason(monkeypatch):
    no_key = status(locked=None, outcome="NO_SIGNER", reconciliation="MATCHED", detail="run it")
    with pytest.raises(CheckFailed, match="no usable Binance key: run it"):
        verifier([no_key], monkeypatch).exchange_mirror()


def test_a_locked_key_fails_at_once(monkeypatch):
    locked = status(locked=True, outcome="LOCKED", reconciliation="MATCHED")
    with pytest.raises(CheckFailed, match="make binance-unlock"):
        verifier([locked], monkeypatch).exchange_mirror()


def test_a_key_that_never_syncs_times_out_naming_the_last_run(monkeypatch):
    stale = status(locked=False, outcome="NO_SIGNER", reconciliation="MATCHED", detail="gone")
    with pytest.raises(CheckFailed, match="last sync NO_SIGNER: gone"):
        verifier([stale], monkeypatch, wait=0).exchange_mirror()
