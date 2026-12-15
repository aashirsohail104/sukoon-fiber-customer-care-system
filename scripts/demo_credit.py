"""Deterministic walkthrough of the three human-in-the-loop credit flows.

IMPORTANT: this script uses the real LangGraph graph, billing agent, HITL
middleware, tool validation, and TerminalConversation code, but with the
in-memory fake model/repository from ``sukoon.fakes``. It is an offline
behavioral demonstration, not live Gemini/Neon verification.

Flows (as customer 7, Maryam Siddiqui, monthly fee PKR 3,000, ticket 1003):
1. PKR 1,000 credit approved -> one credit row, approved_by = Demo Staff Approver.
2. PKR 500 credit rejected -> no new credit row; reply asks for further review.
3. PKR 5,000 credit approved -> tool rejects it (exceeds monthly fee cap), no row.

Usage: uv run python scripts/demo_credit.py
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from sukoon.clock import FixedClock  # noqa: E402
from sukoon.demo import TerminalConversation  # noqa: E402
from sukoon.fakes import FakeChatModel, FakeRepository, ai_tool_call  # noqa: E402
from sukoon.graph import build_graph  # noqa: E402

APPROVER = "Demo Staff Approver"
CUSTOMER_7_PHONE = "0300-0000107"
CUSTOMER_7_FEE = 3000


def run_demo(emit=print) -> bool:
    clock = FixedClock(datetime(2026, 12, 15, 7, 0, tzinfo=timezone.utc))
    repository = FakeRepository(clock)
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request on ticket 1003"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 1000}, call_id="credit_1"),
            "Credit of PKR 1,000 has been issued on ticket #1003 and recorded. "
            "Approved by Demo Staff Approver.",
            {"route": "billing", "reason": "second credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 500}, call_id="credit_2"),
            "That credit request needs further review and was not approved. No credit was issued.",
            {"route": "billing", "reason": "excessive credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 5000}, call_id="credit_3"),
            "That credit of PKR 5,000 exceeds the monthly fee cap, so it cannot be approved. "
            "No credit was issued.",
        ]
    )
    graph = build_graph(
        repository,
        model,
        clock=clock,
        approver_name=APPROVER,
        checkpointer=InMemorySaver(),
    )
    conversation = TerminalConversation(graph, repository, approver_name=APPROVER)
    customer = conversation.login(CUSTOMER_7_PHONE)
    assert customer is not None and customer.id == 7

    emit("Sukoon Fiber — deterministic HITL credit demonstration (fake model + in-memory repository)")
    emit(f"Customer: {customer.name} | monthly fee cap: PKR {CUSTOMER_7_FEE:,} | ticket 1003")
    emit("")

    # Flow 1: approve -> exactly one row.
    credits_before = len(repository.credit_rows())

    def show_review(pending) -> None:
        for item in pending:
            for line in item.render(APPROVER).splitlines():
                emit(f"  {line}")

    emit("FLOW 1 — customer requests PKR 1,000 credit on ticket 1003; staff APPROVES")
    reply1 = conversation.ask(
        "Please issue a credit of PKR 1,000 on ticket 1003.",
        lambda pending: True,
        on_review=show_review,
    )
    credits_after_approve = repository.credit_rows()
    emit(f"  Tool paused before execution; staff decision: approve")
    emit(f"  Final reply: {reply1}")
    emit(f"  Credit rows: {len(credits_after_approve)} | {credits_after_approve}")
    ok1 = (
        len(credits_after_approve) == credits_before + 1
        and credits_after_approve[-1]["amount"] == 1000
        and credits_after_approve[-1]["ticket_id"] == 1003
        and credits_after_approve[-1]["approved_by"] == APPROVER
    )
    emit("")

    # Flow 2: reject -> no execution, no row.
    emit("FLOW 2 — customer requests PKR 500 credit on ticket 1003; staff REJECTS")
    reply2 = conversation.ask(
        "Please issue a credit of PKR 500 on ticket 1003.",
        lambda pending: False,
        on_review=show_review,
    )
    credits_after_reject = repository.credit_rows()
    emit("  Tool was not executed; staff decision: reject")
    emit(f"  Final reply: {reply2}")
    emit(f"  Credit rows: {len(credits_after_reject)}")
    ok2 = (
        len(credits_after_reject) == len(credits_after_approve)
        and "review" in reply2.lower()
    )
    emit("")

    # Flow 3: operator approves an amount above the monthly fee cap -> tool still rejects.
    emit("FLOW 3 — customer requests PKR 5,000 credit on ticket 1003; staff APPROVES")
    reply3 = conversation.ask(
        "Please issue a credit of PKR 5,000 on ticket 1003.",
        lambda pending: True,
        on_review=show_review,
    )
    credits_after_excess = repository.credit_rows()
    emit("  Tool executed after approval and rejected the amount above the monthly fee cap")
    emit(f"  Final reply: {reply3}")
    emit(f"  Credit rows: {len(credits_after_excess)}")
    ok3 = (
        len(credits_after_excess) == len(credits_after_reject)
        and "cannot be approved" in reply3.lower()
        and not reply3.lower().startswith("credit of")
    )
    emit("")

    emit(f"Checks: approve={ok1} reject={ok2} excessive_after_approval={ok3}")
    emit("Offline fake-model demonstration only; live Gemini/Neon verification requires credentials.")
    return ok1 and ok2 and ok3


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    return 0 if run_demo() else 1


if __name__ == "__main__":
    raise SystemExit(main())
