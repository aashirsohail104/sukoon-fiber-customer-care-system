"""Live dev-only time-travel demo (Stretch C).

Runs a real fault conversation on the Neon dev branch with the real Gemini
model and synchronous PostgresSaver, then replays the conversation from the
checkpoint just before ``triage`` with a changed billing message and shows the
route changes from ``fault`` to ``billing``.

This script refuses to run against the production database branch. It never
prints secrets or connection strings.

Usage:
    .venv\\Scripts\\python.exe scripts\\time_travel_demo.py
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from langchain_core.messages import HumanMessage  # noqa: E402

from sukoon.checkpointer import open_sync_checkpointer  # noqa: E402
from sukoon.config import (  # noqa: E402
    ConfigError,
    build_chat_model,
    configure_tracing,
    load_database_url,
    load_settings,
)
from sukoon.graph import build_graph  # noqa: E402
from sukoon.models import DeskContext  # noqa: E402
from sukoon.repository import SukoonRepository  # noqa: E402
from sukoon.time_travel import (  # noqa: E402
    TimeTravelError,
    ensure_dev_database,
    find_pre_triage_checkpoint,
    replay_before_triage,
)


def _production_url() -> str | None:
    try:
        return load_database_url(profile="production")
    except ConfigError:
        return None


def main() -> int:
    try:
        settings = load_settings()
        database_url = load_database_url(profile="dev")
        production_url = _production_url()
        ensure_dev_database(database_url, production_url)
        # Refuse if the active app URL is the production branch.
        if production_url and settings.database_url.get_secret_value().strip() == production_url.strip():
            raise TimeTravelError("DATABASE_URL points at production; refusing time travel.")
    except (ConfigError, TimeTravelError) as exc:
        print(f"REFUSED: {type(exc).__name__}: {exc}")
        return 2

    configure_tracing(settings)
    repository = SukoonRepository.from_url(database_url)
    model = build_chat_model(settings)
    thread_id = f"dev:2:time-travel:{uuid.uuid4().hex}"
    context = DeskContext(customer_id=2, channel="web")
    config = {"configurable": {"thread_id": thread_id}}
    original_message = "My internet stopped working."
    changed_message = "Please explain my bill first."

    print("time_travel_demo database_profile=dev")
    print(f"thread_id={thread_id}")
    with open_sync_checkpointer(database_url) as saver:
        graph = build_graph(
            repository,
            model,
            clock=None,
            timezone_name=settings.app_timezone,
            approver_name=settings.demo_approver_name,
            model_call_run_limit=settings.model_call_run_limit,
            checkpointer=saver,
        )
        original = graph.invoke(
            {"messages": [HumanMessage(content=original_message)]},
            config=config,
            context=context,
        )
        original_route = original.get("route")
        original_reply = str(original.get("messages", [])[-1].content)
        print(f"original_message={original_message!r}")
        print(f"original_route={original_route}")
        print(f"original_reply={original_reply[:240]!r}")

        pre = find_pre_triage_checkpoint(graph, thread_id)
        print(f"pre_triage_checkpoint={pre.checkpoint_id}")
        print(f"pre_triage_next=triage")
        print(f"pre_triage_route={pre.original_route}")

        replay = replay_before_triage(
            graph,
            thread_id=thread_id,
            changed_message=changed_message,
            context=context,
        )
        print(f"changed_message={replay.changed_message!r}")
        print(f"replayed_route={replay.replayed_route}")
        print(f"replayed_reply={replay.replayed_last_message[:240]!r}")

    ok = original_route == "fault" and replay.replayed_route == "billing"
    print(f"route_changed={'PASS' if ok else 'FAIL'} ({original_route} -> {replay.replayed_route})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
