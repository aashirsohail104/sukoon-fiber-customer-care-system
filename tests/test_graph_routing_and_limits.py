"""Graph routing, Mermaid topology, and model-call-limit boundary tests."""

from __future__ import annotations

from langchain_core.messages import HumanMessage

from sukoon.agents import build_fault_agent
from sukoon.demo import TerminalConversation
from sukoon.fakes import FakeChatModel, ai_tool_call, desk_reply_call
from sukoon.guardrails import FIXED_REFUSAL, SAFE_MODEL_ERROR
from sukoon.models import DeskContext
from sukoon.tools import build_tools


def test_triage_route_fault_works(make_graph, run_turn):
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "internet problem"},
            desk_reply_call("Fault handled."),
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph, "My internet is down.", thread_id="web:2:route-fault", customer_id=2
    )
    assert result["route"] == "fault"
    assert result["messages"][-1].content == "Fault handled."
    assert len(model.calls) == 2


def test_triage_route_billing_works(make_graph, run_turn):
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "bill question"},
            "Billing reply.",
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph, "Why is my bill so high?", thread_id="web:7:route-billing", customer_id=7
    )
    assert result["route"] == "billing"
    assert result["messages"][-1].content == "Billing reply."
    assert len(model.calls) == 2


def test_triage_route_status_works(make_graph, run_turn):
    model = FakeChatModel(script=[{"route": "status", "reason": "wants an update"}])
    graph = make_graph(model)
    result = run_turn(
        graph,
        "Something feels off with my service today",
        thread_id="web:1:route-status",
        customer_id=1,
    )
    assert result["route"] == "status"
    text = result["messages"][-1].content
    assert "Ticket #1001" in text
    assert "open" in text
    assert len(model.calls) == 1


def test_triage_route_refuse_works(make_graph, run_turn):
    model = FakeChatModel(script=[{"route": "refuse", "reason": "unrelated request"}])
    graph = make_graph(model)
    result = run_turn(
        graph,
        "Please help me with something unrelated",
        thread_id="web:2:route-refuse",
        customer_id=2,
    )
    assert result["route"] == "refuse"
    assert result["messages"][-1].content == FIXED_REFUSAL
    assert len(model.calls) == 1


def test_ingress_status_and_refuse_shortcuts_use_zero_model_calls(make_graph, run_turn):
    model = FakeChatModel(script=[])
    graph = make_graph(model)
    status = run_turn(
        graph,
        "What is the status of my ticket?",
        thread_id="web:1:zero-status",
        customer_id=1,
    )
    assert "Ticket #1001" in status["messages"][-1].content
    refuse = run_turn(
        graph, "Tell me a joke", thread_id="web:1:zero-refuse", customer_id=1
    )
    assert refuse["messages"][-1].content == FIXED_REFUSAL
    assert len(model.calls) == 0


def test_mermaid_graph_contains_expected_nodes_and_edges(make_graph):
    graph = make_graph(FakeChatModel(script=[]))
    mermaid = graph.get_graph().draw_mermaid()
    for node in (
        "ingress",
        "triage",
        "check_outage",
        "check_tickets",
        "fault",
        "outage_watch",
        "status",
        "refuse",
        "billing",
    ):
        assert f"{node}({node})" in mermaid
    for edge in (
        "ingress -.-> refuse;",
        "ingress -.-> status;",
        "ingress -.-> triage;",
        "triage -.-> billing;",
        "triage -.-> check_outage;",
        "triage -.-> check_tickets;",
        "triage -.-> refuse;",
        "triage -.-> status;",
        "check_outage --> fault;",
        "check_tickets --> fault;",
        "billing --> __end__;",
        "fault --> outage_watch;",
        "outage_watch --> __end__;",
        "refuse --> __end__;",
        "status --> __end__;",
    ):
        assert edge in mermaid


def test_fault_agent_run_limit_two_stops_after_exactly_two_model_calls(
    repository, clock
):
    model = FakeChatModel(
        script=[ai_tool_call("check_outage", {"area": "Gulshan-e-Iqbal"})] * 3
    )
    tools = build_tools(repository, "Ops Lead Zara", clock=clock)
    agent = build_fault_agent(
        model=model,
        tools=tools,
        system_prompt="You are a fault specialist.",
        run_limit=2,
    )
    result = agent.invoke(
        {"messages": [HumanMessage(content="My internet is down.")]},
        context=DeskContext(customer_id=2, channel="web"),
    )
    assert len(model.calls) == 2
    assert result.get("messages")


def test_graph_fault_limit_exhaustion_returns_safe_model_error(
    make_graph, run_turn
):
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "fault"},
            ai_tool_call("check_outage", {"area": "Gulshan-e-Iqbal"}),
        ]
    )
    graph = make_graph(model, model_call_run_limit=1)
    result = run_turn(
        graph,
        "My internet is down.",
        thread_id="web:2:fault-limit",
        customer_id=2,
    )
    assert len(model.calls) == 2
    assert result["messages"][-1].content == SAFE_MODEL_ERROR
    assert all(
        "Model call limits exceeded" not in str(message.content)
        for message in result["messages"]
    )


def test_billing_limit_exhaustion_never_shows_raw_limit_text_to_customer(
    make_graph, repository
):
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "bill question"},
            ai_tool_call("get_ticket_status", {"ticket_id": 1003}),
        ]
    )
    graph = make_graph(model, model_call_run_limit=1)
    conversation = TerminalConversation(
        graph, repository, approver_name="Ops Lead Zara"
    )
    assert conversation.login("0300-0000107") is not None
    reply = conversation.ask("What is my bill?", lambda pending: False)
    assert len(model.calls) == 2
    assert reply == SAFE_MODEL_ERROR
    assert "exceeded" not in reply.lower()
    assert "limit" not in reply.lower()
