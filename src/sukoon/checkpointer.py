"""LangGraph PostgreSQL checkpointer lifecycle helpers.

The checkpointer connection stays open for the lifetime of the caller's
``with`` block (or async context) and is closed when that block exits.
``setup()`` is called once per opened saver so checkpoint tables exist before
the first graph invocation.

Serverless notes
----------------
* The async API saver uses a small connection pool that validates connections
  on checkout (``check_connection``). A single connection held across frozen
  serverless instances goes stale when PostgreSQL/Neon closes the idle
  session; the pool discards dead connections and reconnects transparently.
* ``setup()`` runs migrations (``CREATE TABLE IF NOT EXISTS`` plus INSERT into
  ``checkpoint_migrations``). Concurrent cold starts can race on the migration
  insert (UniqueViolation) and migrations include ``CREATE INDEX CONCURRENTLY``
  so they cannot run inside one transaction. Setup therefore skips work when
  the migration table is already at the library's latest version, and retries
  on migration races.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger(__name__)

# Arbitrary but stable application-wide key for the sync setup advisory lock.
_CHECKPOINTER_SETUP_LOCK_ID = 0x53554B4F4F4E  # "SUKOON"
_LATEST_MIGRATION = len(AsyncPostgresSaver.MIGRATIONS) - 1
_SETUP_ATTEMPTS = 5


@contextmanager
def open_sync_checkpointer(database_url: str) -> Iterator[PostgresSaver]:
    """Open a synchronous ``PostgresSaver``, run ``setup()`` once, hold it open."""

    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError("database_url must be a non-empty PostgreSQL URL")
    with PostgresSaver.from_conn_string(database_url) as saver:
        saver.conn.execute(
            "SELECT pg_advisory_lock(%s)", (_CHECKPOINTER_SETUP_LOCK_ID,)
        )
        try:
            saver.setup()
        finally:
            saver.conn.execute(
                "SELECT pg_advisory_unlock(%s)", (_CHECKPOINTER_SETUP_LOCK_ID,)
            )
        logger.info("checkpointer_ready backend=sync")
        yield saver
    logger.info("checkpointer_closed backend=sync")


async def _migrations_current(pool: AsyncConnectionPool) -> bool:
    """Return True when the checkpoint migration table is at the latest version."""

    try:
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT max(v) AS v FROM checkpoint_migrations")
            row = await cur.fetchone()
    except psycopg.errors.UndefinedTable:
        return False
    if not row:
        return False
    latest = row["v"]
    return latest is not None and int(latest) >= _LATEST_MIGRATION


async def _ensure_checkpointer_setup(
    saver: AsyncPostgresSaver, pool: AsyncConnectionPool
) -> None:
    """Run migrations once; tolerate races with other cold-starting instances."""

    if await _migrations_current(pool):
        return
    last_error: BaseException | None = None
    for attempt in range(_SETUP_ATTEMPTS):
        try:
            await saver.setup()
            return
        except psycopg.Error as exc:
            last_error = exc
            logger.warning(
                "checkpointer_setup_retry attempt=%s error_type=%s",
                attempt + 1,
                type(exc).__name__,
            )
            await asyncio.sleep(0.2 * (attempt + 1))
            if await _migrations_current(pool):
                return
    if last_error is not None:
        raise last_error


@asynccontextmanager
async def open_async_checkpointer(database_url: str) -> AsyncIterator[AsyncPostgresSaver]:
    """Open a pooled ``AsyncPostgresSaver``, ensure schema, hold it open."""

    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError("database_url must be a non-empty PostgreSQL URL")
    pool = AsyncConnectionPool(
        conninfo=database_url,
        min_size=0,
        max_size=4,
        open=False,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "connect_timeout": 10,
        },
        check=AsyncConnectionPool.check_connection,
        timeout=15.0,
    )
    await pool.open(wait=True, timeout=15.0)
    try:
        saver = AsyncPostgresSaver(pool)
        await _ensure_checkpointer_setup(saver, pool)
        logger.info("checkpointer_ready backend=async")
        yield saver
    finally:
        await pool.close()
        logger.info("checkpointer_closed backend=async")
