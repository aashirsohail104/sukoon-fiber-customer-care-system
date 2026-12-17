"""LangGraph PostgreSQL checkpointer lifecycle helpers.

The checkpointer connection stays open for the lifetime of the caller's
``with`` block (or async context) and is closed when that block exits.
``setup()`` is called once per opened saver so checkpoint tables exist before
the first graph invocation.

On serverless platforms several function instances can start at the same time
against the same database. ``setup()`` runs migrations (CREATE TABLE IF NOT
EXISTS plus INSERT into ``checkpoint_migrations``); without serialization two
instances race on the migration insert and one crashes with a UniqueViolation.
A PostgreSQL session advisory lock keeps the migration single-flight.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

logger = logging.getLogger(__name__)

# Arbitrary but stable application-wide key for the setup advisory lock.
_CHECKPOINTER_SETUP_LOCK_ID = 0x53554B4F4F4E  # "SUKOON"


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


@asynccontextmanager
async def open_async_checkpointer(database_url: str) -> AsyncIterator[AsyncPostgresSaver]:
    """Open an ``AsyncPostgresSaver``, await ``setup()`` once, hold it open."""

    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError("database_url must be a non-empty PostgreSQL URL")
    async with AsyncPostgresSaver.from_conn_string(database_url) as saver:
        await saver.conn.execute(
            "SELECT pg_advisory_lock(%s)", (_CHECKPOINTER_SETUP_LOCK_ID,)
        )
        try:
            await saver.setup()
        finally:
            await saver.conn.execute(
                "SELECT pg_advisory_unlock(%s)", (_CHECKPOINTER_SETUP_LOCK_ID,)
            )
        logger.info("checkpointer_ready backend=async")
        yield saver
    logger.info("checkpointer_closed backend=async")
