"""The owner's credentials (PostgreSQL schema ``auth``, owned by the gateway).

DFTPS has exactly one user, its owner: the ``owner`` table holds at most one
row (its primary key can only be 1), and nothing in the API creates it. Only
the ``make owner`` command, run on the owner's own machine, does.

``audit_log`` is the owner's sign-in history as a hash chain
(shared/utilities/audit_chain.py): append-only, and any change to an entry
shows. Resetting the owner keeps it.

Session and API tokens are stored as SHA-256 hashes: a copy of this database
does not let anyone sign in. They are random 256-bit values, so a fast hash is
enough (unlike the password, which needs Argon2id because people choose it).
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    String,
    Table,
    Text,
    func,
)

from shared.utilities.audit_chain import audit_log_table

SCHEMA = "auth"

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)

owner = Table(
    "owner",
    metadata,
    Column("id", SmallInteger, primary_key=True, server_default="1"),
    Column("password_hash", Text, nullable=False),
    Column("totp_secret", Text, nullable=False),
    # The last time step whose code signed in: a code is accepted only once.
    Column("totp_last_step", BigInteger, nullable=False, server_default="0"),
    Column("failed_logins", Integer, nullable=False, server_default="0"),
    Column("locked_until", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column(
        "password_changed_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
    Column("last_login_at", DateTime(timezone=True)),
    CheckConstraint("id = 1", name="single_owner"),
)

sessions = Table(
    "sessions",
    metadata,
    Column("token_hash", LargeBinary(32), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("last_seen_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("client_ip", String(64)),
    Column("user_agent", String(300)),
)

api_tokens = Table(
    "api_tokens",
    metadata,
    Column("token_hash", LargeBinary(32), primary_key=True),
    Column("label", String(100), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("last_used_at", DateTime(timezone=True)),
)

audit_log = audit_log_table(metadata)
