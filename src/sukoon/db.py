"""PostgreSQL connection helpers built on psycopg v3."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row


@contextmanager
def connect(database_url: str, **kwargs: Any) -> Iterator[psycopg.Connection]:
    """Open a connection using the direct URL (query parameters preserved).

    The connection is always closed when the context exits, even on error.
    ``connect_timeout`` defaults to 10 seconds.
    """

    options: dict[str, Any] = {
        "connect_timeout": 10,
        "row_factory": dict_row,
    }
    options.update(kwargs)
    conn = psycopg.connect(database_url, **options)
    try:
        yield conn
    finally:
        conn.close()
