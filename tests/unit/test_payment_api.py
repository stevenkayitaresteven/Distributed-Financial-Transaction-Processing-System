"""Payment API request validation (no database: rejected before any I/O)."""

import uuid

import pytest
from fastapi.testclient import TestClient

from services.payment_service.app.main import app
from services.payment_service.app.routes import get_accounts
from shared.utilities.database import get_session


async def no_session():
    yield None


@pytest.fixture
def client():
    app.dependency_overrides[get_session] = no_session
    app.dependency_overrides[get_accounts] = lambda: None
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def transfer(**overrides):
    body = {
        "source_account_id": str(uuid.uuid4()),
        "destination_account_id": str(uuid.uuid4()),
        "amount": 100_000,
        "currency": "KRW",
    }
    return {**body, **overrides}


@pytest.mark.parametrize(
    "headers", [{}, {"Idempotency-Key": "   "}, {"Idempotency-Key": "k" * 256}]
)
def test_an_idempotency_key_is_required(client, headers):
    response = client.post("/v1/transfers", json=transfer(), headers=headers)
    assert response.status_code == 400
    assert "Idempotency-Key" in response.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        transfer(amount=100_000.5),
        transfer(amount="100000"),
        transfer(amount=0),
        transfer(currency="XYZ"),
        transfer(unexpected="field"),
        {"amount": 100_000, "currency": "KRW"},
    ],
)
def test_malformed_transfers_are_rejected(client, body):
    response = client.post("/v1/transfers", json=body, headers={"Idempotency-Key": "k-1"})
    assert response.status_code == 422


def test_an_account_cannot_transfer_to_itself(client):
    same = str(uuid.uuid4())
    response = client.post(
        "/v1/transfers",
        json=transfer(source_account_id=same, destination_account_id=same),
        headers={"Idempotency-Key": "k-2"},
    )
    assert response.status_code == 422
    assert "must differ" in response.text
