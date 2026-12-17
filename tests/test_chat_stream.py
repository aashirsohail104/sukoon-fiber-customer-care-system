"""Streaming filter and stream_chat_turn event tests."""

from __future__ import annotations

import json

from langchain_core.messages import AIMessage, AIMessageChunk

from sukoon.chat import ChatStreamFilter, PENDING_APPROVAL_MESSAGE, stream_chat_turn
from sukoon.fakes import FakeChatModel, ai_tool_call, desk_reply_call
from sukoon.guardrails import SAFE_MODEL_ERROR
from sukoon.models import DeskContext


def _event_text(events: list[dict]) -> str:
    return "\n".join(
        value
        for event in events
        for value in event.values()
        if isinstance(value, str)
    )


async def test_fault_turn_stream_emits_phases_tokens_and_no_internal_leaks(
    make_graph, repository
):
    reason = "INTERNAL_REASON_XYZ"
    tool_summary = "Secret summary token ABC"
    final_message = "Thanks. Your service issue is logged and our team is on the way."
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": reason},
            ai_tool_call(
                "open_ticket",
                {"category": "no_internet", "summary": tool_summary},
            ),
            desk_reply_call(final_message, ticket_id=1005, is_new=True),
        ]
    )
    graph = make_graph(model)
    events: list[dict] = []
    async for event in stream_chat_turn(
        graph,
        "My internet is down.",
        thread_id="web:2:stream-fault",
        context=DeskContext(customer_id=2, channel="web"),
    ):
        events.append(event)

    phases = [event["phase"] for event in events if event["type"] == "phase"]
    assert phases == ["understanding", "checking_service", "writing_reply"]

    tokens = [event["text"] for event in events if event["type"] == "token"]
    assert "".join(tokens) == final_message

    done = events[-1]
    assert done == {
        "type": "done",
        "message": final_message,
        "pending_approval": False,
    }

    first_token_index = next(
        index for index, event in enumerate(events) if event["type"] == "token"
    )
    last_phase_index = max(
        index for index, event in enumerate(events) if event["type"] == "phase"
    )
    assert last_phase_index < first_token_index

    rendered_text = _event_text(events)
    for forbidden in (
        reason,
        tool_summary,
        "open_ticket",
        "no_internet",
        "tool_calls",
        "ToolMessage",
        "facts",
        "route",
        "{",
        "}",
    ):
        assert forbidden not in rendered_text
    assert json.dumps(events)  # events are valid JSON-serializable dictionaries
    assert repository.count_rows()["tickets"] == 5


async def test_billing_credit_stream_emits_pending_approval_and_no_tokens(
    make_graph, repository
):
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 1000}),
        ]
    )
    graph = make_graph(model)
    events: list[dict] = []
    async for event in stream_chat_turn(
        graph,
        "Please issue a credit of PKR 1000 on ticket 1003.",
        thread_id="web:7:stream-credit",
        context=DeskContext(customer_id=7, channel="web"),
    ):
        events.append(event)

    assert not any(event["type"] == "token" for event in events)
    pending = [event for event in events if event["type"] == "pending_approval"]
    assert pending == [
        {"type": "pending_approval", "message": PENDING_APPROVAL_MESSAGE}
    ]
    assert events[-1] == {
        "type": "done",
        "message": "",
        "pending_approval": True,
    }
    assert repository.credit_rows() == []
    assert len(model.calls) == 2


def test_chat_stream_filter_discards_text_emitted_with_tool_calls():
    tool_call = {
        "name": "issue_credit",
        "args": {"ticket_id": 1003, "amount": 1000},
        "id": "call_credit_1",
        "type": "tool_call",
    }
    message = AIMessage(
        content="Your credit of PKR 1000 is approved!",
        tool_calls=[tool_call],
        id="msg-tool-1",
    )

    first = ChatStreamFilter()
    assert first.process_messages(message, {"langgraph_node": "billing"}) == []
    assert first.process_updates({"billing": {"messages": [message]}}) == []
    assert first.finalize() == []
    assert first.final_text == ""

    second = ChatStreamFilter()
    assert (
        second.process_messages(
            AIMessageChunk(content="Your credit is", id="msg-tool-2"),
            {"langgraph_node": "billing"},
        )
        == []
    )
    assert (
        second.process_messages(
            AIMessage(content="", tool_calls=[tool_call], id="msg-tool-2"),
            {"langgraph_node": "billing"},
        )
        == []
    )
    assert second.finalize() == []
    assert second.final_text == ""
    assert "approved" not in second.final_text.lower()


async def test_empty_or_whitespace_message_yields_error_and_done(make_graph):
    model = FakeChatModel(script=[])
    graph = make_graph(model)
    for message in ("", "   ", "\n\t"):
        events: list[dict] = []
        async for event in stream_chat_turn(
            graph,
            message,
            thread_id="web:1:empty",
            context=DeskContext(customer_id=1, channel="web"),
        ):
            events.append(event)
        assert events == [
            {
                "type": "error",
                "message": "Please type a message about your Sukoon Fiber service.",
            },
            {
                "type": "done",
                "message": "",
                "pending_approval": False,
                "error": True,
            },
        ]
    assert len(model.calls) == 0


async def test_model_exception_yields_safe_model_error_and_done(make_graph):
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "bill question"},
            RuntimeError("provider secret stack token leaked"),
        ]
    )
    graph = make_graph(model)
    events: list[dict] = []
    async for event in stream_chat_turn(
        graph,
        "Why is my bill so high?",
        thread_id="web:7:stream-exception",
        context=DeskContext(customer_id=7, channel="web"),
    ):
        events.append(event)

    errors = [event for event in events if event["type"] == "error"]
    assert errors == [{"type": "error", "message": SAFE_MODEL_ERROR}]
    done = events[-1]
    assert done["type"] == "done"
    assert done["message"] == SAFE_MODEL_ERROR
    assert done["pending_approval"] is False
    assert done["error"] is True
    serialized = json.dumps(events)
    assert "provider secret" not in serialized
    assert "RuntimeError" not in serialized


async def test_interrupt_capture_survives_error_after_interrupt_event():
    """A stream cut off after the pending notice still exposes the interrupt.

    The staff console registers credit proposals from ``interrupt_capture``;
    an error raised by the graph right after the interrupt must not lose it.
    """

    interrupt_value = {
        "action_requests": [
            {
                "name": "issue_credit",
                "args": {"ticket_id": 1003, "amount": 5500},
                "description": "Review this proposed bill credit.",
            }
        ],
        "review_configs": [{"description": "Review this proposed bill credit."}],
    }

    class _Interrupt:
        def __init__(self, value):
            self.value = value

    class _InterruptThenFailGraph:
        async def astream(self, *args, **kwargs):
            yield "updates", {"__interrupt__": [_Interrupt(interrupt_value)]}
            raise RuntimeError("stream dropped after interrupt")

    capture: dict = {}
    events: list[dict] = []
    async for event in stream_chat_turn(
        _InterruptThenFailGraph(),
        "I have been charged twice. Please credit one month.",
        thread_id="web:7:interrupt-then-error",
        context=DeskContext(customer_id=7, channel="web"),
        interrupt_capture=capture,
    ):
        events.append(event)

    pending = [event for event in events if event["type"] == "pending_approval"]
    assert len(pending) == 1
    assert capture.get("interrupts") == [interrupt_value]
    done = events[-1]
    assert done["type"] == "done"
    assert done["pending_approval"] is True
    assert done["error"] is True

    from sukoon.staff import pending_actions_from_interrupts

    actions = pending_actions_from_interrupts(capture["interrupts"])
    assert len(actions) == 1
    assert actions[0]["tool_name"] == "issue_credit"
    assert actions[0]["args"] == {"ticket_id": 1003, "amount": 5500}


def test_chat_stream_filter_maps_limit_diagnostic_to_safe_model_error():
    stream_filter = ChatStreamFilter()
    events = stream_filter.process_updates(
        {
            "fault": {
                "messages": [
                    AIMessage(
                        content="Model call limits exceeded: run limit (6/6)",
                        id="limit-msg-1",
                    )
                ]
            }
        }
    )
    assert stream_filter.final_text == SAFE_MODEL_ERROR
    tokens = "".join(
        event["text"] for event in events if event["type"] == "token"
    )
    assert tokens == SAFE_MODEL_ERROR
    rendered = _event_text(events)
    assert "exceeded" not in rendered.lower()
    assert "limit" not in rendered.lower()
