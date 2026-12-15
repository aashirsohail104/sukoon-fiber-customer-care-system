"""Terminal customer-care conversation with staff approve/reject review.

Run with real credentials::

    uv run python -m sukoon.demo

The demo uses the synchronous ``PostgresSaver`` and Gemini model from settings.
Interactive staff approval happens only in this terminal workflow for the MVP.
Without the terminal review, a proposed credit stays paused at the interrupt;
nothing is written until staff approve and the tool re-validates the request.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command

from .auth import normalize_phone
from .config import ConfigError, Settings, build_chat_model, configure_tracing, load_settings
from .guardrails import SAFE_MODEL_ERROR, customer_safe_text, redact_pii
from .models import Customer, DeskContext
from .repository import SukoonRepository

logger = logging.getLogger("sukoon.demo")

MAX_REVIEW_ROUNDS = 8
EXIT_COMMANDS = {"/exit", "/quit", "exit", "quit"}


@dataclass(frozen=True)
class PendingApproval:
    """One tool action waiting for a human approve/reject decision."""

    tool_name: str
    args: dict[str, Any]
    description: str

    def render(self, approver_name: str) -> str:
        args_text = ", ".join(f"{key}={value}" for key, value in self.args.items())
        lines = [
            "PENDING STAFF APPROVAL",
            f"  Tool: {self.tool_name}({args_text})",
            f"  Description: {self.description}",
            f"  Approver on approval: {approver_name}",
        ]
        return "\n".join(lines)


def extract_pending_approvals(result: dict[str, Any]) -> list[PendingApproval]:
    """Read action requests from a LangGraph ``__interrupt__`` payload."""

    raw = result.get("__interrupt__")
    if not raw:
        return []
    pending: list[PendingApproval] = []
    for item in raw:
        value = getattr(item, "value", item)
        if not isinstance(value, dict):
            continue
        requests = value.get("action_requests") or []
        configs = value.get("review_configs") or []
        for index, request in enumerate(requests):
            if not isinstance(request, dict):
                continue
            config = configs[index] if index < len(configs) and isinstance(configs[index], dict) else {}
            pending.append(
                PendingApproval(
                    tool_name=str(request.get("name", "tool")),
                    args=dict(request.get("args") or {}),
                    description=str(
                        request.get("description") or config.get("description") or ""
                    ),
                )
            )
    return pending


def final_ai_text(result: dict[str, Any]) -> str | None:
    """Return the last non-empty assistant text from graph state."""

    messages = result.get("messages") or []
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            text = customer_safe_text(_content_text(message.content))
            if text:
                return text
    return None


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts)
    return ""


Reviewer = Callable[[list[PendingApproval]], bool]


class TerminalConversation:
    """Phone-authenticated conversation over the compiled graph.

    Kept free of ``input()``/``print()`` so the full pause → review → resume
    flow can be exercised deterministically with a fake model and reviewer.
    """

    def __init__(
        self,
        graph: Any,
        repository: SukoonRepository,
        *,
        approver_name: str,
        thread_name: str = "main",
        channel: str = "terminal",
    ) -> None:
        self._graph = graph
        self._repository = repository
        self._approver_name = approver_name
        self._thread_name = thread_name
        self._channel = channel
        self.customer: Customer | None = None
        self.thread_id: str | None = None

    # -- authentication ----------------------------------------------------

    def login(self, raw_phone: str) -> Customer | None:
        normalized = normalize_phone(raw_phone)
        if normalized is None:
            return None
        customer = self._repository.find_customer_by_phone(normalized)
        if customer is None:
            return None
        self.customer = customer
        self.thread_id = f"{self._channel}:{customer.id}:{self._thread_name}"
        return customer

    # -- conversation ------------------------------------------------------

    def ask(
        self,
        text: str,
        reviewer: Reviewer,
        *,
        on_review: Callable[[list[PendingApproval]], None] | None = None,
    ) -> str:
        """Send one masked customer message and run any approval reviews.

        ``reviewer`` returns True to approve and False to reject every pending
        action request. Nothing executes before that decision.
        """

        if self.customer is None or self.thread_id is None:
            raise RuntimeError("login is required before sending messages")
        context = DeskContext(customer_id=self.customer.id, channel=self._channel)
        config = {"configurable": {"thread_id": self.thread_id}}
        masked = redact_pii(text.strip())
        if not masked:
            return "Please type a message about your Sukoon Fiber service."

        result = self._graph.invoke(
            {"messages": [HumanMessage(content=masked)]},
            config=config,
            context=context,
        )
        rounds = 0
        while pending := extract_pending_approvals(result):
            rounds += 1
            if rounds > MAX_REVIEW_ROUNDS:
                return "This request needs further review by Sukoon Fiber staff."
            if on_review is not None:
                on_review(pending)
            approved = bool(reviewer(pending))
            if approved:
                decisions = [{"type": "approve"} for _ in pending]
            else:
                decisions = [
                    {
                        "type": "reject",
                        "message": "Staff declined this request; needs further review.",
                    }
                    for _ in pending
                ]
            # Resume the exact paused billing agent via the top-level checkpointer.
            result = self._graph.invoke(
                Command(resume={"decisions": decisions}),
                config=config,
                context=context,
            )
        return final_ai_text(result) or SAFE_MODEL_ERROR


# ---------------------------------------------------------------------------
# Interactive terminal shell
# ---------------------------------------------------------------------------


def _interactive_reviewer(pending: list[PendingApproval]) -> bool:
    while True:
        try:
            answer = input("Approve request? Type 'approve' or 'reject': ").strip().lower()
        except EOFError:
            return False
        if answer in {"approve", "reject"}:
            return answer == "approve"
        print("Please type exactly 'approve' or 'reject'.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sukoon Fiber terminal customer care demo")
    parser.add_argument("--thread", default="main", help="thread name for restart recall")
    parser.add_argument("--phone", default=None, help="registered phone number (otherwise prompt)")
    parser.add_argument(
        "--approver-name", default=None, help="override DEMO_APPROVER_NAME for this run"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    try:
        settings = load_settings()
        tracing = configure_tracing(settings)
        model = build_chat_model(settings)
        database_url = settings.database_url.get_secret_value()
        approver_name = (args.approver_name or settings.demo_approver_name).strip()
    except ConfigError as exc:
        print(f"Configuration error: {exc}")
        print("Copy .env.example to .env and fill in DATABASE_URL, GEMINI_API_KEY, MODEL.")
        return 1

    from .checkpointer import open_sync_checkpointer
    from .graph import build_graph

    print("Sukoon Fiber Customer Care — terminal demo")
    print(f"Tracing: {tracing.value} | Approver: {approver_name}")
    repository = SukoonRepository.from_url(database_url)

    try:
        with open_sync_checkpointer(database_url) as saver:
            graph = build_graph(
                repository,
                model,
                clock=None,
                timezone_name=settings.app_timezone,
                approver_name=approver_name,
                model_call_run_limit=settings.model_call_run_limit,
                checkpointer=saver,
            )
            conversation = TerminalConversation(
                graph, repository, approver_name=approver_name, thread_name=args.thread
            )
            while conversation.customer is None:
                try:
                    raw_phone = args.phone or input("Enter your registered phone number: ")
                except EOFError:
                    return 0
                customer = conversation.login(raw_phone)
                if customer is None:
                    print(
                        "I couldn't find that phone number in our records. "
                        "Please check it and try again."
                    )
                    args.phone = None
                    continue
                print(f"Verified: {customer.name} ({customer.plan}, {customer.area})")
                print(f"Thread: {conversation.thread_id}")

            print("Type your message. Use /exit to quit.")
            while True:
                try:
                    text = input("\nYou: ")
                except (EOFError, KeyboardInterrupt):
                    print("\nGoodbye.")
                    return 0
                if text.strip().lower() in EXIT_COMMANDS:
                    print("Goodbye.")
                    return 0
                if not text.strip():
                    continue

                def show_review(pending: list[PendingApproval]) -> None:
                    for item in pending:
                        print()
                        print(item.render(approver_name))

                try:
                    reply = conversation.ask(
                        text, _interactive_reviewer, on_review=show_review
                    )
                except Exception as exc:  # noqa: BLE001 - terminal boundary
                    logger.warning("terminal_turn_failed error_type=%s", type(exc).__name__)
                    reply = "Our system is busy. Please try again in a minute."
                print(f"\nSukoon Fiber: {reply}")
    except KeyboardInterrupt:
        print("\nInterrupted. Goodbye.")
        return 0
    except Exception as exc:  # noqa: BLE001 - never print tracebacks with secrets
        logger.warning("terminal_session_failed error_type=%s", type(exc).__name__)
        print(
            "The terminal demo could not start or continue because a backing service "
            "is unavailable. Check DATABASE_URL connectivity and try again."
        )
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())


__all__ = [
    "PendingApproval",
    "TerminalConversation",
    "extract_pending_approvals",
    "final_ai_text",
    "main",
    "Settings",
]
