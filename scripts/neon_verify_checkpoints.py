"""Verify LangGraph checkpoint tables on the configured Neon dev database.

Runs ``AsyncPostgresSaver.setup()`` once through the same lifecycle helper the
FastAPI app uses, then lists the checkpoint tables. Read-only checks after
setup; never touches the five application tables or the production branch.

Usage:
    python scripts/neon_verify_checkpoints.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sukoon import db  # noqa: E402
from sukoon.checkpointer import open_async_checkpointer  # noqa: E402
from sukoon.config import ConfigError, load_database_url  # noqa: E402

EXPECTED_TABLES = (
    "checkpoint_migrations",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoints",
)

SQL_CHECKPOINT_TABLES = """
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public'
ORDER BY table_name
"""


async def _verify(database_url: str) -> list[str]:
    async with open_async_checkpointer(database_url):
        pass
    with db.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(SQL_CHECKPOINT_TABLES)
            tables = [str(row["table_name"]) for row in (cur.fetchall() or [])]
    return tables


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        database_url = load_database_url(profile="dev", env_file=ROOT / ".env")
    except ConfigError as exc:
        print(f"Database configuration error: {exc}")
        return 1
    host = (urlsplit(database_url).hostname or "").lower()
    if not host.endswith(".neon.tech"):
        print(f"Refusing non-Neon host for Neon checkpoint verification: {host}")
        return 1
    try:
        # psycopg's async driver needs a selector loop on Windows (same loop
        # factory the FastAPI app uses via uvicorn --loop).
        try:
            tables = asyncio.run(_verify(database_url), loop_factory=asyncio.SelectorEventLoop)
        except TypeError:  # pragma: no cover - older Python without loop_factory
            if hasattr(asyncio, "WindowsSelectorEventLoopPolicy"):
                asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
            tables = asyncio.run(_verify(database_url))
    except Exception as exc:  # noqa: BLE001 - sanitized boundary
        print(f"Checkpoint verification failed: {type(exc).__name__}")
        return 1
    missing = [table for table in EXPECTED_TABLES if table not in tables]
    print(f"Profile: dev (Neon host={host})")
    print(f"Checkpoint tables present: {', '.join(t for t in EXPECTED_TABLES if t in tables)}")
    if missing:
        print("Missing checkpoint tables: " + ", ".join(missing))
        return 1
    print("LangGraph checkpoint tables on Neon dev: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
