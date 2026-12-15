"""Honest live-integration status report for Neon PostgreSQL, Gemini, LangSmith.

Runs live checks only when credentials are configured; otherwise prints
``BLOCKED BY EXTERNAL CREDENTIAL`` for that integration. Never prints secrets,
connection strings, API keys, or raw exception messages that might contain them.

Usage: uv run python scripts/verify_integrations.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from pydantic import SecretStr  # noqa: E402

from sukoon import db  # noqa: E402
from sukoon.config import (  # noqa: E402
    ConfigError,
    build_chat_model,
    configure_tracing,
    load_database_url,
    load_gemini_settings,
)
from sukoon.repository import SukoonRepository  # noqa: E402

SQL_SERVER_INFO = "SELECT version() AS version, current_database() AS database"
SQL_INDEX_DEF = (
    "SELECT indexdef FROM pg_indexes "
    "WHERE schemaname = 'public' AND indexname = 'one_open_ticket_per_category'"
)
SQL_CHECKPOINT_TABLES = (
    "SELECT to_regclass('public.checkpoints') AS checkpoints, "
    "to_regclass('public.checkpoint_blobs') AS checkpoint_blobs, "
    "to_regclass('public.checkpoint_writes') AS checkpoint_writes"
)


def _env_values() -> dict[str, str]:
    """Read process environment plus optional .env for non-secret status checks."""

    values: dict[str, str] = {}
    env_path = ROOT / ".env"
    if env_path.exists():
        try:
            from dotenv import dotenv_values

            values.update({k: v for k, v in dotenv_values(env_path).items() if v is not None})
        except Exception:  # noqa: BLE001 - optional parsing only
            pass
    for key, value in os.environ.items():
        values[key] = value
    return values


def check_database_live(database_url: str) -> list[str]:
    """Verify live connectivity, counts, partial unique index, checkpoint tables."""

    with db.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(SQL_SERVER_INFO)
            row = cursor.fetchone() or {}
            cursor.execute(SQL_INDEX_DEF)
            index_row = cursor.fetchone()
            cursor.execute(SQL_CHECKPOINT_TABLES)
            checkpoint_row = cursor.fetchone() or {}
    counts = SukoonRepository.from_url(database_url).count_rows()
    lines = [
        f"server={str(row.get('version', '')).split(' on ')[0]} database={row.get('database')}",
        "counts=" + ",".join(f"{table}:{count}" for table, count in counts.items()),
    ]
    index_def = (index_row or {}).get("indexdef")
    normalized = " ".join(str(index_def or "").lower().split())
    required_parts = (
        "create unique index one_open_ticket_per_category on public.tickets",
        "(customer_id, category)",
        "where",
        "status",
        "<>",
        "'resolved'",
    )
    if not index_def or not all(part in normalized for part in required_parts):
        raise RuntimeError("required partial unique index is missing or not exact")
    lines.append("partial_unique_index=EXACT")
    checkpoint_tables = [key for key, value in checkpoint_row.items() if value]
    lines.append(
        "checkpoint_tables="
        + (",".join(checkpoint_tables) if checkpoint_tables else "NONE (run the app once)")
    )
    return lines


def _report(status: str, name: str, detail: str) -> None:
    print(f"[{status}] {name}: {detail}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    failures = 0

    # -- Neon PostgreSQL -----------------------------------------------------
    try:
        database_url = load_database_url()
    except ConfigError:
        _report(
            "BLOCKED",
            "database",
            "BLOCKED BY EXTERNAL CREDENTIAL: DATABASE_URL is not configured or invalid",
        )
    else:
        try:
            lines = check_database_live(database_url)
        except Exception as exc:  # noqa: BLE001 - sanitized
            failures += 1
            _report("FAIL", "database", f"live check failed ({type(exc).__name__})")
        else:
            _report("PASS", "database", "live connectivity, exact index, and counts verified")
            for line in lines:
                print(f"    {line}")

    # -- Gemini --------------------------------------------------------------
    try:
        gemini_settings = load_gemini_settings()
    except ConfigError:
        _report(
            "BLOCKED",
            "gemini",
            "BLOCKED BY EXTERNAL CREDENTIAL: GEMINI_API_KEY or MODEL is not configured",
        )
    else:
        try:
            model = build_chat_model(gemini_settings)
            response = model.invoke("Reply with the single word OK.")
            content = getattr(response, "content", "")
            if isinstance(content, list):
                content = "".join(
                    str(block.get("text", "")) if isinstance(block, dict) else str(block)
                    for block in content
                )
            if not str(content).strip():
                raise RuntimeError("empty model response")
        except Exception as exc:  # noqa: BLE001 - sanitized
            failures += 1
            _report(
                "FAIL",
                "gemini",
                f"live call failed ({type(exc).__name__}); check GEMINI_API_KEY, MODEL, quota, and network",
            )
        else:
            _report("PASS", "gemini", f"live response received from model={gemini_settings.model}")

    # -- LangSmith -----------------------------------------------------------
    env = _env_values()
    tracing_flag = str(env.get("LANGSMITH_TRACING", "")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    tracing_key = str(env.get("LANGSMITH_API_KEY", "")).strip()
    project = str(env.get("LANGSMITH_PROJECT", "")).strip() or "sukoon-fiber-customer-care-system"
    if not tracing_flag:
        if tracing_key:
            _report("DISABLED", "langsmith", "LANGSMITH_TRACING is false")
        else:
            _report(
                "BLOCKED",
                "langsmith",
                "BLOCKED BY EXTERNAL CREDENTIAL: LANGSMITH_API_KEY is not configured",
            )
    elif not tracing_key:
        _report("BLOCKED", "langsmith", "BLOCKED BY EXTERNAL CREDENTIAL: LANGSMITH_API_KEY is empty")
    else:
        probe_env: dict[str, str] = {}
        tracing_settings = SimpleNamespace(
            langsmith_tracing=True,
            langsmith_api_key=SecretStr(tracing_key),
            langsmith_project=project,
        )
        status = configure_tracing(tracing_settings, probe_env)  # type: ignore[arg-type]
        mapped = status.value == "enabled" and probe_env.get("LANGSMITH_TRACING") == "true"
        _report(
            "NOT VERIFIED",
            "langsmith",
            f"traces configured (project={project}, env_mapping={'applied' if mapped else 'failed'}); "
            "run a traced conversation and inspect the LangSmith project for a live trace URL",
        )

    print("")
    if failures:
        print(f"Integration verification finished with {failures} FAIL result(s).")
        return 1
    print(
        "Integration verification finished: no live FAIL results. "
        "BLOCKED items require external credentials."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
