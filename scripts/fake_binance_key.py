#!/usr/bin/env python3
"""Give the signer an Ed25519 key for the FAKE Binance: made, registered, unlocked.

``make up-fake-binance`` (and CI) runs this once the stack is up. It is
idempotent: an existing fake key is reused (the fake derives the API key from
the public key, so even a restarted fake still knows it), and a locked one is
unlocked. The signer keeps this key in its own files (docker-compose.fake-binance.yml),
apart from a real Binance key, which this never touches.

The passphrase below seals a key for an offline fake that holds play money. It
is not a secret, and the key is useless on the real Binance, which has never
seen its public key.

    python scripts/fake_binance_key.py --compose "docker compose -f docker-compose.yml \\
        -f docker-compose.fake-binance.yml"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
import urllib.request

PASSPHRASE = "fake-binance-play-money-only"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--compose",
        default="docker compose -f docker-compose.yml -f docker-compose.fake-binance.yml",
    )
    parser.add_argument("--fake-url", default="http://localhost:9000")
    args = parser.parse_args()
    compose = shlex.split(args.compose)
    mode = os.environ.get("FAKE_BINANCE_MODE", "testnet")

    def signer(*command: str, **env: str) -> subprocess.CompletedProcess[str]:
        options = [f"--env={name}={value}" for name, value in env.items()]
        return subprocess.run(
            [*compose, "exec", "-T", *options, "signer", "dftps-signer", *command],
            capture_output=True,
            text=True,
            check=False,
        )

    def fail(step: str, result: subprocess.CompletedProcess[str]) -> int:
        print(f"fake Binance key: {step} failed:\n{result.stderr.strip()}", file=sys.stderr)
        return 1

    status = signer("status", "--json")
    if status.returncode != 0:
        return fail("asking the signer", status)
    key = json.loads(status.stdout).get("key")
    if key and key.get("environment") == mode and key.get("key_type") == "ed25519":
        pem = key["public_key_pem"]
    else:
        made = signer(
            "new-key", "--from-env", "--replace", "--environment", mode,
            SIGNER_PASSPHRASE=PASSPHRASE,
        )  # fmt: skip
        if made.returncode != 0:
            return fail("making the key", made)
        pem, key = made.stdout, None

    # The fake's "Register Public Key": the API key for this public key.
    request = urllib.request.Request(
        f"{args.fake_url}/fake/api-keys",
        data=json.dumps({"public_key_pem": pem}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        api_key = json.load(response)["api_key"]

    fingerprint = hashlib.sha256(api_key.encode()).hexdigest()[:16]
    if not key or key.get("api_key_fingerprint") != fingerprint:
        added = signer(
            "set-api-key", "--from-env", SIGNER_PASSPHRASE=PASSPHRASE, BINANCE_API_KEY=api_key
        )
        if added.returncode != 0:
            return fail("adding the API key (make binance-key-delete, then run this again)", added)

    if json.loads(signer("status", "--json").stdout).get("locked", True):
        unlocked = signer("unlock", "--from-env", SIGNER_PASSPHRASE=PASSPHRASE)
        if unlocked.returncode != 0:
            return fail("unlocking", unlocked)
    print(f"Fake Binance key: Ed25519, API key {fingerprint}, unlocked (fake {mode}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
