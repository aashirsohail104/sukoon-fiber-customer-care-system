"""Deterministic guardrails, routing shortcuts, and PII-redaction tests."""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.messages import HumanMessage

from sukoon.agents import build_fault_agent
from sukoon.fakes import FakeChatModel, desk_reply_call
from sukoon.guardrails import (
    FIXED_REFUSAL,
    SAFE_BUSY,
    SAFE_MODEL_ERROR,
    SAFE_TOOL_ERROR,
    is_clear_status_request,
    is_obviously_off_topic,
)
from sukoon.models import DeskContext
from sukoon.tools import build_tools

RAW_EMAIL = "ayesha.khan@example.com"
RAW_CNIC = "12345-1234567-1"
PII_MESSAGE = (
    f"Please note my email {RAW_EMAIL} and CNIC {RAW_CNIC}; my internet is down."
)


def _iter_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _iter_strings(key)
            yield from _iter_strings(item)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            yield from _iter_strings(item)
    else:
        content = getattr(value, "content", None)
        if content is not None:
            yield from _iter_strings(content)
        tool_calls = getattr(value, "tool_calls", None)
        if tool_calls:
            yield from _iter_strings(tool_calls)


def test_fixed_safe_messages_exact_strings():
    assert FIXED_REFUSAL == (
        "I can help only with Sukoon Fiber service, complaints, tickets, and billing. "
        "I can't help with that request. If you have an internet or billing issue, "
        "please tell me what's happening."
    )
    assert SAFE_BUSY == "Our system is busy. Please try again in a minute."
    assert SAFE_MODEL_ERROR == SAFE_BUSY
    assert SAFE_TOOL_ERROR == SAFE_BUSY


@pytest.mark.parametrize("message", ["Tell me a joke", "What is the capital of France?"])
def test_deterministic_off_topic_refused_with_zero_model_calls(
    make_graph, run_turn, message, repository
):
    assert is_obviously_off_topic(message) is True
    model = FakeChatModel(script=[])
    graph = make_graph(model)
    result = run_turn(
        graph, message, thread_id="web:2:offtopic", customer_id=2
    )
    assert len(model.calls) == 0
    assert result["route"] == "refuse"
    assert result["messages"][-1].content == FIXED_REFUSAL
    assert repository.count_rows()["tickets"] == 4


def test_mixed_joke_and_internet_message_goes_to_triage(make_graph, run_turn):
    message = "Tell me a joke about my slow internet connection"
    assert is_obviously_off_topic(message) is False
    assert is_clear_status_request(message) is False
    model = FakeChatModel(script=[{"route": "refuse", "reason": "joke only"}])
    graph = make_graph(model)
    result = run_turn(graph, message, thread_id="web:2:mixed", customer_id=2)
    assert len(model.calls) == 1
    assert result["route"] == "refuse"
    assert result["messages"][-1].content == FIXED_REFUSAL


def test_clear_status_shortcut_zero_model_calls_for_ticket_and_no_ticket(
    make_graph, run_turn
):
    model = FakeChatModel(script=[])
    graph = make_graph(model)
    message = "What is the status of my ticket?"

    first = run_turn(graph, message, thread_id="web:1:status", customer_id=1)
    first_text = first["messages"][-1].content
    assert "Ticket #1001" in first_text
    assert "open" in first_text
    assert "Internet down after evening outage" in first_text

    second = run_turn(graph, message, thread_id="web:2:status", customer_id=2)
    assert second["messages"][-1].content == "You have no unresolved tickets right now."
    assert len(model.calls) == 0


@pytest.mark.parametrize(
    "message",
    ["My internet is down.", "Something is wrong with my connection"],
)
def test_ambiguous_or_fault_messages_go_through_triage(
    make_graph, run_turn, message
):
    assert is_obviously_off_topic(message) is False
    assert is_clear_status_request(message) is False
    model = FakeChatModel(script=[{"route": "refuse", "reason": "scripted"}])
    graph = make_graph(model)
    result = run_turn(graph, message, thread_id="web:2:triage", customer_id=2)
    assert len(model.calls) == 1
    assert result["route"] == "refuse"


async def test_graph_ingress_redacts_pii_from_model_input_and_checkpoint(
    make_graph,
):
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "internet down"},
            desk_reply_call("Your report has been recorded."),
        ]
    )
    graph = make_graph(model)
    config = {"configurable": {"thread_id": "web:1:pii"}}
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content=PII_MESSAGE)]},
        config=config,
        context=DeskContext(customer_id=1, channel="web"),
    )
    assert result["messages"][-1].content == "Your report has been recorded."

    captured = model.all_captured_strings()
    joined = "\n".join(captured)
    assert RAW_EMAIL not in joined
    assert RAW_CNIC not in joined
    assert "[REDACTED_EMAIL]" in joined
    assert "[REDACTED_CNIC]" in joined

    state = await graph.aget_state(config)
    state_strings = list(_iter_strings(state.values))
    state_joined = "\n".join(state_strings)
    assert RAW_EMAIL not in state_joined
    assert RAW_CNIC not in state_joined
    assert "[REDACTED_EMAIL]" in state_joined
    assert "[REDACTED_CNIC]" in state_joined


def test_direct_fault_agent_pii_middleware_redacts_model_input(
    repository, clock
):
    model = FakeChatModel(script=[desk_reply_call("Noted.")])
    tools = build_tools(repository, approver_name="Ops Lead Zara", clock=clock)
    agent = build_fault_agent(
        model=model,
        tools=tools,
        system_prompt="You are a helpful fault specialist.",
    )
    result = agent.invoke(
        {"messages": [HumanMessage(content=PII_MESSAGE)]},
        context=DeskContext(customer_id=1, channel="web"),
    )
    structured = result.get("structured_response")
    assert getattr(structured, "message", None) == "Noted."

    captured = model.all_captured_strings()
    joined = "\n".join(captured)
    assert RAW_EMAIL not in joined
    assert RAW_CNIC not in joined
    assert "[REDACTED_EMAIL]" in joined
    assert "[REDACTED_CNIC]" in joined
