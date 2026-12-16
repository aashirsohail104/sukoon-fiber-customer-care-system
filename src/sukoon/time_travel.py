"""Dev-only time-travel replay from the checkpoint just before triage (Stretch C).

LangGraph stores every superstep in the checkpointer. Passing a previous
checkpoint id in the config starts a new branch from that point, so we can
replay a turn with a changed customer message without altering the original
branch or the application tables.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from langchain_core.messages import HumanMessage

from .models import DeskContext


class TimeTravelError(RuntimeError):
    """Raised when a pre-triage checkpoint cannot be found or replayed."""


@dataclass(frozen=True)
class PreTriageCheckpoint:
    thread_id: str
    checkpoint_id: str
    original_route: str | None
    original_messages: tuple[str, ...]


@dataclass(frozen=True)
class TimeTravelReplay:
    thread_id: str
    pre_triage_checkpoint_id: str
    original_route: str | None
    replayed_route: str | None
    changed_message: str
    replayed_last_message: str


def ensure_dev_database(database_url: str, production_url: str | None = None) -> None:
    """Refuse to run the time-travel demo when pointed at production.

    The app's ``DATABASE_URL`` must be the Neon dev branch (or an explicit
    local fallback). No secret or connection string is ever logged or returned.
    """

    if not isinstance(database_url, str) or not database_url.strip():
        raise TimeTravelError("A non-empty development database URL is required.")
    cleaned = database_url.strip()
    if production_url and cleaned == production_url.strip():
        raise TimeTravelError(
            "Refusing to run time travel against the production database branch."
        )
    host = (urlparse(cleaned).hostname or "").lower()
    if host.endswith(".neon.tech"):
        # Neon branch hosts are opaque, so the strongest check is the explicit
        # URL comparison above. Also refuse if the environment claims production.
        import os

        profile = (os.environ.get("DATABASE_PROFILE") or "default").strip().lower()
        if profile == "production":
            raise TimeTravelError(
                "Refusing to run time travel while DATABASE_PROFILE=production."
            )


def find_pre_triage_checkpoint(
    graph: Any,
    thread_id: str,
) -> PreTriageCheckpoint:
    """Find the latest checkpoint waiting to enter ``triage``."""

    if not isinstance(thread_id, str) or not thread_id.strip():
        raise TimeTravelError("thread_id must be a non-empty string")
    config = {"configurable": {"thread_id": thread_id}}
    try:
        history = list(graph.get_state_history(config))
    except Exception as exc:  # noqa: BLE001 - deterministic error boundary
        raise TimeTravelError(f"Could not read checkpoint history: {type(exc).__name__}") from None
    for snapshot in history:
        next_nodes = tuple(getattr(snapshot, "next", ()) or ())
        if next_nodes == ("triage",):
            checkpoint_id = (
                snapshot.config.get("configurable", {}).get("checkpoint_id")
                if isinstance(getattr(snapshot, "config", None), dict)
                else None
            )
            if not checkpoint_id:
                continue
            values = snapshot.values or {}
            contents = []
            for message in values.get("messages") or []:
                text = getattr(message, "content", "")
                if isinstance(text, str) and text:
                    contents.append(text)
            # The pre-triage snapshot has not chosen a route yet; report the
            # route of the conversation's latest state before replaying.
            latest_route = values.get("route")
            try:
                latest = graph.get_state(config)
                latest_values = getattr(latest, "values", None) or {}
                if latest_values.get("route") is not None:
                    latest_route = latest_values.get("route")
            except Exception:  # noqa: BLE001 - keep snapshot route fallback
                pass
            return PreTriageCheckpoint(
                thread_id=thread_id,
                checkpoint_id=str(checkpoint_id),
                original_route=latest_route,
                original_messages=tuple(contents),
            )
    raise TimeTravelError("No checkpoint awaiting triage was found for this thread.")


def replay_before_triage(
    graph: Any,
    *,
    thread_id: str,
    changed_message: str,
    context: DeskContext,
) -> TimeTravelReplay:
    """Replay a conversation from just before triage with a changed message.

    Passing ``checkpoint_id`` in the config forks the thread from the
    pre-triage checkpoint. LangGraph keeps the earlier checkpoint in history
    and the new branch becomes the latest state for the thread.
    """

    if not isinstance(changed_message, str) or not changed_message.strip():
        raise TimeTravelError("changed_message must be a non-empty string")
    if not isinstance(context, DeskContext):
        raise TimeTravelError("DeskContext is required for time-travel replay")
    pre = find_pre_triage_checkpoint(graph, thread_id)
    fork_config = {
        "configurable": {
            "thread_id": thread_id,
            "checkpoint_id": pre.checkpoint_id,
        }
    }
    try:
        result = graph.invoke(
            {"messages": [HumanMessage(content=changed_message.strip())]},
            config=fork_config,
            context=context,
        )
    except Exception as exc:  # noqa: BLE001 - deterministic error boundary
        raise TimeTravelError(f"Time-travel replay failed: {type(exc).__name__}") from None
    replayed_route = result.get("route") if isinstance(result, dict) else None
    messages = result.get("messages") if isinstance(result, dict) else []
    last_text = ""
    for message in reversed(messages or []):
        text = getattr(message, "content", "")
        if isinstance(text, str) and text.strip():
            last_text = text.strip()
            break
    return TimeTravelReplay(
        thread_id=thread_id,
        pre_triage_checkpoint_id=pre.checkpoint_id,
        original_route=pre.original_route,
        replayed_route=replayed_route,
        changed_message=changed_message.strip(),
        replayed_last_message=last_text,
    )
