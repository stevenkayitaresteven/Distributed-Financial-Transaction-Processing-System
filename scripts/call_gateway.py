"""Call one gateway endpoint as the owner and print the JSON answer.

    python scripts/call_gateway.py GET /v1/exchange/status
    python scripts/call_gateway.py POST /v1/exchange/sync

Used by the ``make exchange-*`` targets.
"""

from __future__ import annotations

import argparse
import json
import sys

import httpx
from owner_token import MISSING, auth_headers


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("method", choices=["GET", "POST"])
    parser.add_argument("path", help="for example /v1/exchange/status")
    parser.add_argument("--base-url", default="http://localhost:8000")
    args = parser.parse_args()

    headers = auth_headers()
    if not headers:
        print(MISSING, file=sys.stderr)
        return 1
    try:
        response = httpx.request(
            args.method, args.base_url + args.path, headers=headers, timeout=30.0, trust_env=False
        )
    except httpx.HTTPError as exc:
        print(f"Cannot reach the gateway at {args.base_url}: {exc}. Is DFTPS up?", file=sys.stderr)
        return 1
    try:
        body = response.json()
    except ValueError:
        body = response.text
    print(json.dumps(body, indent=2) if not isinstance(body, str) else body)
    if response.status_code == 401:
        print("The gateway refused the API token. Get a new one: make owner-token", file=sys.stderr)
    return 0 if response.is_success else 1


if __name__ == "__main__":
    sys.exit(main())
