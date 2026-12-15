"""Prove Neon/PostgreSQL connectivity without printing credentials.

Usage: uv run python scripts/check_db.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sukoon import db  # noqa: E402
from sukoon.config import ConfigError, load_database_url  # noqa: E402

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


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        database_url = load_database_url()
    except ConfigError as exc:
        print(f"BLOCKED BY EXTERNAL CREDENTIAL: {exc}")
        return 1
    try:
        info = check_database(database_url)
    except DatabaseCheckError as exc:
        print(f"Database check failed: {exc}")
        return 1
    server_version = info["version"].split(" on ")[0]
    print("PostgreSQL connectivity: PASS")
    print(f"Server: {server_version}")
    print(f"Database: {info['database']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
