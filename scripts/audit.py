#!/usr/bin/env python3
"""``make audit``: check DFTPS's three audit logs in full, and keep their heads.

* ``owner``: sign-ins, failed attempts, sign-outs, password and token changes
  (PostgreSQL ``auth.audit_log``);
* ``exchange``: what the Binance mirror did: key and lock changes, sync
  outcomes, new activity, reconciliation (``exchange.audit_log``);
* ``signer``: what dftps-signer did with the Binance key (its key-use log).

Each is a hash chain (shared/utilities/audit_chain.py). This checks every
entry of each, here, with one verifier for all three. A chain only shows a
change made *inside* it; someone able to rewrite a whole log could recompute
every hash. So each run also writes the chains' heads (newest seq and hash) to
``.dftps/audit-anchors.jsonl`` and checks the heads written by earlier runs are
still there, unchanged. For more, copy the printed heads somewhere off this
computer now and then: a later rewrite cannot match them.

Exit status 0 if every chain is intact and every earlier head is still in it.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shared.utilities.audit_chain import verify  # noqa: E402

ANCHORS = ROOT / ".dftps" / "audit-anchors.jsonl"
TABLES = {"owner": "auth.audit_log", "exchange": "exchange.audit_log"}
SIGNER_TAIL = 1_000_000_000

GREEN, RED, YELLOW, BOLD, RESET = (
    ("\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[0m") if sys.stdout.isatty() else ("",) * 5
)


class Unreadable(Exception):
    pass


def run(command: list[str]) -> str:
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise Unreadable(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "?")
    return result.stdout


def database_chain(compose: list[str], table: str) -> list[dict[str, Any]]:
    query = (
        f"SELECT row_to_json(t) FROM (SELECT seq, at, event, detail, prev, hash FROM {table} "
        "ORDER BY seq) t"
    )
    output = run(
        [
            *compose,
            "exec",
            "-T",
            "postgres",
            "sh",
            "-c",
            f'psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
            f"-c {shlex.quote(query)}",
        ]
    )
    return [json.loads(line) for line in output.splitlines() if line.strip()]


def signer_chain(compose: list[str]) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    running = run([*compose, "ps", "--status", "running", "--quiet", "signer"]).strip()
    signer = (
        [*compose, "exec", "-T", "signer"]
        if running
        else [*compose, "run", "--rm", "--no-deps", "-T", "--entrypoint", "env", "signer"]
    )
    # The fake Binance's key keeps a log of its own (docker-compose.fake-binance.yml).
    try:
        path = run([*signer, "printenv", "SIGNER_AUDIT_FILE"]).strip()
    except Unreadable:
        path = ""
    name = f"signer:{Path(path).name}" if path else "signer"
    printed = run([*signer, "dftps-signer", "audit", "--json", "--tail", str(SIGNER_TAIL)])
    answer = json.loads(printed)
    return name, answer["entries"], answer["chain"]


def load_anchors() -> list[dict[str, Any]]:
    if not ANCHORS.exists():
        return []
    return [json.loads(line) for line in ANCHORS.read_text().splitlines() if line.strip()]


def check_anchors(
    name: str, entries: list[dict[str, Any]], anchors: list[dict[str, Any]]
) -> list[str]:
    mine = [anchor for anchor in anchors if anchor["chain"] == name]
    if mine and not entries:
        last = mine[-1]
        return [
            f"the log is empty, yet it had {last['seq']} entries on {last['anchored_at']}. "
            "Expected only if DFTPS's volumes were deleted (make clean deletes the database's "
            "logs, docker compose down -v all three); then move .dftps/audit-anchors.jsonl aside"
        ]
    by_seq = {int(entry["seq"]): entry["hash"] for entry in entries}
    problems = []
    for anchor in mine:
        found = by_seq.get(int(anchor["seq"]))
        if found is None:
            problems.append(
                f"entry {anchor['seq']}, there on {anchor['anchored_at']}, is gone: "
                "entries were removed"
            )
        elif found != anchor["hash"]:
            problems.append(
                f"entry {anchor['seq']} is not the one there on {anchor['anchored_at']}: "
                "the log was rewritten"
            )
    return problems


def read_chains(compose: list[str]):
    """(name, entries, the signer's own check or None), or (name, None, why not)."""
    for name, table in TABLES.items():
        try:
            yield name, database_chain(compose, table), None
        except (Unreadable, ValueError) as exc:
            yield name, None, str(exc)
    try:
        yield signer_chain(compose)
    except (Unreadable, ValueError, KeyError) as exc:
        yield "signer", None, str(exc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--compose", default="docker compose")
    args = parser.parse_args()

    anchors = load_anchors()
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    heads: dict[str, dict[str, Any]] = {}
    new_anchors: list[dict[str, Any]] = []
    ok = True

    chains = list(read_chains(shlex.split(args.compose)))
    width = max(len(name) for name, _, _ in chains)
    for name, entries, extra in chains:
        if entries is None:
            print(f"{YELLOW}{name:<{width}}{RESET} not checked: {extra} (is DFTPS up? make up)")
            ok = False
            continue
        result = verify(entries)
        problems = [] if result.intact else [f"entry {result.first_bad_seq}: {result.problem}"]
        if isinstance(extra, dict) and extra.get("intact") != result.intact:
            problems.append("the signer's own check disagrees with this one")
        problems += check_anchors(name, entries, anchors)
        if problems:
            ok = False
            print(f"{RED}{BOLD}{name:<{width}} CHANGED{RESET}  {result.entries} entries")
            for problem in problems:
                print(f"          {RED}{problem}{RESET}")
            continue
        print(
            f"{GREEN}{name:<{width}} intact{RESET}  {result.entries:>7} entries  head "
            f"{result.head[:16]}..."
        )
        if not entries:
            continue
        head = {"chain": name, "seq": result.entries, "hash": result.head, "anchored_at": now}
        heads[name] = head
        last = next((a for a in reversed(anchors) if a["chain"] == name), None)
        if last is None or last["hash"] != result.head:
            new_anchors.append(head)

    if new_anchors:
        ANCHORS.parent.mkdir(mode=0o700, exist_ok=True)
        with ANCHORS.open("a") as file:
            for anchor in new_anchors:
                file.write(json.dumps(anchor) + "\n")
    print()
    if not ok:
        print(f"{RED}{BOLD}Something in DFTPS's audit logs needs a look (above).{RESET}")
        return 1
    print(f"Heads kept in {ANCHORS.relative_to(ROOT)}; the next make audit checks them.")
    print("To catch even a rewrite of everything, keep these lines off this computer too:")
    for head in heads.values():
        print(f"  {head['chain']} {head['seq']} {head['hash']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
