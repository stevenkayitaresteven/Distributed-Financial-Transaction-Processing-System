"""The audit logs' hash chain (shared/utilities/audit_chain.py), and that it is the
very format of dftps-signer's key-use log, checked both ways."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace

import pytest

from shared.utilities.audit_chain import (
    GENESIS_HEX,
    MemoryAuditLog,
    canonical_detail,
    entry_hash,
    now_at,
    verify,
    verify_tail,
)
from tests.unit.test_signer_client import BINARY

# Written by dftps-signer (Rust) itself: `new-key` with no daemon running records the
# key change straight into the log. Its public key is a throwaway, made for this test.
RUST_LINE = (
    '{"seq":1,"at":"2026-12-06T10:52:29.811Z","event":"key_changed","detail":{"change":'
    '"created","key":{"api_key_fingerprint":null,"environment":"testnet","key_type":"ed25519",'
    '"public_key_pem":"-----BEGIN PUBLIC KEY-----\\nMCowBQYDK2VwAyEAcS9PiuWxdYnvTFO0oc8+xA1lLwN'
    'gx6x6CdBOP5/spRM=\\n-----END PUBLIC KEY-----\\n"}},"prev":"' + GENESIS_HEX + '","hash":'
    '"d30734544ad879e8e3bf81be5cddff887f5d151ddf6bf2af9c951aad0951fa5d"}'
)


def test_an_entry_written_by_the_rust_signer_verifies_here():
    entry = json.loads(RUST_LINE)
    result = verify([entry])
    assert result.intact and result.head == entry["hash"]
    entry["detail"]["change"] = "replaced"
    assert not verify([entry]).intact


def test_timestamps_are_spelled_like_the_signers():
    assert now_at(lambda: 1_765_015_949.811) == "2025-12-06T10:12:29.811Z"


def test_detail_is_canonical_json_and_holds_no_floats():
    detail = {"b": 1, "a": {"z": [1, "é", None], "y": True}, "q": 'say "hi"\n\x01/'}
    assert canonical_detail(detail) == (
        '{"a":{"y":true,"z":[1,"é",null]},"b":1,"q":"say \\"hi\\"\\n\\u0001/"}'
    )
    with pytest.raises(TypeError, match="float"):
        canonical_detail({"amount": 0.1})


async def test_a_chain_verifies_and_shows_every_kind_of_change_where_it_is():
    log = MemoryAuditLog()
    for event in ("signed_in", "sign_in_failed", "signed_out", "password_changed"):
        await log.append(event, {"client_ip": "127.0.0.1"})
    assert (await log.verify()).intact
    chain = log.chain

    edited = [*chain]
    edited[1] = replace(chain[1], detail=canonical_detail({"client_ip": "10.0.0.9"}))
    assert verify(edited).first_bad_seq == 2

    rehashed = [*chain]  # a changed entry with a recomputed hash breaks the next link
    rehashed[1] = replace(chain[1], event="signed_in")
    rehashed[1] = replace(
        rehashed[1],
        hash=entry_hash(
            bytes.fromhex(rehashed[1].prev), 2, rehashed[1].at, "signed_in", rehashed[1].detail
        ).hex(),
    )
    result = verify(rehashed)
    assert (result.intact, result.first_bad_seq) == (False, 3)

    assert verify([chain[0], chain[2], chain[3]]).first_bad_seq == 3  # one removed
    assert verify([chain[1], chain[0], *chain[2:]]).first_bad_seq == 2  # reordered
    assert not verify(chain[1:]).intact  # the start cut off
    assert verify_tail(chain[1:]).intact  # ...which is fine for a tail on its own
    assert not verify_tail([chain[1], chain[3]]).intact


@pytest.mark.skipif(BINARY is None, reason="build the signer first: cargo build (in signer/)")
async def test_the_rust_signer_verifies_a_chain_written_here(tmp_path):
    log = MemoryAuditLog()
    await log.append("signed_in", {"client_ip": "127.0.0.1", "user_agent": 'Firefox "ESR"\t/é'})
    await log.append("sync_outcome", {"outcome": "LOCKED", "nested": {"b": [1, None], "a": False}})
    path = tmp_path / "key-use.log"
    path.write_text("".join(json.dumps(entry.as_dict()) + "\n" for entry in log.chain))
    env = {**os.environ, "SIGNER_AUDIT_FILE": str(path), "SIGNER_KEY_FILE": str(tmp_path / "k")}

    def rust_check() -> dict:
        result = subprocess.run(
            [str(BINARY), "audit", "--json"], env=env, capture_output=True, text=True
        )
        return json.loads(result.stdout)["chain"]

    checked = rust_check()
    assert checked["intact"] and checked["head"] == log.chain[-1].hash
    path.write_text(path.read_text().replace("LOCKED", "OK"))
    assert rust_check()["first_bad_seq"] == 2
