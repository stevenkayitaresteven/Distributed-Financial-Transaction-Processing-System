"""``make owner``: create DFTPS's one owner, and look after their credentials.

Runs on the owner's own computer, against the stack's Postgres on 127.0.0.1::

    make owner            create the owner: password, authenticator app, API token
    make owner-status     is there an owner, is sign-in paused, sessions, API token
    make owner-token      a new API token for scripts (the old one stops working)
    make owner-password   a new password (signs every browser out)
    make owner-signout    sign every browser out
    make owner-reset      delete the owner to start over (for example, a lost phone)

There is no web page for any of this, on purpose. Whoever can run these
commands already holds this computer and its ``.env``: they are the owner.

For CI, ``create --from-env`` reads ``DFTPS_OWNER_PASSWORD`` and
``DFTPS_OWNER_TOTP_SECRET`` instead of asking.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

try:
    import segno
    from sqlalchemy import URL
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from services.api_gateway.app.auth import passwords, totp
    from services.api_gateway.app.auth.service import (
        TOKEN_PREFIX,
        digest_id,
        new_secret_token,
        token_hash,
    )
    from services.api_gateway.app.auth.store import AuthStore
except ModuleNotFoundError as exc:  # an old .venv, from before the owner sign-in
    raise SystemExit(
        f"error: the Python package {exc.name!r} is not installed in this virtual "
        "environment. Run: make venv"
    ) from exc

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_TOKEN_FILE = REPO_ROOT / ".dftps" / "api-token"
CODE_TRIES = 3

BOLD, GREEN, YELLOW, RED, DIM, RESET = (
    ("\033[1m", "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[0m")
    if sys.stdout.isatty()
    else ("",) * 6
)


class OwnerError(Exception):
    """Something the owner can fix; printed without a traceback."""


def dotenv(path: Path = REPO_ROOT / ".env") -> dict[str, str]:
    """``KEY=value`` lines of ``.env``, read the way Docker Compose reads them, so the
    command finds the same database when it is run without ``make``."""
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return values
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, value = line.partition("=")
        if not sep or line.startswith("#") or not key.strip().isidentifier():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def setting(name: str, default: str) -> str:
    """The environment first (``make`` exports ``.env``), then ``.env``, then Compose's default."""
    return os.environ.get(name) or dotenv().get(name) or default


def database_url() -> str | URL:
    """``DATABASE_URL`` if set (inside a container), else the stack's Postgres as
    published on this computer, from the same ``POSTGRES_*`` values as ``.env``."""
    if url := os.environ.get("DATABASE_URL"):
        return url
    return URL.create(
        "postgresql+asyncpg",
        username=setting("POSTGRES_USER", "fintech"),
        password=setting("POSTGRES_PASSWORD", "fintech_dev_password"),
        host="127.0.0.1",
        port=int(setting("POSTGRES_PORT", "15432")),
        database=setting("POSTGRES_DB", "fintech"),
    )


def dashboard_url() -> str:
    return f"http://localhost:{setting('DASHBOARD_PORT', '3000')}"


def when(moment: datetime | None) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M %Z") if moment else "never"


def say(text: str = "") -> None:
    print(text, flush=True)


# ----------------------------------------------------------------- credentials
def ask_password() -> str:
    say(f"Choose a password: at least {passwords.MIN_LENGTH} characters. A passphrase of")
    say("several unrelated words is easy to type and hard to guess.")
    while True:
        first = getpass.getpass("New password: ")
        if problem := passwords.problem_with(first):
            say(f"{YELLOW}{problem}{RESET}")
            continue
        if getpass.getpass("The same again: ") != first:
            say(f"{YELLOW}They differ. Once more.{RESET}")
            continue
        return first


def env_password() -> str:
    password = os.environ.get("DFTPS_OWNER_PASSWORD", "")
    if not password:
        raise OwnerError("--from-env needs DFTPS_OWNER_PASSWORD.")
    if problem := passwords.problem_with(password):
        raise OwnerError(f"DFTPS_OWNER_PASSWORD: {problem}")
    return password


def env_totp_secret() -> str:
    secret = os.environ.get("DFTPS_OWNER_TOTP_SECRET", "").replace(" ", "").upper()
    if not secret:
        raise OwnerError("--from-env needs DFTPS_OWNER_TOTP_SECRET (base32).")
    try:
        totp.code_at_step(secret, 0)
    except ValueError as exc:
        raise OwnerError("DFTPS_OWNER_TOTP_SECRET is not valid base32.") from exc
    return secret


def set_up_authenticator() -> str:
    """Show a new secret as a QR code and check the owner's app reads it right."""
    secret = totp.new_secret()
    say()
    say(f"{BOLD}Now the authenticator app{RESET} (Google Authenticator, Microsoft")
    say("Authenticator, 1Password, Aegis, ...). Add an account and scan this code:")
    say()
    segno.make(totp.provisioning_uri(secret), error="m").terminal(compact=True)
    say()
    grouped = " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))
    say(f"No camera? Type this key into the app instead (time-based): {BOLD}{grouped}{RESET}")
    say(f"{DIM}It is shown this once. Do not save it anywhere else: the app is the copy.{RESET}")
    say()
    for attempt in range(1, CODE_TRIES + 1):
        code = input("The 6-digit code the app now shows: ")
        if totp.matching_step(secret, code) is not None:
            return secret
        if attempt < CODE_TRIES:
            say(
                f"{YELLOW}That code does not match. Check that the phone sets its clock "
                f"automatically, then try the code it shows now.{RESET}"
            )
    raise OwnerError("The app's codes did not match. Nothing was saved: run make owner again.")


def write_token(path: Path, token: str) -> None:
    """Save the API token so that only this computer's user can read it."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    # Created with mode 0600, so it is never readable by others, not even briefly.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(token + "\n")
    os.chmod(path, 0o600)  # in case the file was already there with wider access


async def issue_token(store: AuthStore, path: Path) -> None:
    token = new_secret_token(TOKEN_PREFIX)
    await store.replace_tokens(token_hash=token_hash(token), label="make owner")
    write_token(path, token)
    await store.audit.append(
        "api_token_issued", {"token": digest_id(token), "replaces_any_earlier": True}
    )


async def require_owner(store: AuthStore) -> None:
    if await store.owner() is None:
        raise OwnerError("There is no owner yet. Run: make owner")


def shown(path: Path) -> str:
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


# -------------------------------------------------------------------- commands
async def create(store: AuthStore, args: argparse.Namespace) -> None:
    if await store.owner() is not None:
        raise OwnerError(
            "There is already an owner, and DFTPS has only one.\n"
            "  make owner-status     see it\n"
            "  make owner-password   choose a new password\n"
            "  make owner-reset      delete it and start over (for example, a lost phone)"
        )
    if args.from_env:
        password, secret = env_password(), env_totp_secret()
    else:
        say(f"{BOLD}Creating the owner of DFTPS{RESET}: the only account, and it is yours.")
        say()
        password = ask_password()
        secret = set_up_authenticator()

    password_hash = await asyncio.to_thread(passwords.hash_password, password)
    if not await store.create_owner(password_hash=password_hash, totp_secret=secret):
        raise OwnerError("Another owner was created at the same moment. Run: make owner-status")
    await store.audit.append("owner_created", {"by": "make owner"})
    await issue_token(store, args.token_file)

    say()
    say(f"{GREEN}{BOLD}You are the owner of DFTPS.{RESET}")
    say(f"  Dashboard: open {dashboard_url()} and sign in with the password and the app's code.")
    say(f"  Scripts (make verify, make seed, ...) use the API token in {shown(args.token_file)}.")
    say("  Keep that file private; make owner-token replaces it.")


async def status(store: AuthStore, args: argparse.Namespace) -> None:
    record = await store.owner()
    if record is None:
        say("No owner yet. Run: make owner")
        return
    now = datetime.now(UTC)
    say(f"{BOLD}Owner{RESET}          created {when(record.created_at)}")
    say(f"Last sign-in   {when(record.last_login_at)}")
    if record.locked_until is not None and record.locked_until > now:
        say(
            f"{RED}Sign-in paused{RESET} until {when(record.locked_until)} after "
            f"{record.failed_logins} wrong attempts (make owner-password lifts it)"
        )
    elif record.failed_logins:
        say(f"{YELLOW}Wrong attempts since the last sign-in: {record.failed_logins}{RESET}")
    say(f"Browsers signed in   {await store.count_sessions(now)}")
    tokens = await store.tokens()
    if not tokens:
        say("API token      none (make owner-token)")
    for token in tokens:
        say(f"API token      made {when(token.created_at)}, last used {when(token.last_used_at)}")
    try:
        saved = args.token_file.read_text().strip()
    except FileNotFoundError:
        say(f"Token file     {YELLOW}missing{RESET}: {shown(args.token_file)} (make owner-token)")
    else:
        valid = bool(saved) and await store.token(token_hash(saved)) is not None
        state = f"{GREEN}valid{RESET}" if valid else f"{RED}revoked{RESET} (make owner-token)"
        say(f"Token file     {shown(args.token_file)}: {state}")


async def new_token(store: AuthStore, args: argparse.Namespace) -> None:
    await require_owner(store)
    await issue_token(store, args.token_file)
    say(f"New API token in {shown(args.token_file)}. The old one no longer works.")


async def new_password(store: AuthStore, args: argparse.Namespace) -> None:
    await require_owner(store)
    password = env_password() if args.from_env else ask_password()
    password_hash = await asyncio.to_thread(passwords.hash_password, password)
    await store.set_password(password_hash=password_hash, now=datetime.now(UTC))
    await store.audit.append("password_changed", {"sessions_ended": True})
    say("Password changed. Every browser is signed out; sign in again with the new one.")


async def sign_out(store: AuthStore, args: argparse.Namespace) -> None:
    await require_owner(store)
    await store.delete_sessions()
    await store.audit.append("signed_out_everywhere", {})
    say("Every browser is signed out. (The API token still works: make owner-token replaces it.)")


async def reset(store: AuthStore, args: argparse.Namespace) -> None:
    await require_owner(store)
    if not args.yes:
        say("This deletes the owner: password, authenticator, sessions and API token.")
        say("DFTPS's data stays. You then create the owner again with: make owner")
        answer = await asyncio.to_thread(input, 'Type "reset" to go ahead: ')
        if answer.strip() != "reset":
            raise OwnerError("Nothing was changed.")
    await store.delete_owner()
    args.token_file.unlink(missing_ok=True)
    await store.audit.append("owner_reset", {"kept": "this audit log"})
    say("The owner is deleted. Create a new one with: make owner")


COMMANDS: dict[str, Callable[[AuthStore, argparse.Namespace], Awaitable[None]]] = {
    "create": create,
    "status": status,
    "token": new_token,
    "password": new_password,
    "signout": sign_out,
    "reset": reset,
}


# ------------------------------------------------------------------------ main
def explain(exc: BaseException, url: str | URL) -> str:
    where = f"{url.host}:{url.port}" if isinstance(url, URL) else "DATABASE_URL"
    text = str(exc)
    if "does not exist" in text and ("relation" in text or "schema" in text):
        return "The database has no sign-in tables yet. Start DFTPS first: make up"
    if "password authentication failed" in text:
        return f"The database at {where} refused the password: check POSTGRES_PASSWORD in .env."
    return f"Cannot reach DFTPS's database at {where}. Is DFTPS running? Start it with: make up"


async def run(args: argparse.Namespace) -> None:
    url = database_url()
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        await COMMANDS[args.command](AuthStore(engine), args)
    except (OSError, DBAPIError) as exc:
        raise OwnerError(explain(exc, url)) from exc
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="make owner",
        description="Create and look after DFTPS's one owner account.",
    )
    parser.add_argument("command", choices=sorted(COMMANDS), nargs="?", default="create")
    parser.add_argument(
        "--from-env",
        action="store_true",
        help="create/password: read DFTPS_OWNER_PASSWORD (and DFTPS_OWNER_TOTP_SECRET) "
        "instead of asking (for CI)",
    )
    parser.add_argument("--yes", action="store_true", help="reset: do not ask to confirm")
    parser.add_argument(
        "--token-file",
        type=Path,
        default=Path(os.environ.get("DFTPS_API_TOKEN_FILE", DEFAULT_TOKEN_FILE)),
        help="where the API token is written (default: .dftps/api-token)",
    )
    args = parser.parse_args(argv)
    try:
        asyncio.run(run(args))
    except OwnerError as exc:
        print(f"{RED}{exc}{RESET}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Nothing more was changed.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
