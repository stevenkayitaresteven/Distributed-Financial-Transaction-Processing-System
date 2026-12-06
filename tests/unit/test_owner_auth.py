"""The owner's sign-in: TOTP, Argon2id, lockout, sessions, the API token, the
gateway's guard and the ``make owner`` command. No database: FakeAuthStore."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import stat
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from services.api_gateway.app import owner as owner_cli
from services.api_gateway.app.auth import guard, passwords, service, totp
from services.api_gateway.app.auth.service import (
    SESSION_COOKIE,
    TOKEN_PREFIX,
    Authenticator,
    LoginOutcome,
    Way,
    new_secret_token,
    token_hash,
)
from services.api_gateway.app.auth.store import lock_duration
from services.api_gateway.app.main import app
from tests.unit.owner_fakes import FakeAuthStore

PASSWORD = "correct horse battery staple"
SECRET = totp.new_secret()
T0 = 1_800_000_000.0  # a fixed "now" for the clock-driven tests
LOCAL = {"Origin": "http://localhost"}


def code_at(unix_time: float, secret: str = SECRET) -> str:
    return totp.code_at_step(secret, totp.step_at(unix_time))


@pytest.fixture(autouse=True)
def no_credential_cache(monkeypatch):
    """Check the store on every request, so a moved clock is seen at once."""
    monkeypatch.setattr(service, "CACHE_SECONDS", 0.0)


# --------------------------------------------------------------------- TOTP
# RFC 6238 Appendix B, HMAC-SHA1: the ASCII secret "12345678901234567890".
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


@pytest.mark.parametrize(
    ("unix_time", "expected"),
    [
        (59, "94287082"),
        (1111111109, "07081804"),
        (1111111111, "14050471"),
        (1234567890, "89005924"),
        (2000000000, "69279037"),
        (20000000000, "65353130"),
    ],
)
def test_totp_matches_the_rfc_6238_test_vectors(unix_time, expected):
    assert totp.code_at_step(RFC_SECRET, totp.step_at(unix_time), digits=8) == expected
    # Six digits, as the apps show: the last six of the same number.
    assert totp.code_at_step(RFC_SECRET, totp.step_at(unix_time)) == expected[-6:]


def test_a_code_is_accepted_one_step_either_side_and_no_further():
    step = totp.step_at(T0)
    for offset in (-1, 0, 1):
        code = totp.code_at_step(SECRET, step + offset)
        assert totp.matching_step(SECRET, code, now=T0) == step + offset
    for offset in (-2, 2):
        assert totp.matching_step(SECRET, totp.code_at_step(SECRET, step + offset), now=T0) is None


def test_a_used_code_is_not_accepted_again():
    step = totp.step_at(T0)
    code = totp.code_at_step(SECRET, step)
    assert totp.matching_step(SECRET, code, now=T0, after_step=step - 1) == step
    assert totp.matching_step(SECRET, code, now=T0, after_step=step) is None


@pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "12 34 5x"])
def test_malformed_codes_never_match(code):
    assert totp.matching_step(SECRET, code, now=T0) is None


def test_spaces_in_a_typed_code_are_ignored():
    code = code_at(T0)
    assert totp.matching_step(SECRET, f" {code[:3]} {code[3:]} ", now=T0) is not None


def test_new_secrets_are_160_random_bits_in_base32():
    secret = totp.new_secret()
    assert len(secret) == 32 and set(secret) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
    assert secret != totp.new_secret()


def test_provisioning_uri_is_what_authenticator_apps_read():
    uri = totp.provisioning_uri(SECRET)
    assert uri.startswith("otpauth://totp/DFTPS%3Aowner?")
    for part in (f"secret={SECRET}", "issuer=DFTPS", "algorithm=SHA1", "digits=6", "period=30"):
        assert part in uri


# ---------------------------------------------------------------- passwords
def test_passwords_are_hashed_with_argon2id_rfc_9106_parameters():
    stored = passwords.hash_password(PASSWORD)
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert passwords.verify_password(stored, PASSWORD)
    assert not passwords.verify_password(stored, PASSWORD + "!")
    assert stored != passwords.hash_password(PASSWORD)  # a new salt every time


def test_garbage_or_oversized_input_is_just_a_wrong_password():
    stored = passwords.hash_password(PASSWORD)
    assert not passwords.verify_password("not a hash", PASSWORD)
    assert not passwords.verify_password(stored, "x" * (passwords.MAX_LENGTH + 1))


@pytest.mark.parametrize(
    ("candidate", "ok"),
    [("short", False), ("aaaaaaaaaaaaaaaa", False), ("abababababab", False), (PASSWORD, True)],
)
def test_new_password_rules(candidate, ok):
    assert (passwords.problem_with(candidate) is None) is ok


def test_a_weaker_hash_is_flagged_for_rehashing():
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    assert passwords.needs_rehash(weak)
    assert not passwords.needs_rehash(passwords.hash_password(PASSWORD))


# ------------------------------------------------------------------ lockout
@pytest.mark.parametrize(
    ("failures", "minutes"),
    [(0, None), (4, None), (5, 1), (6, 2), (7, 4), (10, 32), (11, 60), (50, 60)],
)
def test_sign_in_pauses_after_five_failures_doubling_up_to_an_hour(failures, minutes):
    expected = None if minutes is None else timedelta(minutes=minutes)
    assert lock_duration(failures) == expected


# ------------------------------------------------------------ authenticator
class Clock:
    def __init__(self, now: float = T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def make_authenticator(
    *, password_hash: str | None = None
) -> tuple[Authenticator, FakeAuthStore, Clock]:
    store = FakeAuthStore()
    asyncio.run(
        store.create_owner(
            password_hash=password_hash or passwords.hash_password(PASSWORD), totp_secret=SECRET
        )
    )
    clock = Clock()
    return Authenticator(store, clock=clock), store, clock  # type: ignore[arg-type]


def login(auth: Authenticator, clock: Clock, *, password: str = PASSWORD, code: str | None = None):
    return asyncio.run(
        auth.login(
            password=password,
            code=code if code is not None else code_at(clock.now),
            client_ip="127.0.0.1",
            user_agent="pytest",
        )
    )


def test_the_owner_signs_in_with_password_and_code():
    auth, store, clock = make_authenticator()
    result = login(auth, clock)
    assert result.outcome is LoginOutcome.OK
    assert result.session_token and result.expires_at == datetime.fromtimestamp(
        T0, UTC
    ) + timedelta(hours=12)
    assert asyncio.run(auth.identify(bearer=None, cookie=result.session_token)) is Way.SESSION
    assert store.record.last_login_at is not None
    # Only the hash of the session token is stored.
    assert result.session_token.encode() not in b"".join(store.sessions)


@pytest.mark.parametrize("wrong", ["password", "code"])
def test_a_wrong_password_or_code_says_neither_which(wrong):
    auth, store, clock = make_authenticator()
    bad_code = totp.code_at_step(SECRET, totp.step_at(T0) + 5)
    result = (
        login(auth, clock, password="not the password")
        if wrong == "password"
        else login(auth, clock, code=bad_code)
    )
    assert result.outcome is LoginOutcome.WRONG and result.session_token is None
    assert store.record.failed_logins == 1


def test_a_code_signs_in_once():
    auth, _store, clock = make_authenticator()
    code = code_at(clock.now)
    assert login(auth, clock, code=code).outcome is LoginOutcome.OK
    assert login(auth, clock, code=code).outcome is LoginOutcome.WRONG


def test_five_wrong_attempts_pause_sign_in_even_for_the_right_password():
    auth, store, clock = make_authenticator()
    outcomes = [login(auth, clock, password=f"wrong {i}").outcome for i in range(5)]
    assert outcomes == [LoginOutcome.WRONG] * 4 + [LoginOutcome.LOCKED]
    locked = login(auth, clock)
    assert locked.outcome is LoginOutcome.LOCKED and locked.retry_after_seconds == 60
    clock.now += 61
    assert login(auth, clock).outcome is LoginOutcome.OK
    assert store.record.failed_logins == 0 and store.record.locked_until is None


def test_there_is_nobody_to_sign_in_before_make_owner():
    auth = Authenticator(FakeAuthStore())  # type: ignore[arg-type]
    result = asyncio.run(
        auth.login(password=PASSWORD, code="000000", client_ip=None, user_agent=None)
    )
    assert result.outcome is LoginOutcome.NO_OWNER


def test_every_sign_in_attempt_and_sign_out_is_in_the_audit_log():
    auth, store, clock = make_authenticator()
    login(auth, clock, password="not the password")
    for i in range(4):
        login(auth, clock, password=f"wrong {i}")
    login(auth, clock)  # paused: refused without checking the password
    clock.now += 61
    token = login(auth, clock).session_token
    asyncio.run(auth.logout(token))
    asyncio.run(auth.logout(token))  # already ended: nothing more to record
    log = store.audit
    assert log.events() == ["sign_in_failed"] * 5 + ["sign_in_refused", "signed_in", "signed_out"]
    details = [json.loads(entry.detail) for entry in log.chain]
    assert details[0] == {
        "reason": "wrong_password_or_code",
        "client_ip": "127.0.0.1",
        "user_agent": "pytest",
    }
    assert details[4]["paused_for_s"] == 60 and details[5]["reason"] == "paused"
    assert details[6]["session"] == details[7]["session"] == token_hash(token).hex()[:12]
    assert asyncio.run(log.verify()).intact
    text = "".join(entry.detail for entry in log.chain)
    assert PASSWORD not in text and "not the password" not in text and token not in text


def test_a_session_ends_after_30_idle_minutes():
    auth, store, clock = make_authenticator()
    token = login(auth, clock).session_token
    clock.now += 29 * 60
    assert asyncio.run(auth.session_valid(token))  # use: the idle timer restarts
    clock.now += 29 * 60
    assert asyncio.run(auth.session_valid(token))
    clock.now += 31 * 60
    assert not asyncio.run(auth.session_valid(token))
    assert store.sessions == {}


def test_a_session_ends_after_12_hours_however_busy():
    auth, _store, clock = make_authenticator()
    token = login(auth, clock).session_token
    for _ in range(12 * 3 - 1):
        clock.now += 20 * 60
        assert asyncio.run(auth.session_valid(token))
    clock.now += 20 * 60
    assert not asyncio.run(auth.session_valid(token))


def test_signing_out_ends_the_session_at_once(monkeypatch):
    monkeypatch.setattr(service, "CACHE_SECONDS", 60.0)  # even while it is cached
    auth, _store, clock = make_authenticator()
    token = login(auth, clock).session_token
    assert asyncio.run(auth.session_valid(token))
    asyncio.run(auth.logout(token))
    assert not asyncio.run(auth.session_valid(token))


def test_the_api_token_needs_its_prefix_and_its_stored_hash():
    auth, store, _clock = make_authenticator()
    token = new_secret_token(TOKEN_PREFIX)
    asyncio.run(store.replace_tokens(token_hash=token_hash(token), label="test"))
    assert asyncio.run(auth.identify(bearer=token, cookie=None)) is Way.TOKEN
    assert asyncio.run(auth.identify(bearer=token[len(TOKEN_PREFIX) :], cookie=None)) is None
    assert asyncio.run(auth.identify(bearer=new_secret_token(TOKEN_PREFIX), cookie=None)) is None
    assert store.api_tokens[token_hash(token)].last_used_at is not None


def test_a_bearer_token_is_never_traded_for_a_cookie():
    """A wrong token fails, even when a valid session cookie comes with it."""
    auth, _store, clock = make_authenticator()
    session = login(auth, clock).session_token
    assert asyncio.run(auth.identify(bearer="dftps_wrong", cookie=session)) is None


def test_signing_in_upgrades_a_weaker_password_hash():
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    auth, store, clock = make_authenticator(password_hash=weak)
    assert login(auth, clock).outcome is LoginOutcome.OK
    assert store.record.password_hash.startswith("$argon2id$v=19$m=65536,t=3,p=4$")


# ----------------------------------------------------- the gateway's guard
@pytest.fixture
def store() -> FakeAuthStore:
    fake = FakeAuthStore()
    asyncio.run(
        fake.create_owner(password_hash=passwords.hash_password(PASSWORD), totp_secret=SECRET)
    )
    return fake


@pytest.fixture
def gateway_clock() -> Clock:
    return Clock(time.time())


@pytest.fixture
def client(store, gateway_clock):
    with TestClient(app, base_url="http://localhost") as test_client:
        app.state.runtime.resources["auth"] = Authenticator(store, clock=gateway_clock)  # type: ignore[arg-type]
        yield test_client


def sign_in(client: TestClient, store: FakeAuthStore, clock: Clock, **headers: str):
    # Move to a step no sign-in has used yet: each code signs in once.
    step = max(totp.step_at(clock.now), store.record.totp_last_step + 1)
    clock.now = max(clock.now, step * totp.PERIOD_SECONDS + 1.0)
    return client.post(
        "/v1/auth/login",
        json={"password": PASSWORD, "code": code_at(clock.now)},
        headers={**LOCAL, **headers},
    )


def test_everything_but_health_and_sign_in_needs_the_owner(client):
    assert client.get("/health/live").status_code == 200
    session = client.get("/v1/auth/session")
    assert session.json() == {
        "owner_exists": True,
        "authenticated": False,
        "via": None,
        "expires_at": None,
    }
    for path in ("/v1/system/metrics", "/health/system", "/v1/accounts", "/docs", "/openapi.json"):
        refused = client.get(path)
        assert refused.status_code == 401, path
        assert refused.json() == {"detail": "Sign in to DFTPS first."}
        assert refused.headers["www-authenticate"].startswith("Bearer")
        assert refused.headers["cache-control"] == "no-store"


def test_the_owner_reads_the_audit_log_and_nobody_else_does(client, store, gateway_clock):
    assert client.get("/v1/audit", headers=LOCAL).status_code == 401
    assert sign_in(client, store, gateway_clock).status_code == 200
    audit = client.get("/v1/audit?limit=10", headers=LOCAL)
    assert audit.status_code == 200
    body = audit.json()
    assert body["chain"]["intact"] and body["chain"]["entries"] == 1
    assert [entry["event"] for entry in body["entries"]] == ["signed_in"]
    assert body["entries"][0]["detail"]["client_ip"] == "testclient"


def test_signing_in_sets_a_strict_http_only_cookie(client, store, gateway_clock):
    response = sign_in(client, store, gateway_clock)
    assert response.status_code == 200
    assert response.json()["authenticated"] is True
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    for flag in ("HttpOnly", "SameSite=strict", "Path=/", "Max-Age=43200"):
        assert flag in cookie
    assert "Secure" not in cookie  # plain http on localhost; see the next test
    assert client.get("/v1/system/metrics").status_code == 200
    assert client.get("/v1/auth/session").json()["via"] == "session"


def test_the_cookie_is_secure_behind_https(client, store, gateway_clock):
    response = sign_in(client, store, gateway_clock, **{"X-Forwarded-Proto": "https"})
    assert "Secure" in response.headers["set-cookie"]


def test_wrong_sign_ins_are_401_then_429_with_retry_after(client):
    for _ in range(4):
        wrong = client.post(
            "/v1/auth/login", json={"password": "nope", "code": "000000"}, headers=LOCAL
        )
        assert wrong.status_code == 401
        assert wrong.json() == {"detail": "Wrong password or code."}
    paused = client.post(
        "/v1/auth/login", json={"password": "nope", "code": "000000"}, headers=LOCAL
    )
    assert paused.status_code == 429
    assert paused.headers["retry-after"] == "60"
    assert "1 minute." in paused.json()["detail"]


def test_without_an_owner_sign_in_points_to_make_owner(client, store):
    asyncio.run(store.delete_owner())
    assert client.get("/v1/auth/session").json()["owner_exists"] is False
    response = client.post(
        "/v1/auth/login", json={"password": PASSWORD, "code": "000000"}, headers=LOCAL
    )
    assert response.status_code == 409
    assert "make owner" in response.json()["detail"]


def test_signing_out_ends_the_session_and_clears_the_cookie(client, store, gateway_clock):
    sign_in(client, store, gateway_clock)
    out = client.post("/v1/auth/logout", headers=LOCAL)
    assert out.status_code == 204
    cleared = out.headers["set-cookie"]
    assert cleared.startswith(f"{SESSION_COOKIE}=") and "Max-Age=0" in cleared
    assert store.sessions == {}
    assert client.get("/v1/system/metrics").status_code == 401


def test_unknown_host_names_are_refused(client):
    """A web page that points its own domain at 127.0.0.1 (DNS rebinding)."""
    for host in ("attacker.example", "localhost.attacker.example", "192.168.1.20:8000"):
        assert client.get("/health/live", headers={"Host": host}).status_code == 400
    for host in ("localhost:3000", "127.0.0.1:8000", "[::1]:8000", "api-gateway:8000"):
        assert client.get("/health/live", headers={"Host": host}).status_code == 200


def test_cross_site_writes_are_refused_before_anything_runs(client, store, gateway_clock):
    sign_in(client, store, gateway_clock)
    for origin in ("http://attacker.example", "http://localhost:5173", "null"):
        response = client.post("/v1/accounts", json={"owner_name": "x"}, headers={"Origin": origin})
        assert response.status_code == 403, origin
    fetch = client.post("/v1/accounts", json={}, headers={"Sec-Fetch-Site": "cross-site"})
    assert fetch.status_code == 403
    # A cross-site sign-in attempt is not even counted as a failure.
    client.post(
        "/v1/auth/login",
        json={"password": "x", "code": "1"},
        headers={"Origin": "http://a.example"},
    )
    assert store.record.failed_logins == 0


def test_the_api_token_works_from_any_client(client, store):
    token = new_secret_token(TOKEN_PREFIX)
    asyncio.run(store.replace_tokens(token_hash=token_hash(token), label="test"))
    bearer = {"Authorization": f"Bearer {token}"}
    assert client.get("/v1/system/metrics", headers=bearer).status_code == 200
    # No cookie is involved, so no Origin check: a script may send anything.
    elsewhere = {**bearer, "Origin": "http://x.example"}
    assert client.get("/v1/system/metrics", headers=elsewhere).status_code == 200
    wrong = {"Authorization": "Bearer dftps_wrong"}
    assert client.get("/v1/system/metrics", headers=wrong).status_code == 401


def test_the_live_feed_handshake_needs_the_owner(client, store, gateway_clock):
    url = "ws://localhost/v1/events/live"
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(url):
        pass
    assert refused.value.code == guard.WS_POLICY_VIOLATION

    sign_in(client, store, gateway_clock)
    with (
        pytest.raises(WebSocketDisconnect) as cross_site,
        client.websocket_connect(url, headers={"Origin": "http://attacker.example"}),
    ):
        pass
    assert cross_site.value.code == guard.WS_POLICY_VIOLATION

    # Signed in, same origin: accepted (then closed with 1011: no Redis in unit tests).
    with client.websocket_connect(url, headers=LOCAL) as ws:
        assert ws.receive()["code"] == 1011


def test_a_database_failure_refuses_instead_of_letting_through(client):
    class Broken:
        async def identify(self, **_kwargs):
            raise OSError("connection refused")

    app.state.runtime.resources["auth"] = Broken()
    response = client.get("/v1/system/metrics", headers={"Authorization": "Bearer dftps_x"})
    assert response.status_code == 503


def test_an_open_websocket_closes_once_the_owner_is_signed_out(monkeypatch):
    monkeypatch.setattr(guard, "RECHECK_SECONDS", 0.0)
    sent: list[dict] = []
    valid = True

    class Stub:
        async def identify(self, **_kwargs):
            return Way.SESSION if valid else None

    async def send(message):
        sent.append(message)

    async def scenario():
        nonlocal valid
        checked = guard._rechecking(send, Stub(), bearer=None, cookie="c")  # type: ignore[arg-type]
        await checked({"type": "websocket.send", "text": "event 1"})
        valid = False
        with pytest.raises(WebSocketDisconnect):
            await checked({"type": "websocket.send", "text": "event 2"})
        await checked({"type": "websocket.send", "text": "event 3"})  # dropped
        await checked({"type": "websocket.close", "code": 1000})  # dropped

    asyncio.run(scenario())
    assert sent == [
        {"type": "websocket.send", "text": "event 1"},
        {"type": "websocket.close", "code": guard.WS_POLICY_VIOLATION, "reason": "Signed out."},
    ]


# ------------------------------------------------------------- make owner
def cli_args(tmp_path: Path, **overrides) -> argparse.Namespace:
    values = {"from_env": True, "yes": True, "token_file": tmp_path / ".dftps" / "api-token"}
    return argparse.Namespace(**(values | overrides))


@pytest.fixture
def owner_env(monkeypatch):
    monkeypatch.setenv("DFTPS_OWNER_PASSWORD", PASSWORD)
    monkeypatch.setenv("DFTPS_OWNER_TOTP_SECRET", SECRET)


def test_make_owner_creates_one_owner_and_a_private_token_file(tmp_path, owner_env):
    store = FakeAuthStore()
    args = cli_args(tmp_path)
    asyncio.run(owner_cli.create(store, args))  # type: ignore[arg-type]

    assert store.record is not None and store.record.totp_secret == SECRET
    assert passwords.verify_password(store.record.password_hash, PASSWORD)
    token = args.token_file.read_text().strip()
    assert token.startswith(TOKEN_PREFIX) and token_hash(token) in store.api_tokens
    if os.name == "posix":
        assert stat.S_IMODE(args.token_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(args.token_file.parent.stat().st_mode) == 0o700

    with pytest.raises(owner_cli.OwnerError, match="only one"):
        asyncio.run(owner_cli.create(store, args))  # type: ignore[arg-type]


def test_from_env_refuses_a_weak_password_or_bad_secret(tmp_path, monkeypatch):
    store = FakeAuthStore()
    monkeypatch.setenv("DFTPS_OWNER_PASSWORD", "short")
    monkeypatch.setenv("DFTPS_OWNER_TOTP_SECRET", SECRET)
    with pytest.raises(owner_cli.OwnerError, match="at least 12"):
        asyncio.run(owner_cli.create(store, cli_args(tmp_path)))  # type: ignore[arg-type]
    monkeypatch.setenv("DFTPS_OWNER_PASSWORD", PASSWORD)
    monkeypatch.setenv("DFTPS_OWNER_TOTP_SECRET", "not base32!")
    with pytest.raises(owner_cli.OwnerError, match="base32"):
        asyncio.run(owner_cli.create(store, cli_args(tmp_path)))  # type: ignore[arg-type]
    assert store.record is None


def test_a_new_token_revokes_the_old_one_and_tightens_the_file(tmp_path, owner_env):
    store = FakeAuthStore()
    args = cli_args(tmp_path)
    asyncio.run(owner_cli.create(store, args))  # type: ignore[arg-type]
    old = args.token_file.read_text().strip()
    args.token_file.chmod(0o644)
    asyncio.run(owner_cli.new_token(store, args))  # type: ignore[arg-type]
    new = args.token_file.read_text().strip()
    assert new != old and list(store.api_tokens) == [token_hash(new)]
    if os.name == "posix":
        assert stat.S_IMODE(args.token_file.stat().st_mode) == 0o600


def test_a_new_password_signs_every_browser_out(tmp_path, owner_env, monkeypatch):
    store = FakeAuthStore()
    asyncio.run(owner_cli.create(store, cli_args(tmp_path)))  # type: ignore[arg-type]
    store.sessions[b"x" * 32] = None  # type: ignore[assignment]
    monkeypatch.setenv("DFTPS_OWNER_PASSWORD", "a whole new passphrase")
    asyncio.run(owner_cli.new_password(store, cli_args(tmp_path)))  # type: ignore[arg-type]
    assert passwords.verify_password(store.record.password_hash, "a whole new passphrase")
    assert store.sessions == {}


def test_reset_deletes_the_owner_and_the_token_file(tmp_path, owner_env):
    store = FakeAuthStore()
    args = cli_args(tmp_path)
    asyncio.run(owner_cli.create(store, args))  # type: ignore[arg-type]
    asyncio.run(owner_cli.reset(store, args))  # type: ignore[arg-type]
    assert store.record is None and store.api_tokens == {}
    assert not args.token_file.exists()


def test_the_command_reads_dotenv_like_compose_does(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "﻿# comment\nPOSTGRES_USER=alice\nexport POSTGRES_DB='books'\r\n"
        'POSTGRES_PASSWORD="p=ss word"\nnot a line\n=nokey\nPOSTGRES_PORT= 25432 \n',
        encoding="utf-8",
    )
    assert owner_cli.dotenv(env) == {
        "POSTGRES_USER": "alice",
        "POSTGRES_DB": "books",
        "POSTGRES_PASSWORD": "p=ss word",
        "POSTGRES_PORT": "25432",
    }
    assert owner_cli.dotenv(tmp_path / "missing") == {}


def test_database_errors_are_explained_in_plain_words():
    url = owner_cli.URL.create("postgresql+asyncpg", host="127.0.0.1", port=15432)
    assert "make up" in owner_cli.explain(OSError("Connection refused"), url)
    assert "127.0.0.1:15432" in owner_cli.explain(OSError("Connection refused"), url)
    assert "POSTGRES_PASSWORD" in owner_cli.explain(
        Exception('password authentication failed for user "fintech"'), url
    )
    assert "no sign-in tables" in owner_cli.explain(
        Exception('relation "auth.owner" does not exist'), url
    )


def test_owner_commands_are_in_the_audit_log_and_a_reset_keeps_it(tmp_path, owner_env):
    store = FakeAuthStore()
    args = cli_args(tmp_path)
    for command in (
        owner_cli.create,
        owner_cli.new_token,
        owner_cli.new_password,
        owner_cli.sign_out,
        owner_cli.reset,
    ):
        asyncio.run(command(store, args))  # type: ignore[arg-type]
    assert store.audit.events() == [
        "owner_created",
        "api_token_issued",
        "api_token_issued",
        "password_changed",
        "signed_out_everywhere",
        "owner_reset",
    ]
    assert asyncio.run(store.audit.verify()).intact
    assert PASSWORD not in "".join(entry.detail for entry in store.audit.chain)
