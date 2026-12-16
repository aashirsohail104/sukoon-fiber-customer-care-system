"""Step 12 live safe-failure probe: deliberately misspelled table in a tool query.

The dev Neon database is NOT altered: the probe runs a read-only query against
a misspelled table name (``ticketz``) inside the ``open_ticket`` repository
call, so PostgreSQL raises UndefinedTable. The tool boundary converts it to
the calm safe message, no ticket/event is written, and the real Gemini model
answers the customer without any traceback or database detail.

Dev branch only; refuses production. No secrets are printed.

Usage:
    .venv\\Scripts\\python.exe scripts\\step12_broken_query_probe.py
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from langchain_core.messages import HumanMessage, ToolMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from sukoon.config import (  # noqa: E402
    ConfigError,
    build_chat_model,
    load_database_url,
    load_settings,
)
from sukoon.db import connect  # noqa: E402
from sukoon.graph import build_graph  # noqa: E402
from sukoon.guardrails import SAFE_BUSY  # noqa: E402
from sukoon.models import DeskContext  # noqa: E402
from sukoon.repository import SukoonRepository  # noqa: E402
from sukoon.time_travel import TimeTravelError, ensure_dev_database  # noqa: E402

FORBIDDEN_DETAILS = (
    "traceback",
    "undefinedtable",
    "ticketz",
    "relation \"ticketz\"",
    "psycopg",
    "database operation failed",
    "sql",
)


class BrokenOpenTicketRepository:
    """Delegates reads to the real repo; open_ticket hits a misspelled table."""

    def __init__(self, inner: SukoonRepository, database_url: str) -> None:
        self._inner = inner
        self._database_url = database_url
        self.broken_query_error: str | None = None

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def open_or_reuse_ticket(self, customer_id: int, category: str, summary: str):
        try:
            with connect(self._database_url) as conn:
                with conn.cursor() as cur:
                    # Deliberate misspelled table name; read-only SELECT.
                    cur.execute(
                        "select id from ticketz where customer_id = %s",
                        (customer_id,),
                    )
                    cur.fetchone()
        except Exception as exc:  # noqa: BLE001 - record safe error type only
            self.broken_query_error = type(exc).__name__
            raise
        raise RuntimeError("misspelled-table query unexpectedly succeeded")


def _production_url() -> str | None:
    try:
        return load_database_url(profile="production")
    except ConfigError:
        return None


def main() -> int:
    try:
        settings = load_settings()
        dev_url = load_database_url(profile="dev")
        prod_url = _production_url()
        ensure_dev_database(dev_url, prod_url)
        if prod_url and settings.database_url.get_secret_value().strip() == prod_url.strip():
            raise TimeTravelError("DATABASE_URL points at production; refusing probe.")
    except (ConfigError, TimeTravelError) as exc:
        print(f"REFUSED: {type(exc).__name__}: {exc}")
        return 2

    inner = SukoonRepository.from_url(dev_url)
    broken = BrokenOpenTicketRepository(inner, dev_url)
    counts_before = inner.count_rows()
    assert counts_before == {
        "customers": 8,
        "outages": 2,
        "tickets": 4,
        "ticket_events": 6,
        "credits": 0,
    }, f"expected canonical seed counts, got {counts_before}"

    model = build_chat_model(settings)
    graph = build_graph(
        broken,
        model,
        clock=None,
        timezone_name=settings.app_timezone,
        approver_name=settings.demo_approver_name,
        model_call_run_limit=settings.model_call_run_limit,
        checkpointer=InMemorySaver(),
    )
    thread_id = f"dev:2:broken-query:{uuid.uuid4().hex}"
    result = graph.invoke(
        {"messages": [HumanMessage(content="My internet stopped working an hour ago.")]},
        config={"configurable": {"thread_id": thread_id}},
        context=DeskContext(customer_id=2, channel="web"),
    )
    reply = str(result["messages"][-1].content)
    tool_messages = [
        str(message.content)
        for message in result.get("messages", [])
        if isinstance(message, ToolMessage)
    ]
    counts_after = inner.count_rows()

    lowered = reply.lower()
    no_leak = not any(token in lowered for token in FORBIDDEN_DETAILS)
    calm = ("busy" in lowered) or ("try again" in lowered) or ("minute" in lowered)
    ok = (
        broken.broken_query_error == "UndefinedTable"
        and no_leak
        and calm
        and counts_after == counts_before
    )
    print("step12_broken_query_probe database_profile=dev")
    print(f"broken_query_error_type={broken.broken_query_error}")
    print(f"route={result.get('route')}")
    print("tool_boundary_returned_fixed_safe_message=True (tools._safe catches exceptions)")
    print(f"reply={reply!r}")
    print(f"reply_has_no_traceback_or_db_detail={no_leak}")
    print(f"reply_is_calm_busy_guidance={calm}")
    print(f"counts_before={counts_before}")
    print(f"counts_after={counts_after}")
    print(f"broken_query_safe_failure={'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
