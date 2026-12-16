"""Tool schema, ownership, validation, and safe tool-error boundary tests."""

from __future__ import annotations

import json
from types import SimpleNamespace

from langchain_core.messages import ToolMessage

from sukoon.fakes import FakeChatModel, ai_tool_call, desk_reply_call
from sukoon.guardrails import SAFE_BUSY
from sukoon.middleware import build_tool_error_middleware
from sukoon.tools import (
    TICKET_NOT_FOUND_MESSAGE,
    build_tools,
    check_outage_impl,
    get_ticket_status_impl,
    issue_credit_impl,
)


def test_tool_schemas_expose_only_business_arguments(repository, clock):
    tools = {tool.name: tool for tool in build_tools(repository, "Ops Lead Zara", clock=clock)}
    assert set(tools) == {
        "check_outage",
        "get_ticket_status",
        "open_ticket",
        "issue_credit",
        "explain_bill",
    }
    expected_fields = {
        "check_outage": {"area"},
        "get_ticket_status": {"ticket_id"},
        "open_ticket": {"category", "summary"},
        "issue_credit": {"ticket_id", "amount"},
        "explain_bill": set(),
    }
    for name, expected in expected_fields.items():
        tool = tools[name]
        schema = tool.tool_call_schema.model_json_schema()
        assert set(tool.tool_call_schema.model_fields) == expected
        assert set(schema["properties"]) == expected
        serialized = json.dumps(schema).lower()
        assert "customer_id" not in serialized
        assert "approved_by" not in serialized
        assert "approver" not in serialized


def test_get_ticket_status_impl_enforces_ticket_ownership(repository):
    assert get_ticket_status_impl(repository, 7, 1001) == TICKET_NOT_FOUND_MESSAGE

    owned = get_ticket_status_impl(repository, 1, 1001, "Asia/Karachi")
    assert "Ticket #1001" in owned
    assert "open" in owned
    assert "no_internet" in owned
    assert "No internet since this morning." in owned
    assert "linked_outage" in owned


def test_check_outage_impl_uses_registered_area_even_when_model_passes_other_area(
    repository, clock
):
    result = check_outage_impl(
        repository, 1, "G-11", clock=clock, timezone_name="Asia/Karachi"
    )
    assert result.startswith("I checked your registered area, Gulshan-e-Iqbal.")
    assert "There is an active outage in Gulshan-e-Iqbal." in result
    assert "Estimated restoration:" in result
    assert "There is no active outage" not in result
    assert "Active outage in G-11" not in result


def test_issue_credit_impl_rejects_non_owned_ticket(repository):
    result = issue_credit_impl(repository, 7, 1001, 1000, "Ops Lead Zara")
    assert result == "That ticket could not be found on your account, so no credit was issued."
    assert repository.credit_rows() == []


def test_issue_credit_impl_rejects_non_positive_amount(repository):
    for amount in (0, -250):
        result = issue_credit_impl(repository, 7, 1003, amount, "Ops Lead Zara")
        assert "positive whole number" in result
        assert "No credit was issued." in result
    assert repository.credit_rows() == []


def test_issue_credit_impl_rejects_amount_above_monthly_fee(repository):
    # Canonical seed: customer 7 (Hamza Qureshi, Fiber 50 Mbps) pays PKR 5,500.
    assert repository.get_customer(7).monthly_fee == 5500
    result = issue_credit_impl(repository, 7, 1003, 5501, "Ops Lead Zara")
    assert "exceeds the monthly fee cap" in result
    assert "No credit was issued." in result
    assert repository.credit_rows() == []


def test_issue_credit_impl_allows_exactly_one_month_fee(repository):
    result = issue_credit_impl(repository, 7, 1003, 5500, "Ops Lead Zara")
    assert "Credit of PKR 5,500 has been issued on ticket #1003" in result
    rows = repository.credit_rows()
    assert len(rows) == 1
    assert rows[0]["amount"] == 5500


def test_issue_credit_impl_rejects_missing_approver(repository):
    for approver in ("", "   ", None):
        result = issue_credit_impl(repository, 7, 1003, 500, approver)  # type: ignore[arg-type]
        assert "without a named staff approver" in result
        assert "No credit was issued." in result
    assert repository.credit_rows() == []


def test_open_ticket_repository_failure_returns_safe_busy_tool_message_no_new_ticket(
    make_graph, run_turn, repository
):
    repository.fail_on.add("open_or_reuse_ticket")
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": "internet down"},
            ai_tool_call(
                "open_ticket",
                {"category": "no_internet", "summary": "Internet is down."},
            ),
            desk_reply_call(
                "Our system is busy. Please try again in a minute.",
                ticket_id=None,
                is_new=False,
            ),
        ]
    )
    graph = make_graph(model)
    result = run_turn(
        graph, "My internet is down.", thread_id="web:2:toolfail", customer_id=2
    )

    assert result["messages"][-1].content == "Our system is busy. Please try again in a minute."
    tool_messages = [
        message
        for message in model.calls[-1]
        if isinstance(message, ToolMessage)
    ]
    assert any(message.content == SAFE_BUSY for message in tool_messages)
    assert repository.count_rows() == {
        "customers": 8,
        "outages": 2,
        "tickets": 4,
        "ticket_events": 6,
        "credits": 0,
    }
    assert all(row["id"] != 1005 for row in repository.ticket_rows())
    assert "injected failure" not in "\n".join(model.all_captured_strings())


def test_tool_error_middleware_hook_returns_safe_busy_without_exception_text():
    middleware = build_tool_error_middleware()
    request = SimpleNamespace(
        tool_call={"name": "open_ticket"},
        tool=SimpleNamespace(name="open_ticket"),
    )
    result = middleware.on_error(
        RuntimeError("database password=hunter2 exploded"), request
    )
    assert result == SAFE_BUSY
    assert "hunter2" not in result
    assert "exploded" not in result
    assert "RuntimeError" not in result
