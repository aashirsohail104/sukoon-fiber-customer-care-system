"""Human-in-the-loop bill-credit approval tests."""

from __future__ import annotations

from langchain_core.messages import HumanMessage
from langgraph.types import Command

from sukoon.demo import TerminalConversation, extract_pending_approvals
from sukoon.fakes import FakeChatModel, ai_tool_call
from sukoon.models import DeskContext
from sukoon.tools import build_tools

SERVER_APPROVER = "Ops Lead Zara"


def test_credit_pauses_before_any_row_and_approve_records_server_approver(
    make_graph, repository, clock
):
    final_reply = (
        "Credit of PKR 1,000 has been recorded on ticket #1003. "
        "Approved by Ops Lead Zara."
    )
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 1000}),
            final_reply,
        ]
    )
    graph = make_graph(model, approver_name=SERVER_APPROVER)
    config = {"configurable": {"thread_id": "web:7:credit-approve"}}
    context = DeskContext(customer_id=7, channel="web")

    paused = graph.invoke(
        {
            "messages": [
                HumanMessage(
                    content="Please issue a credit of PKR 1000 on ticket 1003."
                )
            ]
        },
        config=config,
        context=context,
    )

    assert "__interrupt__" in paused
    assert repository.credit_rows() == []
    pending = extract_pending_approvals(paused)
    assert len(pending) == 1
    assert pending[0].tool_name == "issue_credit"
    assert pending[0].args == {"ticket_id": 1003, "amount": 1000}
    assert "approved_by" not in pending[0].args
    assert "customer_id" not in pending[0].args

    issue_tool = {tool.name: tool for tool in build_tools(repository, SERVER_APPROVER, clock=clock)}[
        "issue_credit"
    ]
    assert set(issue_tool.tool_call_schema.model_fields) == {"ticket_id", "amount"}
    assert "customer_id" not in issue_tool.tool_call_schema.model_fields
    assert "approved_by" not in issue_tool.tool_call_schema.model_fields

    resumed = graph.invoke(
        Command(resume={"decisions": [{"type": "approve"}]}),
        config=config,
        context=context,
    )

    rows = repository.credit_rows()
    assert len(rows) == 1
    row = rows[0]
    assert row["amount"] == 1000
    assert row["ticket_id"] == 1003
    assert row["customer_id"] == 7
    assert row["approved_by"] == SERVER_APPROVER
    assert resumed["messages"][-1].content == final_reply
    assert len(model.calls) == 3


def test_credit_reject_500_records_no_row_and_asks_further_review(
    make_graph, repository
):
    final_reply = (
        "That credit request needs further review by our staff. No credit was issued."
    )
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 500}),
            final_reply,
        ]
    )
    graph = make_graph(model, approver_name=SERVER_APPROVER)
    conversation = TerminalConversation(
        graph, repository, approver_name=SERVER_APPROVER
    )
    customer = conversation.login("0300-0000107")
    assert customer is not None and customer.id == 7

    seen = []

    def reject(pending):
        seen.append(pending)
        return False

    reply = conversation.ask(
        "Please issue a credit of PKR 500 on ticket 1003.", reject
    )

    assert len(seen) == 1
    assert seen[0][0].tool_name == "issue_credit"
    assert seen[0][0].args == {"ticket_id": 1003, "amount": 500}
    assert reply == final_reply
    assert "further review" in reply.lower()
    assert repository.credit_rows() == []
    assert len(model.calls) == 3


def test_credit_approve_above_monthly_fee_records_no_row_and_no_success_claim(
    make_graph, repository
):
    final_reply = (
        "That amount exceeds the monthly fee cap, so the credit could not be approved "
        "and the request needs further review."
    )
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 5501}),
            final_reply,
        ]
    )
    graph = make_graph(model, approver_name=SERVER_APPROVER)
    conversation = TerminalConversation(
        graph, repository, approver_name=SERVER_APPROVER
    )
    assert conversation.login("0300-0000107") is not None

    reply = conversation.ask(
        "Please issue a credit of PKR 5501 on ticket 1003.",
        lambda pending: True,
    )

    assert reply == final_reply
    assert repository.credit_rows() == []
    lowered = reply.lower()
    assert "recorded" not in lowered
    assert "has been issued" not in lowered
    assert "success" not in lowered
    last_model_input = "\n".join(str(message.content) for message in model.calls[-1])
    assert "exceeds the monthly fee cap" in last_model_input
    assert len(model.calls) == 3


def test_credit_approve_on_non_owned_ticket_records_no_row(
    make_graph, repository
):
    final_reply = (
        "That ticket could not be found on your account, so no credit was issued."
    )
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1001, "amount": 500}),
            final_reply,
        ]
    )
    graph = make_graph(model, approver_name=SERVER_APPROVER)
    conversation = TerminalConversation(
        graph, repository, approver_name=SERVER_APPROVER
    )
    assert conversation.login("0300-0000107") is not None

    seen = []

    def approve(pending):
        seen.append(pending)
        return True

    reply = conversation.ask(
        "Please issue a credit of PKR 500 on ticket 1001.", approve
    )

    assert len(seen) == 1
    assert seen[0][0].tool_name == "issue_credit"
    assert seen[0][0].args == {"ticket_id": 1001, "amount": 500}
    assert reply == final_reply
    assert repository.credit_rows() == []
    assert len(model.calls) == 3
