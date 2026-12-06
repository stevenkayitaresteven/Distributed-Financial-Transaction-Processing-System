"""Time-based one-time passwords (RFC 6238), as every authenticator app makes them.

HMAC-SHA1 over a 30-second counter, 6 digits: the parameters Google
Authenticator, Microsoft Authenticator, 1Password, Aegis and others assume when
they scan an ``otpauth://`` QR code. SHA-1's collision weakness does not apply
to HMAC, and RFC 6238 still specifies it as the default.

Only the standard library is used: ``hmac`` and ``hashlib`` (OpenSSL).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

PERIOD_SECONDS = 30
DIGITS = 6
SECRET_BYTES = 20  # 160 bits, the size RFC 4226 recommends for HMAC-SHA1
# Accept the code of the step before and after the current one: phone clocks drift.
DRIFT_STEPS = 1


def new_secret() -> str:
    """A fresh shared secret, base32 without padding (what authenticator apps expect)."""
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    cleaned = secret.replace(" ", "").upper()
    return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))


def step_at(unix_time: float) -> int:
    return int(unix_time // PERIOD_SECONDS)


def code_at_step(secret: str, step: int, *, digits: int = DIGITS) -> str:
    """HOTP (RFC 4226) of the step counter: the dynamic truncation of HMAC-SHA1."""
    digest = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**digits).zfill(digits)


def matching_step(
    secret: str, code: str, *, now: float | None = None, after_step: int = -1
) -> int | None:
    """The time step whose code is ``code``, if it is within the drift window and
    later than ``after_step`` (a code is accepted once: RFC 6238 section 5.2)."""
    code = code.strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    current = step_at(time.time() if now is None else now)
    found = None
    # Check every candidate, so the time taken does not depend on which matched.
    for step in range(current - DRIFT_STEPS, current + DRIFT_STEPS + 1):
        if hmac.compare_digest(code_at_step(secret, step), code) and step > after_step:
            found = step
    return found


def provisioning_uri(secret: str, *, account: str = "owner", issuer: str = "DFTPS") -> str:
    """The ``otpauth://`` URI an authenticator app reads from a QR code."""
    label = quote(f"{issuer}:{account}")
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": PERIOD_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"
