"""DFTPS is private: against the running stack, only its owner gets in.

``gateway`` (conftest) calls as the owner, with the API token from
``make owner``; ``anonymous`` calls with nothing.
"""

from __future__ import annotations

import httpx
import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from tests.integration.conftest import GATEWAY_URL

LIVE_URL = GATEWAY_URL.replace("http", "ws", 1) + "/v1/events/live"


@pytest.fixture
def anonymous(gateway: httpx.Client) -> httpx.Client:
    with httpx.Client(base_url=GATEWAY_URL, timeout=10.0, trust_env=False) as client:
        yield client


def test_the_api_token_identifies_the_owner(gateway: httpx.Client):
    session = gateway.get("/v1/auth/session").json()
    assert session == {
        "owner_exists": True,
        "authenticated": True,
        "via": "token",
        "expires_at": None,
    }


@pytest.mark.parametrize(
    "path",
    [
        "/v1/accounts",
        "/v1/payments",
        "/v1/ledger/trial-balance",
        "/v1/exchange/status",
        "/v1/events",
        "/v1/system/metrics",
        "/health/system",
        "/docs",
    ],
)
def test_nothing_answers_without_the_owner(anonymous: httpx.Client, path: str):
    response = anonymous.get(path)
    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to DFTPS first."}


def test_health_probes_and_the_sign_in_page_stay_open(anonymous: httpx.Client):
    assert anonymous.get("/health/live").status_code == 200
    assert anonymous.get("/v1/auth/session").json()["authenticated"] is False


def test_foreign_host_names_and_cross_site_writes_are_refused(anonymous: httpx.Client):
    assert anonymous.get("/health/live", headers={"Host": "attacker.example"}).status_code == 400
    cross_site = anonymous.post(
        "/v1/accounts", json={"owner_name": "x"}, headers={"Origin": "https://attacker.example"}
    )
    assert cross_site.status_code == 403


def test_the_live_feed_refuses_a_handshake_without_the_owner():
    with pytest.raises(InvalidStatus) as refused, connect(LIVE_URL, open_timeout=5, proxy=None):
        pass
    assert refused.value.response.status_code == 403


@pytest.mark.parametrize("port", range(8001, 8008))
def test_no_service_can_be_reached_around_the_gateway(port: int):
    """The services publish no port: the gateway's check cannot be bypassed."""
    url = f"http://127.0.0.1:{port}/health/live"
    try:
        body = httpx.get(url, timeout=1.0, trust_env=False).json()
    except (httpx.TransportError, ValueError):
        return  # nothing there, or something that is not DFTPS
    assert "service" not in body, f"{body['service']} answers on 127.0.0.1:{port}"
