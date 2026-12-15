"""LangGraph PostgreSQL checkpointer lifecycle helpers.

The checkpointer connection stays open for the lifetime of the caller's
``with`` block (or async context) and is closed when that block exits.
``setup()`` is called once per opened saver so checkpoint tables exist before
the first graph invocation.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

logger = logging.getLogger(__name__)


@contextmanager
def open_sync_checkpointer(database_url: str) -> Iterator[PostgresSaver]:
    """Open a synchronous ``PostgresSaver``, run ``setup()`` once, hold it open."""

    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError("database_url must be a non-empty PostgreSQL URL")
    with PostgresSaver.from_conn_string(database_url) as saver:
        saver.setup()
        logger.info("checkpointer_ready backend=sync")
        yield saver
    logger.info("checkpointer_closed backend=sync")


@asynccontextmanager
async def open_async_checkpointer(database_url: str) -> AsyncIterator[AsyncPostgresSaver]:
    """Open an ``AsyncPostgresSaver``, await ``setup()`` once, hold it open."""

    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError("database_url must be a non-empty PostgreSQL URL")
    async with AsyncPostgresSaver.from_conn_string(database_url) as saver:
        await saver.setup()
        logger.info("checkpointer_ready backend=async")
        yield saver
    logger.info("checkpointer_closed backend=async")
