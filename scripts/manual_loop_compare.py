"""Compare the hand-built fault loop with ``create_agent`` (Stretch E).

Offline deterministic comparison using the same in-memory repository and
scripted model. It makes no network or database calls.

Usage:
    .venv\\Scripts\\python.exe scripts\\manual_loop_compare.py
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from langchain_core.messages import HumanMessage, ToolMessage  # noqa: E402

from sukoon.agents import build_fault_agent  # noqa: E402
from sukoon.clock import FixedClock  # noqa: E402
from sukoon.fakes import (  # noqa: E402
    FakeChatModel,
    FakeRepository,
    ai_tool_call,
    desk_reply_call,
)
from sukoon.manual_loop import (  # noqa: E402
    build_manual_fault_agent,
    manual_final_text,
)
from sukoon.models import DeskContext  # noqa: E402
from sukoon.tools import build_tools  # noqa: E402

FIXED_NOW = datetime(2026, 12, 15, 7, 0, tzinfo=timezone.utc)
SYSTEM_PROMPT = "You are the fault specialist for Sukoon Fiber Customer Care System."
MESSAGE = "My internet stopped working an hour ago."
TOOL_ARGS = {
    "category": "no_internet",
    "summary": "Internet stopped working an hour ago.",
}
FINAL_REPLY = "Ticket #1005 is open and linked to the active outage."


def _tool_messages(calls) -> list[str]:
    found: list[str] = []
    for messages in calls:
        for message in messages:
            if isinstance(message, ToolMessage):
                found.append(str(message.content))
    return found


def _run_manual():
    clock = FixedClock(FIXED_NOW)
    repository = FakeRepository(clock)
    tools = build_tools(repository, "Demo Staff Approver", clock=clock)
    fault_tools = [tool for tool in tools if tool.name in {"check_outage", "open_ticket"}]
    model = FakeChatModel(
        script=[
            ai_tool_call("open_ticket", TOOL_ARGS),
            FINAL_REPLY,
        ]
    )
    agent = build_manual_fault_agent(
        model=model,
        tools=fault_tools,
        system_prompt=SYSTEM_PROMPT,
        run_limit=6,
    )
    result = agent.invoke(
        {"messages": [HumanMessage(content=MESSAGE)]},
        context=DeskContext(customer_id=2, channel="web"),
    )
    return {
        "reply": manual_final_text(result),
        "calls": len(model.calls),
        "tool_messages": _tool_messages(model.calls),
        "rows": repository.count_rows(),
        "tools_seen": model.tools_seen,
        "ticket_id": next(
            (row["id"] for row in repository.ticket_rows() if row["customer_id"] == 2),
            None,
        ),
    }


def _run_create_agent():
    clock = FixedClock(FIXED_NOW)
    repository = FakeRepository(clock)
    tools = build_tools(repository, "Demo Staff Approver", clock=clock)
    fault_tools = [tool for tool in tools if tool.name in {"check_outage", "open_ticket"}]
    model = FakeChatModel(
        script=[
            ai_tool_call("open_ticket", TOOL_ARGS),
            desk_reply_call(FINAL_REPLY, ticket_id=1005, is_new=True),
        ]
    )
    agent = build_fault_agent(
        model=model,
        tools=fault_tools,
        system_prompt=SYSTEM_PROMPT,
        run_limit=6,
    )
    result = agent.invoke(
        {"messages": [HumanMessage(content=MESSAGE)]},
        context=DeskContext(customer_id=2, channel="web"),
    )
    structured = result.get("structured_response")
    reply = getattr(structured, "message", None) or str(structured)
    return {
        "reply": reply,
        "calls": len(model.calls),
        "tool_messages": _tool_messages(model.calls),
        "rows": repository.count_rows(),
        "tools_seen": model.tools_seen,
        "ticket_id": next(
            (row["id"] for row in repository.ticket_rows() if row["customer_id"] == 2),
            None,
        ),
    }


def main() -> int:
    manual = _run_manual()
    create = _run_create_agent()

    print("manual_loop (bind_tools + ToolNode + tools_condition):")
    print(f"  tools_seen={manual['tools_seen']}")
    print(f"  model_calls={manual['calls']} ticket_id={manual['ticket_id']}")
    print(f"  rows={manual['rows']}")
    print(f"  reply={manual['reply']!r}")
    print(f"  tool_result={manual['tool_messages'][0] if manual['tool_messages'] else None!r}")
    print("create_agent (production fault specialist):")
    print(f"  tools_seen={create['tools_seen']}")
    print(f"  model_calls={create['calls']} ticket_id={create['ticket_id']}")
    print(f"  rows={create['rows']}")
    print(f"  reply={create['reply']!r}")
    print(f"  tool_result={create['tool_messages'][0] if create['tool_messages'] else None!r}")

    same = (
        manual["reply"] == create["reply"] == FINAL_REPLY
        and manual["calls"] == create["calls"] == 2
        and manual["ticket_id"] == create["ticket_id"] == 1005
        and manual["rows"] == create["rows"]
        and manual["rows"]["tickets"] == 5
        and manual["tool_messages"] == create["tool_messages"]
        and len(manual["tool_messages"]) == 1
        and '"ticket_id": 1005' in manual["tool_messages"][0].replace("'", '"')
    )
    print(f"manual_vs_create_agent={'EQUIVALENT' if same else 'DIFFERENT'}")
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
