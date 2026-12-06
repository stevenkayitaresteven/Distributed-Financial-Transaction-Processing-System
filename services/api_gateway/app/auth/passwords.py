"""The owner's password: Argon2id (RFC 9106), through argon2-cffi.

argon2-cffi binds the reference C implementation of Argon2, the winner of the
Password Hashing Competition. Its defaults follow RFC 9106's second
recommended option: 3 passes over 64 MiB with 4 lanes, a 16-byte random salt
and a 32-byte tag, stored as one PHC string (``$argon2id$v=19$m=65536,t=3,p=4$...``).
Memory-hard: guessing on GPUs or ASICs costs as much memory as it does here.
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH = 12
MAX_LENGTH = 1024  # Argon2 accepts more, but nobody types this much; caps the work per attempt

_hasher = PasswordHasher()


def problem_with(password: str) -> str | None:
    """Why a new password is not acceptable, or None."""
    if len(password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if len(password) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters."
    if len(set(password)) < 4:
        return "Use more than a few different characters."
    return None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    if len(password) > MAX_LENGTH:
        return False
    try:
        return _hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    """True when the hash was made with weaker parameters than today's defaults."""
    return _hasher.check_needs_rehash(stored_hash)
