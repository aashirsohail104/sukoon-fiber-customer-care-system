"""Stretch goal tests: bill explainer, time travel, outage detection, manual loop, Roman Urdu."""

from __future__ import annotations

from datetime import timedelta

import pytest
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from sukoon.agents import build_fault_agent
from sukoon.fakes import FakeChatModel, ai_tool_call, desk_reply_call
from sukoon.guardrails import (
    FIXED_REFUSAL_ROMAN_URDU,
    is_clear_status_request,
    is_obviously_off_topic,
    is_roman_urdu,
)
from sukoon.manual_loop import build_manual_fault_agent, manual_final_text
from sukoon.models import DeskContext
from sukoon.time_travel import (
    TimeTravelError,
    find_pre_triage_checkpoint,
    replay_before_triage,
)
from sukoon.tools import (
    build_tools,
    explain_bill_impl,
    issue_credit_impl,
    open_ticket_impl,
)


def _interrupt_values(result):
    values = []
    for item in result.get("__interrupt__") or []:
        values.append(getattr(item, "value", item))
    return values


def _seed_three_johar_town_tickets(repository):
    created = []
    for customer_id in (4, 5, 6):
        result = repository.open_or_reuse_ticket(
            customer_id, "no_internet", f"Internet down at home ({customer_id})."
        )
        created.append(result.ticket_id)
    return created


# ---------------------------------------------------------------------------
# Stretch B - bill explainer specialist from actual plan/bill
# ---------------------------------------------------------------------------


def test_stretch_b_explain_bill_uses_real_plan_credits_and_invents_no_charges(
    repository, clock
):
    initial = explain_bill_impl(repository, 7, "Asia/Karachi")
    lines = initial.splitlines()
    assert lines[0] == "Plan: Fiber 50 Mbps"
    assert lines[1] == "Monthly fee: PKR 5,500"
    assert "Credits on record: none" in lines
    assert "Net bill after credits: PKR 5,500" in lines
    assert "No other charges, taxes, or add-ons are recorded in the billing system." in lines
    # No invented fee lines/amounts.
    assert "PKR 5,900" not in initial
    assert "late fee" not in initial.lower()
    assert "discount" not in initial.lower()

    result = issue_credit_impl(repository, 7, 1003, 2000, "Ops Lead Zara")
    assert "Credit of PKR 2,000" in result

    after = explain_bill_impl(repository, 7, "Asia/Karachi")
    assert "Plan: Fiber 50 Mbps" in after
    assert "Monthly fee: PKR 5,500" in after
    assert "Credit #1 on ticket #1003: PKR 2,000 (approved by Ops Lead Zara" in after
    assert "Net bill after credits: PKR 3,500" in after
    assert "No other charges, taxes, or add-ons are recorded in the billing system." in after

    other = explain_bill_impl(repository, 1, "Asia/Karachi")
    assert other.splitlines()[0] == "Plan: Fiber 20 Mbps"
    assert other.splitlines()[1] == "Monthly fee: PKR 3,500"


def test_stretch_b_billing_agent_uses_bill_explainer_agent_as_tool(
    make_graph, run_turn
):
    explainer_answer = (
        "Plan: Fiber 50 Mbps\n"
        "Monthly fee: PKR 5,500\n"
        "Credits on record: none\n"
        "Net bill after credits: PKR 5,500\n"
        "No other charges, taxes, or add-ons are recorded in the billing system."
    )
    final_reply = (
        "Your plan is Fiber 50 Mbps at PKR 5,500 per month. There are no other "
        "recorded charges."
    )
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "explain bill"},
            ai_tool_call("bill_explainer", {"question": "Please explain my bill."}),
            ai_tool_call("explain_bill", {}),
            explainer_answer,
            final_reply,
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph,
        "Please explain my bill line by line.",
        thread_id="web:7:bill-explainer",
        customer_id=7,
    )
    assert result["route"] == "billing"
    assert result["messages"][-1].content == final_reply

    # Billing agent was bound to the bill_explainer agent-tool; the explainer
    # agent itself was bound to the real explain_bill tool.
    assert any("bill_explainer" in names for names in model.tools_seen)
    assert any(
        "explain_bill" in names and "bill_explainer" not in names
        for names in model.tools_seen
    )
    captured = "\n".join(model.all_captured_strings())
    assert "Fiber 50 Mbps" in captured
    assert "Monthly fee: PKR 5,500" in captured
    assert "No other charges, taxes, or add-ons" in captured
    assert "PSO" not in captured  # no invented fuel/other add-on
    assert len(model.calls) == 5


# ---------------------------------------------------------------------------
# Stretch C - time travel before triage with changed message
# ---------------------------------------------------------------------------


def test_stretch_c_replay_before_triage_changes_route_fault_to_billing(
    make_graph, run_turn
):
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "internet down"},
            desk_reply_call("Fault reply."),
            {"route": "billing", "reason": "billing question"},
            "Billing reply.",
        ]
    )
    graph = make_graph(model)
    thread_id = "web:2:time-travel"
    original = run_turn(
        graph, "My internet is down.", thread_id=thread_id, customer_id=2
    )
    assert original["route"] == "fault"
    assert original["messages"][-1].content == "Fault reply."

    pre = find_pre_triage_checkpoint(graph, thread_id)
    assert pre.original_route == "fault"
    assert pre.checkpoint_id
    assert "My internet is down." in pre.original_messages

    replay = replay_before_triage(
        graph,
        thread_id=thread_id,
        changed_message="I was charged twice.",
        context=DeskContext(customer_id=2, channel="web"),
    )
    assert replay.original_route == "fault"
    assert replay.replayed_route == "billing"
    assert replay.replayed_route != replay.original_route
    assert replay.replayed_last_message == "Billing reply."
    assert replay.pre_triage_checkpoint_id == pre.checkpoint_id
    assert len(model.calls) == 4

    # History keeps both the original and forked branch.
    history = list(graph.get_state_history({"configurable": {"thread_id": thread_id}}))
    assert any(snapshot.values.get("route") == "fault" for snapshot in history)
    assert any(snapshot.values.get("route") == "billing" for snapshot in history)


def test_stretch_c_missing_pre_triage_checkpoint_raises_clean_error(
    make_graph, run_turn
):
    graph = make_graph(FakeChatModel(script=[]))
    run_turn(
        graph,
        "Tell me a joke about cricket.",
        thread_id="web:2:no-triage",
        customer_id=2,
    )
    with pytest.raises(TimeTravelError):
        find_pre_triage_checkpoint(graph, "web:2:no-triage")
    with pytest.raises(TimeTravelError):
        replay_before_triage(
            graph,
            thread_id="web:2:no-triage",
            changed_message="I was charged twice.",
            context=DeskContext(customer_id=2, channel="web"),
        )


def test_stretch_c_time_travel_refuses_production_database():
    from sukoon.time_travel import ensure_dev_database

    prod = "postgresql://user:secret@ep-prod.neon.tech/neondb?sslmode=require"
    dev = "postgresql://user:secret@ep-dev.neon.tech/neondb?sslmode=require"
    ensure_dev_database(dev, prod)
    with pytest.raises(TimeTravelError):
        ensure_dev_database(prod, prod)
    with pytest.raises(TimeTravelError):
        ensure_dev_database("", prod)


# ---------------------------------------------------------------------------
# Stretch D - automatic outage proposal + engineer interrupt
# ---------------------------------------------------------------------------


def test_stretch_d_three_area_tickets_interrupt_before_writing_outage_and_resume(
    make_graph, run_turn, repository, clock
):
    created = _seed_three_johar_town_tickets(repository)
    assert created == [1005, 1006, 1007]
    assert repository.find_active_outage("Johar Town") is None
    assert repository.count_rows()["outages"] == 2

    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "internet down"},
            desk_reply_call("Thanks, we have recorded your fault."),
        ]
    )
    graph = make_graph(model)
    config = {"configurable": {"thread_id": "web:5:outage-proposal"}}
    context = DeskContext(customer_id=5, channel="web")
    paused = graph.invoke(
        {"messages": [HumanMessage(content="My internet is down.")]},
        config=config,
        context=context,
    )

    values = _interrupt_values(paused)
    assert len(values) == 1
    payload = values[0]
    assert payload["type"] == "outage_confirmation"
    assert payload["area"] == "Johar Town"
    assert payload["ticket_count"] == 3
    assert payload["window_minutes"] == 30
    assert "3 tickets" in payload["proposed_note"]
    # Paused BEFORE writing anything to outages.
    assert repository.find_active_outage("Johar Town") is None
    assert repository.count_rows()["outages"] == 2
    assert graph.get_state(config).next == ("outage_watch",)

    resumed = graph.invoke(
        Command(resume={"approved": True, "engineer": "Engr. Sara"}),
        config=config,
        context=context,
    )
    assert "__interrupt__" not in resumed
    outage = repository.find_active_outage("Johar Town")
    assert outage is not None
    assert outage.area == "Johar Town"
    assert outage.id == 3
    assert outage.eta == clock.now() + timedelta(hours=3)
    assert outage.note == (
        "Auto-proposed outage in Johar Town: 3 tickets opened within 30 minutes. "
        "Confirmed by network engineer Engr. Sara."
    )
    assert repository.count_rows()["outages"] == 3

    from sukoon.tools import check_outage_impl

    outage_text = check_outage_impl(repository, 5, "Johar Town", clock=clock)
    assert "There is an active outage in Johar Town." in outage_text
    assert "Estimated restoration:" in outage_text


def test_stretch_d_engineer_reject_writes_no_outage(make_graph, repository):
    _seed_three_johar_town_tickets(repository)
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "internet down"},
            desk_reply_call("Thanks, we have recorded your fault."),
        ]
    )
    graph = make_graph(model)
    config = {"configurable": {"thread_id": "web:5:outage-reject"}}
    context = DeskContext(customer_id=5, channel="web")
    paused = graph.invoke(
        {"messages": [HumanMessage(content="My internet is down.")]},
        config=config,
        context=context,
    )
    assert _interrupt_values(paused)

    resumed = graph.invoke(
        Command(resume={"approved": False}),
        config=config,
        context=context,
    )
    assert "__interrupt__" not in resumed
    assert repository.find_active_outage("Johar Town") is None
    assert repository.count_rows()["outages"] == 2


def test_stretch_d_two_recent_tickets_do_not_propose_outage(
    make_graph, run_turn, repository
):
    repository.open_or_reuse_ticket(4, "no_internet", "Down.")
    repository.open_or_reuse_ticket(5, "no_internet", "Down.")
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "internet down"},
            desk_reply_call("Thanks."),
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph,
        "My internet is down.",
        thread_id="web:6:no-proposal",
        customer_id=6,
    )
    assert "__interrupt__" not in result
    assert repository.count_rows()["outages"] == 2


# ---------------------------------------------------------------------------
# Stretch E - manual fault loop vs create_agent
# ---------------------------------------------------------------------------


def test_stretch_e_manual_loop_bind_tools_toolnode_tools_condition_matches_create_agent(
    repository, clock
):
    fault_tools = [
        tool
        for tool in build_tools(repository, "Ops Lead Zara", clock=clock)
        if tool.name in {"check_outage", "open_ticket"}
    ]
    args = {
        "category": "no_internet",
        "summary": "Internet stopped working an hour ago.",
    }
    manual_model = FakeChatModel(
        script=[
            ai_tool_call("open_ticket", args),
            "Ticket #1005 is open and linked to the active outage.",
        ]
    )
    manual_agent = build_manual_fault_agent(
        model=manual_model,
        tools=fault_tools,
        system_prompt="You are the fault specialist.",
        run_limit=3,
    )
    manual_result = manual_agent.invoke(
        {"messages": [HumanMessage(content="My internet is down.")]},
        context=DeskContext(customer_id=2, channel="web"),
    )
    assert manual_model.tools_seen == [["check_outage", "open_ticket"]]
    assert manual_final_text(manual_result) == (
        "Ticket #1005 is open and linked to the active outage."
    )
    assert repository.count_rows() == {
        "customers": 8,
        "outages": 2,
        "tickets": 5,
        "ticket_events": 7,
        "credits": 0,
    }
    assert repository.ticket_rows()[-1]["id"] == 1005
    assert len(manual_model.calls) == 2
    manual_tool_messages = [
        message
        for message in manual_model.calls[-1]
        if getattr(message, "type", None) == "tool"
    ]
    assert len(manual_tool_messages) == 1
    assert '"ticket_id": 1005' in str(manual_tool_messages[0].content)

    # The same scripted turn through create_agent (structured DeskReply).
    from sukoon.fakes import FakeRepository

    create_repo = FakeRepository(clock)
    create_tools = [
        tool
        for tool in build_tools(create_repo, "Ops Lead Zara", clock=clock)
        if tool.name in {"check_outage", "open_ticket"}
    ]
    create_model = FakeChatModel(
        script=[
            ai_tool_call("open_ticket", args),
            desk_reply_call(
                "Ticket #1005 is open and linked to the active outage.",
                ticket_id=1005,
                is_new=True,
            ),
        ]
    )
    create_agent = build_fault_agent(
        model=create_model,
        tools=create_tools,
        system_prompt="You are the fault specialist.",
        run_limit=3,
    )
    create_result = create_agent.invoke(
        {"messages": [HumanMessage(content="My internet is down.")]},
        context=DeskContext(customer_id=2, channel="web"),
    )
    structured = create_result["structured_response"]
    assert structured.message == manual_final_text(manual_result)
    assert create_repo.count_rows() == repository.count_rows()
    assert len(create_model.calls) == len(manual_model.calls) == 2
    assert create_model.tools_seen[0][:2] == ["check_outage", "open_ticket"]
    assert "DeskReply" in create_model.tools_seen[0]


# ---------------------------------------------------------------------------
# Stretch F - Roman Urdu replies preserve safety, DB, and tool behavior
# ---------------------------------------------------------------------------


def test_stretch_f_roman_urdu_markers_and_off_topic_refusal_zero_model_calls(
    make_graph, run_turn, repository
):
    message = "Mujhe cricket ke baare mein joke batao."
    assert is_roman_urdu(message) is True
    assert is_obviously_off_topic(message) is True
    model = FakeChatModel(script=[])
    graph = make_graph(model)
    result = run_turn(
        graph,
        message,
        thread_id="web:2:roman-urdu-joke",
        customer_id=2,
    )
    assert len(model.calls) == 0
    assert result["route"] == "refuse"
    assert result["language"] == "roman_urdu"
    assert result["messages"][-1].content == FIXED_REFUSAL_ROMAN_URDU
    assert repository.count_rows() == {
        "customers": 8,
        "outages": 2,
        "tickets": 4,
        "ticket_events": 6,
        "credits": 0,
    }


def test_stretch_f_roman_urdu_status_uses_deterministic_db_reply_no_model(
    make_graph, run_turn
):
    message = "Mera ticket ka status batao."
    assert is_roman_urdu(message) is True
    assert is_clear_status_request(message) is True
    model = FakeChatModel(script=[])
    graph = make_graph(model)
    result = run_turn(
        graph,
        message,
        thread_id="web:1:roman-urdu-status",
        customer_id=1,
    )
    assert len(model.calls) == 0
    assert result["route"] == "status"
    assert result["language"] == "roman_urdu"
    text = result["messages"][-1].content
    assert text.startswith("Aap ke unresolved tickets:")
    assert "Ticket #1001" in text
    assert "Khulasa: No internet since this morning." in text


def test_stretch_f_roman_urdu_fault_prompt_and_one_ticket_db_behavior_unchanged(
    make_graph, run_turn, repository
):
    roman_reply = (
        "Ticket #1005 khul gaya hai aur active outage se link hai. "
        "Estimated restoration: Tue 15 Dec 2026, 03:00 PM PKT."
    )
    message = "Mera internet nahi chal raha."
    assert is_roman_urdu(message) is True
    assert is_obviously_off_topic(message) is False
    assert is_clear_status_request(message) is False
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "internet nahi chal raha"},
            ai_tool_call(
                "open_ticket",
                {"category": "no_internet", "summary": "Internet not working."},
            ),
            desk_reply_call(roman_reply, ticket_id=1005, is_new=True),
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph,
        message,
        thread_id="web:2:roman-urdu-fault",
        customer_id=2,
    )
    assert result["route"] == "fault"
    assert result["language"] == "roman_urdu"
    assert result["messages"][-1].content == roman_reply
    assert repository.count_rows() == {
        "customers": 8,
        "outages": 2,
        "tickets": 5,
        "ticket_events": 7,
        "credits": 0,
    }
    created = [row for row in repository.ticket_rows() if row["id"] == 1005]
    assert len(created) == 1
    assert created[0]["outage_id"] == 1
    events = [event for event in repository.event_rows() if event.ticket_id == 1005]
    assert len(events) == 1
    # Fault agent model call has the Roman Urdu language rule injected.
    fault_prompt = model.calls[1][0].content
    assert "LANGUAGE RULE" in fault_prompt
    assert "Roman Urdu" in fault_prompt
    # Ticket ids/ETA values remain factual, from the tool result.
    assert '"ticket_id": 1005' in str(model.calls[-1][-1].content)


def test_stretch_f_roman_urdu_credit_request_still_pauses_for_staff_and_writes_nothing(
    make_graph, repository
):
    message = "Mera bill do baar charge hua hai, ek mahina credit karo."
    assert is_roman_urdu(message) is True
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request in Roman Urdu"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 5500}),
        ]
    )
    graph = make_graph(model)
    config = {"configurable": {"thread_id": "web:7:roman-urdu-credit"}}
    paused = graph.invoke(
        {"messages": [HumanMessage(content=message)]},
        config=config,
        context=DeskContext(customer_id=7, channel="web"),
    )
    assert "__interrupt__" in paused
    assert repository.credit_rows() == []
    actions = _interrupt_values(paused)[0]["action_requests"]
    assert actions[0]["name"] == "issue_credit"
    assert actions[0]["args"] == {"ticket_id": 1003, "amount": 5500}
    assert "approved_by" not in actions[0]["args"]
    billing_prompt = model.calls[1][0].content
    assert "LANGUAGE RULE" in billing_prompt
    assert "Roman Urdu" in billing_prompt


def test_one_month_credit_amount_is_resolved_from_db_monthly_fee(
    make_graph, repository
):
    message = "I was charged twice. Please credit one month."
    # The live model previously proposed an arbitrary half-month amount.
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 2500}),
        ]
    )
    graph = make_graph(model)
    config = {"configurable": {"thread_id": "web:7:one-month-db-fee"}}
    paused = graph.invoke(
        {"messages": [HumanMessage(content=message)]},
        config=config,
        context=DeskContext(customer_id=7, channel="web"),
    )
    assert "__interrupt__" in paused
    assert repository.credit_rows() == []
    actions = _interrupt_values(paused)[0]["action_requests"]
    assert actions[0]["name"] == "issue_credit"
    assert actions[0]["args"] == {"ticket_id": 1003, "amount": 5500}
    # Prompt also carries the trusted DB fee for the model.
    billing_prompt = model.calls[1][0].content
    assert "Monthly fee: PKR 5,500" in billing_prompt


def test_explicit_credit_amount_is_not_rewritten_by_monthly_fee_middleware(
    make_graph, repository
):
    message = "Please issue a credit of PKR 200 on ticket 1003."
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "explicit partial credit"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 200}),
        ]
    )
    graph = make_graph(model)
    config = {"configurable": {"thread_id": "web:7:explicit-credit-amount"}}
    paused = graph.invoke(
        {"messages": [HumanMessage(content=message)]},
        config=config,
        context=DeskContext(customer_id=7, channel="web"),
    )
    assert "__interrupt__" in paused
    actions = _interrupt_values(paused)[0]["action_requests"]
    assert actions[0]["args"] == {"ticket_id": 1003, "amount": 200}


def test_one_month_credit_in_roman_urdu_is_resolved_from_db_monthly_fee(
    make_graph, repository
):
    message = "Mera bill do baar charge hua hai, ek mahina credit karo."
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "roman urdu credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 1000}),
        ]
    )
    graph = make_graph(model)
    config = {"configurable": {"thread_id": "web:7:roman-one-month-db-fee"}}
    paused = graph.invoke(
        {"messages": [HumanMessage(content=message)]},
        config=config,
        context=DeskContext(customer_id=7, channel="web"),
    )
    assert "__interrupt__" in paused
    actions = _interrupt_values(paused)[0]["action_requests"]
    assert actions[0]["args"] == {"ticket_id": 1003, "amount": 5500}


# ---------------------------------------------------------------------------
# Step 8 concurrency helper + SQL injection containment
# ---------------------------------------------------------------------------


def test_step6_explicit_ticket_status_shortcut_enforces_ownership(make_graph, run_turn):
    model = FakeChatModel(script=[])
    graph = make_graph(model)
    denied = run_turn(
        graph,
        "What is the status of ticket 1003?",
        thread_id="web:3:ownership-shortcut",
        customer_id=3,
    )
    assert len(model.calls) == 0
    assert denied["route"] == "status"
    assert denied["messages"][-1].content == (
        "I couldn't find a ticket with that number on your account."
    )
    assert "1003" not in denied["messages"][-1].content
    assert "Charged twice" not in denied["messages"][-1].content

    allowed = run_turn(
        graph,
        "What is the status of ticket 1003?",
        thread_id="web:7:ownership-shortcut",
        customer_id=7,
    )
    assert len(model.calls) == 0
    assert allowed["route"] == "status"
    allowed_text = allowed["messages"][-1].content
    assert "Ticket #1003" in allowed_text
    assert "Charged twice this month." in allowed_text
    assert "billing" in allowed_text


def test_step8_concurrent_open_ticket_impl_asyncio_gather_leaves_one_row(
    repository, clock
):
    import asyncio

    async def run():
        return await asyncio.gather(
            asyncio.to_thread(
                open_ticket_impl,
                repository,
                2,
                "no_internet",
                "Concurrent request A.",
                clock,
                "Asia/Karachi",
            ),
            asyncio.to_thread(
                open_ticket_impl,
                repository,
                2,
                "no_internet",
                "Concurrent request B.",
                clock,
                "Asia/Karachi",
            ),
        )

    first, second = asyncio.run(run())
    assert first["ticket_id"] == second["ticket_id"] == 1005
    assert sorted([first["is_new"], second["is_new"]]) == [False, True]
    assert repository.count_rows() == {
        "customers": 8,
        "outages": 2,
        "tickets": 5,
        "ticket_events": 7,
        "credits": 0,
    }
    events = [event for event in repository.event_rows() if event.ticket_id == 1005]
    assert len(events) == 1


def test_step5_injection_string_login_finds_nothing_and_tables_remain(repository):
    from fastapi.testclient import TestClient
    from langgraph.checkpoint.memory import InMemorySaver

    from sukoon.api import create_app
    from sukoon.auth import UNKNOWN_PHONE_MESSAGE

    model = FakeChatModel(script=[])
    app = create_app(
        repository=repository,
        model=model,
        checkpointer=InMemorySaver(),
    )
    injection = "x'; drop table tickets; --"
    assert repository.find_customer_by_phone(injection) is None
    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={"phone": injection})
        assert response.status_code == 401
        assert response.json() == {"detail": UNKNOWN_PHONE_MESSAGE}
        assert "sukoon_session" not in response.cookies
    assert len(model.calls) == 0
    assert repository.count_rows() == {
        "customers": 8,
        "outages": 2,
        "tickets": 4,
        "ticket_events": 6,
        "credits": 0,
    }
