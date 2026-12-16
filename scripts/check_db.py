"""Prove Neon/PostgreSQL connectivity without printing credentials.

Usage:
    uv run python scripts/check_db.py
    uv run python scripts/check_db.py --profile dev
    uv run python scripts/check_db.py --profile production
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sukoon import db  # noqa: E402
from sukoon.config import (  # noqa: E402
    ConfigError,
    active_database_profile,
    load_database_url,
)

SQL_SERVER_INFO = "SELECT version() AS version, current_database() AS database"


class DatabaseCheckError(RuntimeError):
    """Sanitized connectivity failure."""


def check_database(database_url: str) -> dict[str, str]:
    try:
        with db.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(SQL_SERVER_INFO)
                row = cur.fetchone()
        if not row:
            raise DatabaseCheckError("no result returned")
        return {"database": str(row["database"]), "version": str(row["version"])}
    except DatabaseCheckError:
        raise
    except Exception as exc:  # noqa: BLE001 - sanitized boundary
        raise DatabaseCheckError(f"connection failed ({type(exc).__name__})") from None


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Check PostgreSQL/Neon connectivity safely")
    parser.add_argument(
        "--profile",
        choices=("default", "dev", "production"),
        default=None,
        help="Which configured database to check (default: DATABASE_URL)",
    )
    args = parser.parse_args(argv)
    try:
        profile = args.profile or active_database_profile()
        database_url = load_database_url(profile=profile)
    except ConfigError as exc:
        print(f"Database configuration error: {exc}")
        return 1
    try:
        info = check_database(database_url)
    except DatabaseCheckError as exc:
        print(f"Database check failed: {exc}")
        return 1
    server_version = info["version"].split(" on ")[0]
    print("PostgreSQL connectivity: PASS")
    print(f"Profile: {profile}")
    print(f"Server: {server_version}")
    print(f"Database: {info['database']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
