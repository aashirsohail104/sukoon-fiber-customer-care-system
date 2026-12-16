"""Two-process restart recall proof on the real Neon dev branch + PostgresSaver.

Process 1 (``--phase open``) opens ticket 1005 for customer 2 through the real
Gemini graph and exits, closing the synchronous PostgresSaver.
Process 2 (``--phase recall``) is a brand-new Python process that reopens the
same thread from PostgreSQL and asks "What was my ticket number?".

Running the script without flags orchestrates both child processes with the
same generated thread id. Dev branch only; production is refused; no secrets
are printed.

Usage:
    .venv\\Scripts\\python.exe scripts\\live_restart_check.py
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from langchain_core.messages import HumanMessage, ToolMessage  # noqa: E402

from sukoon.checkpointer import open_sync_checkpointer  # noqa: E402
from sukoon.config import (  # noqa: E402
    ConfigError,
    build_chat_model,
    load_database_url,
    load_settings,
)
from sukoon.graph import build_graph  # noqa: E402
from sukoon.models import DeskContext  # noqa: E402
from sukoon.repository import SukoonRepository  # noqa: E402
from sukoon.time_travel import TimeTravelError, ensure_dev_database  # noqa: E402


def _production_url() -> str | None:
    try:
        return load_database_url(profile="production")
    except ConfigError:
        return None


def _build(dev_url: str, settings, saver):
    repository = SukoonRepository.from_url(dev_url)
    model = build_chat_model(settings)
    graph = build_graph(
        repository,
        model,
        clock=None,
        timezone_name=settings.app_timezone,
        approver_name=settings.demo_approver_name,
        model_call_run_limit=settings.model_call_run_limit,
        checkpointer=saver,
    )
    return repository, graph


def _texts(result_or_state) -> list[str]:
    values = result_or_state if isinstance(result_or_state, dict) else getattr(result_or_state, "values", {})
    messages = values.get("messages", []) if isinstance(values, dict) else []
    return [str(getattr(message, "content", "")) for message in messages]


def _run_phase(phase: str, thread_id: str) -> int:
    try:
        settings = load_settings()
        dev_url = load_database_url(profile="dev")
        prod_url = _production_url()
        ensure_dev_database(dev_url, prod_url)
        if prod_url and settings.database_url.get_secret_value().strip() == prod_url.strip():
            raise TimeTravelError("DATABASE_URL points at production; refusing restart check.")
    except (ConfigError, TimeTravelError) as exc:
        print(f"REFUSED: {type(exc).__name__}: {exc}")
        return 2

    config = {"configurable": {"thread_id": thread_id}}
    context = DeskContext(customer_id=2, channel="web")
    print(f"phase={phase} database_profile=dev thread_id={thread_id}")

    with open_sync_checkpointer(dev_url) as saver:
        repository, graph = _build(dev_url, settings, saver)
        if phase == "open":
            result = graph.invoke(
                {"messages": [HumanMessage(content="My internet stopped working an hour ago.")]},
                config=config,
                context=context,
            )
            reply = _texts(result)[-1]
            tickets = repository.list_unresolved_tickets(2)
            assert any(ticket.id == 1005 and ticket.outage_id == 1 for ticket in tickets), tickets
            created = repository.get_ticket_for_customer(2, 1005)
            assert created is not None and created.outage_id == 1
            assert "1005" in reply
            print(f"open_route={result.get('route')}")
            print(f"open_reply={reply!r}")
            print("opened_ticket_id=1005 linked_outage=1")
            print(f"unresolved_ticket_ids={[ticket.id for ticket in tickets]}")
            ok = "1005" in reply
            print(f"phase_open={'PASS' if ok else 'FAIL'}")
            return 0 if ok else 1

        if phase == "recall":
            previous = graph.get_state(config)
            previous_texts = _texts(previous)
            assert any("My internet stopped working an hour ago." in text for text in previous_texts)
            assert any("1005" in text for text in previous_texts)
            print(f"persisted_message_count={len(previous_texts)}")
            print(f"persisted_original_message=True")
            result = graph.invoke(
                {"messages": [HumanMessage(content="What was my ticket number?")]},
                config=config,
                context=context,
            )
            reply = _texts(result)[-1]
            print(f"recall_route={result.get('route')}")
            print(f"recall_reply={reply!r}")
            ok = "1005" in reply
            print(f"phase_recall={'PASS' if ok else 'FAIL'}")
            return 0 if ok else 1

    print(f"unknown phase: {phase}")
    return 2


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=["open", "recall"])
    parser.add_argument("--thread-id")
    args = parser.parse_args()

    if args.phase:
        if not args.thread_id:
            print("--thread-id is required with --phase")
            return 2
        return _run_phase(args.phase, args.thread_id)

    parent_thread = f"dev:2:restart:{uuid.uuid4().hex}"
    print(f"restart_check_thread_id={parent_thread}")
    for phase in ("open", "recall"):
        completed = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--phase",
                phase,
                "--thread-id",
                parent_thread,
            ],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
        )
        if completed.stdout:
            print(completed.stdout.rstrip())
        if completed.returncode != 0:
            if completed.stderr:
                # Never print environment/secret data; stderr is only a
                # sanitized failure hint or Python traceback without .env values.
                print(completed.stderr.rstrip()[-4000:])
            print(f"restart_recall={'PASS' if False else 'FAIL'} phase={phase} exit={completed.returncode}")
            return 1
    print("restart_recall=PASS (two independent processes, same PostgreSQL thread)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
