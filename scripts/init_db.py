"""Apply schema.sql then seed.sql to the configured PostgreSQL database.

WARNING: schema.sql drops and recreates only the five synthetic application
tables. LangGraph checkpoint tables are left untouched. Never point this at
real customer data.

Usage: uv run python scripts/init_db.py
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
from sukoon.config import (  # noqa: E402
    ConfigError,
    active_database_profile,
    load_database_url,
)
from sukoon.repository import SukoonRepository  # noqa: E402

EXPECTED_SEED_COUNTS: dict[str, int] = {
    "customers": 8,
    "outages": 2,
    "tickets": 4,
    "ticket_events": 6,
    "credits": 0,
}


class DatabaseInitError(RuntimeError):
    """Sanitized schema/seed failure."""


def split_sql_statements(script: str) -> list[str]:
    """Split trusted SQL files into statements, respecting quotes and comments."""

    statements: list[str] = []
    buffer: list[str] = []
    in_single_quote = False
    index = 0
    length = len(script)
    while index < length:
        char = script[index]
        if (
            not in_single_quote
            and char == "-"
            and index + 1 < length
            and script[index + 1] == "-"
        ):
            newline = script.find("\n", index)
            if newline == -1:
                break
            index = newline + 1
            buffer.append("\n")
            continue
        if char == "'":
            if in_single_quote and index + 1 < length and script[index + 1] == "'":
                buffer.append("''")
                index += 2
                continue
            in_single_quote = not in_single_quote
            buffer.append(char)
            index += 1
            continue
        if char == ";" and not in_single_quote:
            statement = "".join(buffer).strip()
            if statement:
                statements.append(statement)
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


def apply_sql_script(connection, script: str) -> int:
    """Execute trusted SQL statements on an open connection; return count."""

    statements = split_sql_statements(script)
    with connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)
    return len(statements)


def initialize_database(database_url: str, root: Path = ROOT) -> dict[str, int]:
    """Reset the five synthetic app tables, then apply the canonical schema + seed.

    The canonical appendix ``schema.sql`` contains no DROP statements, so the
    reset helper is applied first. Checkpoint tables are never dropped.
    """

    reset_sql = (root / "sql" / "reset_app_tables.sql").read_text(encoding="utf-8")
    schema_sql = (root / "sql" / "schema.sql").read_text(encoding="utf-8")
    seed_sql = (root / "sql" / "seed.sql").read_text(encoding="utf-8")
    try:
        with db.connect(database_url) as connection:
            with connection.transaction():
                apply_sql_script(connection, reset_sql)
                apply_sql_script(connection, schema_sql)
                apply_sql_script(connection, seed_sql)
    except Exception as exc:  # noqa: BLE001 - sanitized boundary
        raise DatabaseInitError(f"schema/seed failed ({type(exc).__name__})") from None
    return SukoonRepository.from_url(database_url).count_rows()


def _is_local_host(database_url: str) -> bool:
    try:
        host = (urlsplit(database_url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return host in {"127.0.0.1", "localhost", "::1", ""}


def _same_url(first: str, second: str | None) -> bool:
    return bool(second) and first.strip() == second.strip()


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Apply canonical schema.sql then seed.sql")
    parser.add_argument(
        "--profile",
        choices=("default", "dev", "production"),
        default=None,
        help="Database profile to initialize (production is refused)",
    )
    args = parser.parse_args(argv)
    try:
        profile = args.profile or active_database_profile()
        database_url = load_database_url(profile=profile)
    except ConfigError as exc:
        print(f"Database configuration error: {exc}")
        return 1

    # Safety: never reset the Neon production branch (or any URL equal to it).
    try:
        production_url = load_database_url(profile="production")
    except ConfigError:
        production_url = None
    if profile == "production" or _same_url(database_url, production_url):
        print(
            "Refusing to reset the production database. "
            "Use the Neon dev branch or a scratch database for schema/seed resets."
        )
        return 1

    try:
        counts = initialize_database(database_url)
    except Exception as exc:  # noqa: BLE001
        print(f"Database initialization failed: {type(exc).__name__}: {exc}")
        return 1
    print(f"Profile: {profile} ({'local' if _is_local_host(database_url) else 'remote'})")
    print("Schema + seed applied: PASS")
    for table, count in counts.items():
        print(f"  {table}: {count}")
    mismatched = {
        table: (counts.get(table), expected)
        for table, expected in EXPECTED_SEED_COUNTS.items()
        if counts.get(table) != expected
    }
    if mismatched:
        print(f"Seed count mismatch (actual, expected): {mismatched}")
        return 1
    print("Seed counts match 8/2/4/6/0: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
