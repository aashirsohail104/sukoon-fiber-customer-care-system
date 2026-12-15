"""Print the five application-table row counts from the live database.

Usage: uv run python scripts/counts.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sukoon.config import ConfigError, load_database_url  # noqa: E402
from sukoon.repository import SukoonRepository  # noqa: E402

TABLES = ("customers", "outages", "tickets", "ticket_events", "credits")


def format_counts(counts: dict[str, int]) -> str:
    return "\n".join(f"{table}: {counts.get(table, 0)}" for table in TABLES)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        database_url = load_database_url()
    except ConfigError as exc:
        print(f"BLOCKED BY EXTERNAL CREDENTIAL: {exc}")
        return 1
    try:
        counts = SukoonRepository.from_url(database_url).count_rows()
    except Exception as exc:  # noqa: BLE001 - sanitized boundary
        print(f"Could not read counts: {type(exc).__name__}: {exc}")
        return 1
    print(format_counts(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
