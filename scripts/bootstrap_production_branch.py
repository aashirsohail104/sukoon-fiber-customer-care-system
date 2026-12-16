"""One-time, non-destructive bootstrap of an empty Neon production branch.

This script is intentionally separate from ``init_db.py`` (which resets tables
and refuses production). It only applies the canonical ``schema.sql`` and
``seed.sql`` when none of the five application tables exist yet, in a single
transaction, and reports sanitized counts. It never drops or truncates tables
and refuses to run against dev/local URLs.

Usage:
    python scripts/bootstrap_production_branch.py
"""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sukoon import db  # noqa: E402
from sukoon.config import ConfigError, load_database_url  # noqa: E402

from init_db import EXPECTED_SEED_COUNTS, apply_sql_script  # noqa: E402

APP_TABLES = ("customers", "outages", "tickets", "ticket_events", "credits")

SQL_TABLES = """
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public'
"""

SQL_COUNTS = """
SELECT
    (SELECT count(*) FROM customers) AS customers,
    (SELECT count(*) FROM outages) AS outages,
    (SELECT count(*) FROM tickets) AS tickets,
    (SELECT count(*) FROM ticket_events) AS ticket_events,
    (SELECT count(*) FROM credits) AS credits
"""


class BootstrapError(RuntimeError):
    pass


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def bootstrap_production(production_url: str, dev_url: str | None, emit=print) -> dict[str, int]:
    prod_host = _host(production_url)
    if not prod_host.endswith(".neon.tech"):
        raise BootstrapError("production URL is not a Neon host")
    if dev_url and production_url.strip() == dev_url.strip():
        raise BootstrapError("production URL equals dev URL")
    if dev_url and prod_host == _host(dev_url):
        raise BootstrapError("production and dev URLs share the same Neon endpoint")

    schema_sql = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    seed_sql = (ROOT / "sql" / "seed.sql").read_text(encoding="utf-8")

    with db.connect(production_url) as conn:
        with conn.cursor() as cur:
            cur.execute(SQL_TABLES)
            existing = {str(row["table_name"]) for row in (cur.fetchall() or [])}
        present = sorted(existing.intersection(APP_TABLES))
        if present:
            raise BootstrapError(
                "production branch already has application tables; refusing to touch: "
                + ", ".join(present)
            )
        # The SELECT above opened an implicit transaction; end it so the
        # following transaction block commits on exit instead of becoming a
        # savepoint that rolls back when the connection closes.
        conn.rollback()
        with conn.transaction():
            apply_sql_script(conn, schema_sql)
            apply_sql_script(conn, seed_sql)
        with conn.cursor() as cur:
            cur.execute(SQL_COUNTS)
            row = cur.fetchone() or {}
    counts = {key: int(row[key]) for key in EXPECTED_SEED_COUNTS}
    if counts != EXPECTED_SEED_COUNTS:
        raise BootstrapError(f"production seed counts mismatch: {counts}")
    emit(f"Production branch bootstrapped (host={prod_host}): {counts}")
    return counts


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        production_url = load_database_url(profile="production", env_file=ROOT / ".env")
        dev_url = load_database_url(profile="dev", env_file=ROOT / ".env")
    except ConfigError as exc:
        print(f"Database configuration error: {exc}")
        return 1
    try:
        counts = bootstrap_production(production_url, dev_url)
    except Exception as exc:  # noqa: BLE001 - sanitized boundary
        print(f"Production bootstrap failed: {type(exc).__name__}: {exc}")
        return 1
    print("Production canonical seed 8/2/4/6/0: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
