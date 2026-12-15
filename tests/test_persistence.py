"""Thread identity and checkpoint persistence/restart tests."""

from __future__ import annotations

import pytest

from sukoon.auth import make_thread_id
from sukoon.fakes import FakeChatModel, ai_tool_call, desk_reply_call


def test_restart_same_thread_recalls_earlier_human_and_assistant_history(
    make_graph, run_turn, repository
):
    fault_reply = "Ticket #1005 opened for your internet issue."
    model1 = FakeChatModel(
        script=[
            {"route": "fault", "reason": "fault"},
            ai_tool_call(
                "open_ticket",
                {"category": "no_internet", "summary": "Internet down after storm."},
            ),
            desk_reply_call(fault_reply, ticket_id=1005, is_new=True),
        ]
    )
    graph1 = make_graph(model1)
    first = run_turn(
        graph1, "My internet is down.", thread_id="web:2:s1", customer_id=2
    )
    assert first["messages"][-1].content == fault_reply
    assert repository.count_rows()["tickets"] == 5

    billing_reply = "Your bill for this month is PKR 3,500."
    model2 = FakeChatModel(
        script=[
            {"route": "billing", "reason": "bill question"},
            billing_reply,
        ]
    )
    graph2 = make_graph(model2)
    second = run_turn(
        graph2,
        "What about the bill for that ticket?",
        thread_id="web:2:s1",
        customer_id=2,
    )
    assert second["messages"][-1].content == billing_reply

    billing_call_texts = [str(message.content) for message in model2.calls[-1]]
    assert "My internet is down." in billing_call_texts
    assert fault_reply in billing_call_texts
    assert "What about the bill for that ticket?" in billing_call_texts

    all_text = "\n".join(model2.all_captured_strings())
    assert "My internet is down." in all_text
    assert fault_reply in all_text
    state_texts = [str(message.content) for message in second["messages"]]
    assert "My internet is down." in state_texts
    assert fault_reply in state_texts


def test_different_threads_do_not_share_history(
    make_graph, run_turn
):
    model1 = FakeChatModel(
        script=[
            {"route": "fault", "reason": "fault"},
            desk_reply_call("Thread A fault reply."),
        ]
    )
    graph1 = make_graph(model1)
    first = run_turn(
        graph1, "My internet is down.", thread_id="web:2:threadA", customer_id=2
    )
    assert first["messages"][-1].content == "Thread A fault reply."

    model2 = FakeChatModel(
        script=[
            {"route": "billing", "reason": "bill question"},
            "Thread B billing reply.",
        ]
    )
    graph2 = make_graph(model2)
    second = run_turn(
        graph2,
        "What about the bill for that ticket?",
        thread_id="web:2:threadB",
        customer_id=2,
    )
    assert second["messages"][-1].content == "Thread B billing reply."
    captured = "\n".join(model2.all_captured_strings())
    assert "My internet is down." not in captured
    assert "Thread A fault reply." not in captured
    assert [str(message.content) for message in second["messages"]] == [
        "What about the bill for that ticket?",
        "Thread B billing reply.",
    ]


def test_make_thread_id_rejects_invalid_inputs():
    cases = [
        ("", 1, "s"),
        ("   ", 1, "s"),
        (None, 1, "s"),
        ("web", True, "s"),
        ("web", 0, "s"),
        ("web", -1, "s"),
        ("web", 1.5, "s"),
        ("web", "1", "s"),
        ("web", 1, ""),
        ("web", 1, "   "),
        ("web", 1, None),
    ]
    for channel, customer_id, session_id in cases:
        with pytest.raises(ValueError):
            make_thread_id(channel, customer_id, session_id)  # type: ignore[arg-type]


def test_make_thread_id_differs_by_customer_and_session():
    base = make_thread_id("web", 1, "session-a")
    assert base == "web:1:session-a"
    other_customer = make_thread_id("web", 2, "session-a")
    other_session = make_thread_id("web", 1, "session-b")
    assert len({base, other_customer, other_session}) == 3
    assert make_thread_id(" web ", 1, " session-a ") == "web:1:session-a"
