"""Start a persistent local PostgreSQL 16 server for development.

This is a convenience fallback for machines without a Neon ``DATABASE_URL``.
It uses the embedded PostgreSQL binaries shipped by ``pgserver`` (dev-only
dependency) and keeps its data under ``.localdb/pgdata`` (gitignored).

Usage:
    uv run python scripts/local_db.py              # start/reuse + ensure `sukoon` DB
    uv run python scripts/local_db.py --write-env  # also update DATABASE_URL in .env

The server keeps running after this script exits (``cleanup_mode=None``).
Replace ``DATABASE_URL`` in ``.env`` with your Neon connection string to use Neon.
"""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    try:
        import pgserver
        import psycopg
    except ImportError:
        print("pgserver is not installed. Run: uv sync --dev")
        return 1

    pgdata = ROOT / ".localdb" / "pgdata"
    pgdata.parent.mkdir(exist_ok=True)
    server = pgserver.get_server(pgdata, cleanup_mode=None)
    uri = server.get_uri()
    parts = urlsplit(uri)

    with psycopg.connect(uri, autocommit=True) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_database WHERE datname = 'sukoon'")
            exists = cursor.fetchone() is not None
            if not exists:
                cursor.execute("CREATE DATABASE sukoon")

    sukoon_url = urlunsplit((parts.scheme, parts.netloc, "/sukoon", parts.query, parts.fragment))
    print(
        f"Local PostgreSQL ready: host={parts.hostname} port={parts.port} "
        f"database=sukoon (created={not exists})"
    )

    if "--write-env" in sys.argv:
        env_path = ROOT / ".env"
        lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
        replaced = False
        out: list[str] = []
        for line in lines:
            if line.strip().startswith("DATABASE_URL="):
                if not replaced:
                    out.append(f"DATABASE_URL={sukoon_url}")
                    replaced = True
            else:
                out.append(line)
        if not replaced:
            out.append(f"DATABASE_URL={sukoon_url}")
        env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
        print("Updated DATABASE_URL in .env")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
