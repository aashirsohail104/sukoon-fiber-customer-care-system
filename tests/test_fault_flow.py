"""Fault-specialist flow, parallel checks, and failure-boundary tests."""

from __future__ import annotations

from sukoon.fakes import FakeChatModel, ai_tool_call, desk_reply_call
from sukoon.guardrails import (
    SAFE_MODEL_ERROR,
    TICKETS_CHECK_UNAVAILABLE_FACT,
)
from sukoon.prompts import current_turn_facts

EXPECTED_SEED_COUNTS = {
    "customers": 8,
    "outages": 2,
    "tickets": 4,
    "ticket_events": 6,
    "credits": 0,
}


def test_customer2_fault_creates_ticket_1005_linked_to_outage_with_one_event(
    make_graph, run_turn, repository
):
    final_reply = "Ticket #1005 is open. Estimated restoration is today at 3:00 PM."
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "customer has no internet"},
            ai_tool_call(
                "open_ticket",
                {"category": "no_internet", "summary": "Internet down at home."},
            ),
            desk_reply_call(final_reply, ticket_id=1005, is_new=True),
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph, "My internet is down.", thread_id="web:2:fault-create", customer_id=2
    )

    assert result["messages"][-1].content == final_reply
    assert result["route"] == "fault"
    assert result["turn"] == 1

    assert repository.count_rows() == {
        "customers": 8,
        "outages": 2,
        "tickets": 5,
        "ticket_events": 7,
        "credits": 0,
    }

    created = [row for row in repository.ticket_rows() if row["id"] == 1005]
    assert len(created) == 1
    ticket = created[0]
    assert ticket["customer_id"] == 2
    assert ticket["category"] == "no_internet"
    assert ticket["status"] == "open"
    assert ticket["priority"] == "high"
    assert ticket["summary"] == "Internet down at home."
    assert ticket["outage_id"] == 1

    view = repository.get_ticket_for_customer(2, 1005)
    assert view is not None
    assert view.outage_id == 1
    assert view.latest_event_kind == "created"
    assert "Linked to active outage 1" in (view.latest_event_note or "")
    assert "ETA" in (view.latest_event_note or "")

    ticket_events = [event for event in repository.event_rows() if event.ticket_id == 1005]
    assert len(ticket_events) == 1
    assert ticket_events[0].kind == "created"


def test_customer1_fault_reuses_ticket_1001_without_new_rows(
    make_graph, run_turn, repository
):
    final_reply = "You already have ticket #1001 open for this issue; our team is on it."
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "existing fault"},
            ai_tool_call(
                "open_ticket",
                {"category": "no_internet", "summary": "Internet is still down."},
            ),
            desk_reply_call(final_reply, ticket_id=1001, is_new=False),
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph, "My internet is down again.", thread_id="web:1:fault-reuse", customer_id=1
    )

    assert result["messages"][-1].content == final_reply
    assert repository.count_rows() == EXPECTED_SEED_COUNTS

    view = repository.get_ticket_for_customer(1, 1001)
    assert view is not None
    assert view.summary == "Internet down after evening outage in Gulshan-e-Iqbal."
    assert len(repository.event_rows()) == 6
    assert all(row["id"] != 1005 for row in repository.ticket_rows())

    last_call_texts = [str(message.content) for message in model.calls[-1]]
    assert any(
        "already have an open ticket for no internet: ticket #1001" in text
        for text in last_call_texts
    )
    assert any("no new ticket was created" in text for text in last_call_texts)


def test_parallel_checks_both_record_facts_for_same_turn(
    make_graph, run_turn
):
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "fault"},
            desk_reply_call("Fault looked up."),
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph, "My internet is down.", thread_id="web:2:parallel", customer_id=2
    )

    facts = result["facts"]
    outage_facts = [fact for fact in facts if fact["kind"] == "outage"]
    ticket_facts = [fact for fact in facts if fact["kind"] == "tickets"]
    assert len(outage_facts) == 1
    assert len(ticket_facts) == 1
    assert outage_facts[0]["turn"] == 1
    assert ticket_facts[0]["turn"] == 1
    assert "Active outage in Gulshan-e-Iqbal" in outage_facts[0]["text"]
    assert "Estimated restoration" in outage_facts[0]["text"]
    assert ticket_facts[0]["text"] == "No unresolved tickets for this customer."


def test_failing_tickets_check_still_reaches_fault_with_safe_unavailable_fact(
    make_graph, run_turn, repository
):
    repository.fail_on.add("list_unresolved_tickets")
    final_reply = "Our system is busy. Please try again in a minute."
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "fault"},
            desk_reply_call(final_reply),
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph, "My internet is down.", thread_id="web:2:ticketfail", customer_id=2
    )

    assert result["messages"][-1].content == final_reply
    assert result["route"] == "fault"
    ticket_facts = [fact for fact in result["facts"] if fact["kind"] == "tickets"]
    assert len(ticket_facts) == 1
    assert ticket_facts[0]["text"] == TICKETS_CHECK_UNAVAILABLE_FACT
    outage_facts = [fact for fact in result["facts"] if fact["kind"] == "outage"]
    assert len(outage_facts) == 1
    assert "Active outage in Gulshan-e-Iqbal" in outage_facts[0]["text"]

    # The safe fact was injected into the fault specialist's prompt.
    assert TICKETS_CHECK_UNAVAILABLE_FACT in model.calls[-1][0].content
    assert repository.count_rows() == EXPECTED_SEED_COUNTS
    assert "injected failure" not in "\n".join(model.all_captured_strings())


def test_early_triage_model_failure_returns_safe_model_error(
    make_graph, run_turn
):
    model = FakeChatModel(script=[RuntimeError("provider secret stack trace")])
    graph = make_graph(model)
    result = run_turn(
        graph, "My internet is down.", thread_id="web:2:triagefail", customer_id=2
    )
    assert len(model.calls) == 1
    assert result["messages"][-1].content == SAFE_MODEL_ERROR
    assert result["route"] == "error"
    assert "secret stack trace" not in "\n".join(
        str(message.content) for message in result["messages"]
    )


def test_turn2_fault_prompt_uses_only_current_turn_facts(
    make_graph, run_turn, repository
):
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "first turn"},
            desk_reply_call("First reply."),
            {"route": "fault", "reason": "second turn"},
            desk_reply_call("Second reply."),
        ]
    )
    graph = make_graph(model)
    context_kwargs = {"thread_id": "web:2:stale", "customer_id": 2}

    first = run_turn(graph, "My internet is down.", **context_kwargs)
    assert first["messages"][-1].content == "First reply."

    # Resolve the outage between turns so the turn-2 live fact differs from turn 1.
    repository._outages[1] = repository._outages[1].model_copy(
        update={"status": "resolved"}
    )

    second = run_turn(graph, "Internet is still down.", **context_kwargs)
    assert second["messages"][-1].content == "Second reply."
    assert second["turn"] == 2

    all_facts = second["facts"]
    assert any(
        fact["turn"] == 1 and "Active outage in Gulshan-e-Iqbal" in fact["text"]
        for fact in all_facts
    )
    turn2 = current_turn_facts(all_facts, 2)
    assert {fact["kind"] for fact in turn2} == {"outage", "tickets"}
    assert all(fact["turn"] == 2 for fact in turn2)
    assert any("No active outage in Gulshan-e-Iqbal." in fact["text"] for fact in turn2)

    turn2_system_prompt = model.calls[-1][0].content
    assert "Outage: No active outage in Gulshan-e-Iqbal." in turn2_system_prompt
    assert "Tickets: No unresolved tickets for this customer." in turn2_system_prompt
    assert "Active outage in Gulshan-e-Iqbal. Estimated restoration" not in turn2_system_prompt
