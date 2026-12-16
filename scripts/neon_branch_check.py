"""Neon Step 3 branch-isolation proof (real Neon dev vs production branches).

Requires real Neon branch URLs in ``.env``:
    NEON_DEV_DATABASE_URL=...
    NEON_PRODUCTION_DATABASE_URL=...

What it proves (parameterized SQL only; fragments are trusted AWS-style branches):
1. Both configured URLs are Neon hosts (``*.neon.tech``) and connect directly.
2. On the Neon ``dev`` branch: delete ticket 1004 and its two ticket_events.
   ``counts`` on dev becomes tickets 3 / ticket_events 4, while the
   ``production`` branch still shows tickets 4 / ticket_events 6.
3. Restore the deleted dev rows (so the branch is left unchanged).

Usage:
    python scripts/neon_branch_check.py            # check configuration only
    python scripts/neon_branch_check.py --execute  # run the isolation proof
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sukoon import db  # noqa: E402
from sukoon.config import ConfigError, load_database_url  # noqa: E402
from sukoon.repository import SukoonRepository  # noqa: E402

TICKET_ID = 1004

SELECT_TICKET = """
SELECT id, customer_id, category, status, priority, summary, outage_id, created_at, updated_at
FROM tickets
WHERE id = %s
"""
SELECT_EVENTS_FOR_TICKET = """
SELECT id, ticket_id, at, kind, note
FROM ticket_events
WHERE ticket_id = %s
ORDER BY id
"""
DELETE_EVENTS_FOR_TICKET = "DELETE FROM ticket_events WHERE ticket_id = %s"
DELETE_TICKET = "DELETE FROM tickets WHERE id = %s"
RESTORE_TICKET = """
INSERT INTO tickets
    (id, customer_id, category, status, priority, summary, outage_id, created_at, updated_at)
OVERRIDING SYSTEM VALUE
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
"""
RESTORE_EVENT = """
INSERT INTO ticket_events (id, ticket_id, at, kind, note)
OVERRIDING SYSTEM VALUE
VALUES (%s, %s, %s, %s, %s)
"""
SELECT_COUNTS = """
SELECT
    (SELECT count(*) FROM customers) AS customers,
    (SELECT count(*) FROM outages) AS outages,
    (SELECT count(*) FROM tickets) AS tickets,
    (SELECT count(*) FROM ticket_events) AS ticket_events,
    (SELECT count(*) FROM credits) AS credits
"""


class BranchCheckError(RuntimeError):
    pass


def _counts_on(url: str) -> dict[str, int]:
    with db.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(SELECT_COUNTS)
            row = cur.fetchone() or {}
    return {key: int(row[key]) for key in ("customers", "outages", "tickets", "ticket_events", "credits")}


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _require_neon(url: str, label: str) -> str:
    host = _host(url)
    if not host.endswith(".neon.tech"):
        raise BranchCheckError(
            f"{label} is not a Neon host; real Neon branch verification requires *.neon.tech"
        )
    return host


def run_branch_proof(dev_url: str, production_url: str, emit=print) -> bool:
    dev_host = _require_neon(dev_url, "NEON_DEV_DATABASE_URL")
    prod_host = _require_neon(production_url, "NEON_PRODUCTION_DATABASE_URL")
    if dev_host == prod_host:
        raise BranchCheckError("dev and production URLs point to the same Neon endpoint")
    emit(f"Neon hosts differ: dev={dev_host} production={prod_host}")

    prod_before = _counts_on(production_url)
    dev_before = _counts_on(dev_url)
    emit(f"before dev={dev_before}")
    emit(f"before production={prod_before}")
    if prod_before != {"customers": 8, "outages": 2, "tickets": 4, "ticket_events": 6, "credits": 0}:
        raise BranchCheckError("production branch does not match the canonical 8/2/4/6/0 seed")
    if dev_before != prod_before:
        raise BranchCheckError("dev branch does not start from the same canonical data as production")

    snapshot_ticket = None
    snapshot_events: list[dict] = []
    with db.connect(dev_url) as conn:
        with conn.cursor() as cur:
            cur.execute(SELECT_TICKET, (TICKET_ID,))
            snapshot_ticket = cur.fetchone()
            cur.execute(SELECT_EVENTS_FOR_TICKET, (TICKET_ID,))
            snapshot_events = list(cur.fetchall() or [])
    if snapshot_ticket is None:
        raise BranchCheckError("ticket 1004 not found on dev branch")
    emit(f"dev ticket 1004 found with events={len(snapshot_events)}")
    if len(snapshot_events) != 2:
        raise BranchCheckError("expected exactly two ticket_events for ticket 1004")

    try:
        with db.connect(dev_url) as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(DELETE_EVENTS_FOR_TICKET, (TICKET_ID,))
                    deleted_events = cur.rowcount
                    cur.execute(DELETE_TICKET, (TICKET_ID,))
                    deleted_ticket = cur.rowcount
        emit(f"dev deleted ticket 1004 rows={deleted_ticket} events={deleted_events}")

        dev_after_delete = _counts_on(dev_url)
        prod_after_delete = _counts_on(production_url)
        emit(f"after-delete dev={dev_after_delete}")
        emit(f"after-delete production={prod_after_delete}")
        isolated = (
            dev_after_delete["tickets"] == 3
            and dev_after_delete["ticket_events"] == 4
            and prod_after_delete["tickets"] == 4
            and prod_after_delete["ticket_events"] == 6
        )
        emit(f"branch_isolation={'PASS' if isolated else 'FAIL'}")
    finally:
        with db.connect(dev_url) as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        RESTORE_TICKET,
                        (
                            snapshot_ticket["id"],
                            snapshot_ticket["customer_id"],
                            snapshot_ticket["category"],
                            snapshot_ticket["status"],
                            snapshot_ticket["priority"],
                            snapshot_ticket["summary"],
                            snapshot_ticket["outage_id"],
                            snapshot_ticket["created_at"],
                            snapshot_ticket["updated_at"],
                        ),
                    )
                    for event in snapshot_events:
                        cur.execute(
                            RESTORE_EVENT,
                            (
                                event["id"],
                                event["ticket_id"],
                                event["at"],
                                event["kind"],
                                event["note"],
                            ),
                        )
        dev_restored = _counts_on(dev_url)
        emit(f"dev restored={dev_restored}")
        if dev_restored != dev_before:
            raise BranchCheckError("dev branch was not restored to its original counts")
    return isolated


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Neon dev vs production branch isolation proof")
    parser.add_argument("--execute", action="store_true", help="Run the destructive dev-only proof")
    args = parser.parse_args(argv)

    try:
        dev_url = load_database_url(profile="dev", env_file=ROOT / ".env")
    except ConfigError as exc:
        print(f"BLOCKED BY EXTERNAL CREDENTIAL: {exc}")
        print("Needed: NEON_DEV_DATABASE_URL (Neon dev branch direct connection string).")
        return 2
    try:
        production_url = load_database_url(profile="production", env_file=ROOT / ".env")
    except ConfigError as exc:
        print(f"BLOCKED BY EXTERNAL CREDENTIAL: {exc}")
        print("Needed: NEON_PRODUCTION_DATABASE_URL (Neon production branch direct connection string).")
        return 2
    # Both must be explicitly Neon; refuse silently falling back to local DATABASE_URL.
    try:
        _require_neon(dev_url, "NEON_DEV_DATABASE_URL")
        _require_neon(production_url, "NEON_PRODUCTION_DATABASE_URL")
    except BranchCheckError as exc:
        print(f"BLOCKED BY EXTERNAL CREDENTIAL: {exc}")
        return 2
    if not args.execute:
        try:
            dev_counts = _counts_on(dev_url)
            prod_counts = _counts_on(production_url)
        except Exception as exc:  # noqa: BLE001 - sanitized
            print(f"Neon connectivity check failed: {type(exc).__name__}")
            return 1
        print(f"Neon dev/production credentials present; dev={dev_counts} production={prod_counts}")
        print("Re-run with --execute to run the Step 3 delete/verify/restore proof.")
        return 0
    try:
        ok = run_branch_proof(dev_url, production_url)
    except BranchCheckError as exc:
        print(f"Neon branch proof failed: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001 - sanitized
        print(f"Neon branch proof failed: {type(exc).__name__}")
        return 1
    print("Step 3 Neon branch isolation proof: " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
