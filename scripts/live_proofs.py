"""Live Neon dev branch proofs: injection, ownership, ETA, concurrency, rollback.

Runs against the real Neon ``dev`` branch only and refuses production. It
mutates synthetic app rows (creates tickets) and performs one rolled-back
transaction; reset the dev branch afterwards with:

    .venv\\Scripts\\python.exe scripts\\init_db.py --profile dev

No secrets or connection strings are printed.

Usage:
    .venv\\Scripts\\python.exe scripts\\live_proofs.py
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sukoon.config import (  # noqa: E402
    ConfigError,
    load_database_url,
    load_settings,
)
from sukoon.db import connect  # noqa: E402
from sukoon.repository import SukoonRepository  # noqa: E402
from sukoon.time_travel import TimeTravelError, ensure_dev_database  # noqa: E402
from sukoon.tools import (  # noqa: E402
    TICKET_NOT_FOUND_MESSAGE,
    get_ticket_status_impl,
    open_ticket_impl,
)

EXPECTED_SEED_COUNTS = {
    "customers": 8,
    "outages": 2,
    "tickets": 4,
    "ticket_events": 6,
    "credits": 0,
}


def _production_url() -> str | None:
    try:
        return load_database_url(profile="production")
    except ConfigError:
        return None


def _events_for_ticket(dev_url: str, ticket_id: int) -> list[dict]:
    with connect(dev_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select id, ticket_id, kind, note from ticket_events "
                "where ticket_id = %s order by id",
                (ticket_id,),
            )
            return [dict(row) for row in cur.fetchall() or []]


def main() -> int:
    try:
        settings = load_settings()
        dev_url = load_database_url(profile="dev")
        prod_url = _production_url()
        ensure_dev_database(dev_url, prod_url)
        if prod_url and settings.database_url.get_secret_value().strip() == prod_url.strip():
            raise TimeTravelError("DATABASE_URL points at production; refusing live proofs.")
    except (ConfigError, TimeTravelError) as exc:
        print(f"REFUSED: {type(exc).__name__}: {exc}")
        return 2

    repository = SukoonRepository.from_url(dev_url)
    print("live_proofs database_profile=dev")

    before = repository.count_rows()
    assert before == EXPECTED_SEED_COUNTS, f"expected canonical seed, got {before}"
    print(f"canonical_counts=PASS {before}")

    # -- SQL injection string -------------------------------------------------
    injection = "x'; drop table tickets; --"
    found = repository.find_customer_by_phone(injection)
    after_injection = repository.count_rows()
    assert found is None
    assert after_injection == before
    print(f"sql_injection_finds_nothing=PASS injection={injection!r} found=None counts={after_injection}")

    # -- Ownership ------------------------------------------------------------
    denied = get_ticket_status_impl(repository, 3, 1003, "Asia/Karachi")
    assert denied == TICKET_NOT_FOUND_MESSAGE
    assert "1003" not in denied and "Charged twice" not in denied
    allowed = get_ticket_status_impl(repository, 7, 1003, "Asia/Karachi")
    assert "Ticket #1003" in allowed
    assert "Charged twice this month." in allowed
    print("ownership_customer3_1003=PASS polite_not_found")
    print("ownership_customer7_1003=PASS " + allowed.splitlines()[0])

    # -- Open ticket + outage link + DB ETA + reuse ---------------------------
    result = open_ticket_impl(
        repository,
        2,
        "no_internet",
        "My internet stopped working an hour ago.",
        None,
        "Asia/Karachi",
    )
    assert result["is_new"] is True
    assert result["ticket_id"] == 1005
    assert result["ticket_id"] == 1005
    assert "linked to the active outage in Gulshan-e-Iqbal" in result["message"]
    assert "Estimated restoration:" in result["message"]
    view = repository.get_ticket_for_customer(2, 1005)
    assert view is not None and view.outage_id == 1
    outage = repository.find_active_outage("Gulshan-e-Iqbal")
    assert outage is not None and outage.eta is not None
    assert outage.eta > datetime.now(timezone.utc)
    assert result["outage_eta"] is not None and "PKT" in result["outage_eta"]
    events = _events_for_ticket(dev_url, 1005)
    assert len(events) == 1 and events[0]["kind"] == "opened"
    assert "Linked to outage 1." in events[0]["note"]
    counts_after_open = repository.count_rows()
    assert counts_after_open == {
        "customers": 8,
        "outages": 2,
        "tickets": 5,
        "ticket_events": 7,
        "credits": 0,
    }
    print(f"open_ticket_1005_outage_1_eta=PASS outage_eta={result['outage_eta']!r}")
    print(f"open_ticket_event_count=PASS {len(events)}")

    reuse = open_ticket_impl(
        repository,
        2,
        "no_internet",
        "Still no internet!",
        None,
        "Asia/Karachi",
    )
    assert reuse["is_new"] is False
    assert reuse["ticket_id"] == 1005
    assert repository.count_rows() == counts_after_open
    print("duplicate_reuses_ticket_1005=PASS counts unchanged")

    # -- Concurrent open via asyncio.gather (real Postgres partial unique) -----
    async def _concurrent():
        return await asyncio.gather(
            asyncio.to_thread(
                open_ticket_impl,
                repository,
                3,
                "no_internet",
                "Concurrent request A.",
                None,
                "Asia/Karachi",
            ),
            asyncio.to_thread(
                open_ticket_impl,
                repository,
                3,
                "no_internet",
                "Concurrent request B.",
                None,
                "Asia/Karachi",
            ),
        )

    first, second = asyncio.run(_concurrent())
    # The duplicate reuse above ran INSERT ... ON CONFLICT DO NOTHING, which
    # consumes one identity value in PostgreSQL, so the new id is >= 1006.
    assert first["ticket_id"] == second["ticket_id"]
    assert 1006 <= first["ticket_id"] < 2000
    assert sorted([first["is_new"], second["is_new"]]) == [False, True]
    concurrent_events = _events_for_ticket(dev_url, first["ticket_id"])
    assert len(concurrent_events) == 1
    counts_after_concurrent = repository.count_rows()
    assert counts_after_concurrent == {
        "customers": 8,
        "outages": 2,
        "tickets": 6,
        "ticket_events": 8,
        "credits": 0,
    }
    print(
        "concurrent_asyncio_gather=PASS "
        f"ticket_id={first['ticket_id']} is_new={sorted([first['is_new'], second['is_new']])} "
        f"events={len(concurrent_events)} counts={counts_after_concurrent}"
    )

    # -- Transaction rollback (ticket + event rolled back together) ------------
    rollback_before = repository.count_rows()
    with connect(dev_url) as conn:
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "insert into tickets (customer_id, category, priority, summary) "
                        "values (%s, %s, %s, %s) returning id",
                        (6, "other", "normal", "rollback probe"),
                    )
                    row = cur.fetchone()
                    assert row is not None
                    probe_id = int(row["id"])
                    cur.execute(
                        "insert into ticket_events (ticket_id, kind, note) "
                        "values (%s, %s, %s)",
                        (probe_id, "opened", "rollback probe"),
                    )
                    raise RuntimeError("intentional rollback after ticket+event insert")
        except RuntimeError as exc:
            assert "intentional rollback" in str(exc)
    rollback_after = repository.count_rows()
    assert rollback_after == rollback_before
    with connect(dev_url) as conn:
        with conn.cursor() as cur:
            cur.execute("select count(*) as count from tickets where summary = %s", ("rollback probe",))
            probe_rows = int(cur.fetchone()["count"])
    assert probe_rows == 0
    print(
        "transaction_rollback=PASS "
        f"counts_before={rollback_before} counts_after={rollback_after} probe_rows={probe_rows}"
    )

    print("NOTE: dev app tables now include demo/proof tickets; run scripts/init_db.py --profile dev to reset.")
    print("live_proofs=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
