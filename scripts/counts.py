"""Print the five application-table row counts from the selected database.

Usage:
    uv run python scripts/counts.py
    uv run python scripts/counts.py --profile dev
    uv run python scripts/counts.py --profile production
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sukoon.config import (  # noqa: E402
    ConfigError,
    active_database_profile,
    load_database_url,
)
from sukoon.repository import SukoonRepository  # noqa: E402

TABLES = ("customers", "outages", "tickets", "ticket_events", "credits")


def format_counts(counts: dict[str, int]) -> str:
    return "\n".join(f"{table}: {counts.get(table, 0)}" for table in TABLES)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Count rows in the five application tables")
    parser.add_argument(
        "--profile",
        choices=("default", "dev", "production"),
        default=None,
        help="Which configured database to count (default: DATABASE_URL)",
    )
    args = parser.parse_args(argv)
    try:
        profile = args.profile or active_database_profile()
        database_url = load_database_url(profile=profile)
    except ConfigError as exc:
        print(f"Database configuration error: {exc}")
        return 1
    try:
        counts = SukoonRepository.from_url(database_url).count_rows()
    except Exception as exc:  # noqa: BLE001 - sanitized boundary
        print(f"Could not read counts: {type(exc).__name__}: {exc}")
        return 1
    print(f"Profile: {profile}")
    print(format_counts(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
