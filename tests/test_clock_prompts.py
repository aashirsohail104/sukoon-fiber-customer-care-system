"""Clock/visit-window, snapshot, prompt, and dynamic-prompt tests."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from langchain_core.messages import HumanMessage

from sukoon.agents import build_billing_agent
from sukoon.clock import visit_availability
from sukoon.fakes import FakeChatModel
from sukoon.models import DeskContext
from sukoon.prompts import (
    build_billing_prompt,
    build_customer_snapshot,
    build_fault_prompt,
    build_triage_prompt,
    current_turn_facts,
)
from sukoon.tools import build_tools

KARACHI = ZoneInfo("Asia/Karachi")


def _karachi_as_utc(hour: int, minute: int) -> datetime:
    return datetime(2026, 12, 15, hour, minute, tzinfo=KARACHI).astimezone(timezone.utc)


def test_visit_availability_available_at_0900_and_2059_karachi():
    for hour, minute in [(9, 0), (20, 59)]:
        result = visit_availability(_karachi_as_utc(hour, minute), "Asia/Karachi")
        assert result.available_today is True
        assert "available today until 9:00 PM" in result.text
        assert "Never promise a visit today" not in result.text


def test_visit_availability_unavailable_at_0859_and_2100_karachi():
    for hour, minute in [(8, 59), (21, 0)]:
        result = visit_availability(_karachi_as_utc(hour, minute), "Asia/Karachi")
        assert result.available_today is False
        assert "Never promise a visit today" in result.text
        assert "next morning from 9:00 AM" in result.text


def test_snapshot_has_account_and_visit_context_without_pii(repository, clock):
    snapshot = build_customer_snapshot(repository, 1, clock, "Asia/Karachi")
    assert snapshot.context_available is True
    assert snapshot.name == "Ayesha Khan"
    assert snapshot.plan == "Sukoon Home 25"
    assert snapshot.area == "Gulshan-e-Iqbal"
    assert "Active outage in Gulshan-e-Iqbal" in snapshot.active_outage_text
    assert snapshot.visit_available_today is True
    assert "available today until 9:00 PM" in snapshot.visit_text

    rendered = snapshot.render_lines()
    assert "CURRENT CUSTOMER CONTEXT" in rendered
    assert "Ayesha Khan" in rendered
    assert "Sukoon Home 25" in rendered
    assert "Gulshan-e-Iqbal" in rendered
    assert "Active outage" in rendered
    assert "Technician visit availability" in rendered
    # Never expose PII from the customer record.
    for private_value in ("42101-0000001-1", "ayesha.khan@example.com", "0300-0000101"):
        assert private_value not in rendered
    for label in ("CNIC", "Email", "Phone"):
        # The only allowed mention is the explicit "never ask for or reveal CNIC, email, or phone" rule.
        assert f"- {label}:" not in rendered


def test_current_turn_facts_filters_stale_and_empty_entries():
    facts = [
        {"turn": 1, "kind": "outage", "text": "stale outage fact"},
        {"turn": 2, "kind": "outage", "text": "fresh outage fact"},
        {"turn": 2, "kind": "tickets", "text": ""},
        {"turn": 2, "kind": "tickets"},
        {"turn": 3, "kind": "tickets", "text": "future fact"},
        "not-a-dict",
    ]
    result = current_turn_facts(facts, 2)
    assert result == [{"turn": 2, "kind": "outage", "text": "fresh outage fact"}]
    assert current_turn_facts(None, 2) == []
    assert current_turn_facts(facts, 99) == []


def test_fault_prompt_renders_snapshot_and_current_facts(repository, clock):
    snapshot = build_customer_snapshot(repository, 1, clock, "Asia/Karachi")
    facts = [
        {"turn": 1, "kind": "outage", "text": "Outage marker AAA-111."},
        {"turn": 1, "kind": "tickets", "text": "Ticket marker BBB-222."},
    ]
    prompt = build_fault_prompt(snapshot, facts, "Asia/Karachi")
    assert "CURRENT CUSTOMER CONTEXT" in prompt
    assert "Ayesha Khan" in prompt
    assert "Sukoon Home 25" in prompt
    assert "Gulshan-e-Iqbal" in prompt
    assert "Outage marker AAA-111." in prompt
    assert "Ticket marker BBB-222." in prompt
    assert snapshot.visit_text in prompt
    assert "42101-0000001-1" not in prompt
    assert "ayesha.khan@example.com" not in prompt
    assert "0300-0000101" not in prompt


def test_billing_prompt_renders_snapshot_and_current_facts(repository, clock):
    snapshot = build_customer_snapshot(repository, 7, clock, "Asia/Karachi")
    facts = [
        {"turn": 4, "kind": "tickets", "text": "Billing ticket marker CCC-333."},
    ]
    prompt = build_billing_prompt(snapshot, facts, "Asia/Karachi")
    assert "CURRENT CUSTOMER CONTEXT" in prompt
    assert "Maryam Siddiqui" in prompt
    assert "Sukoon Home 30" in prompt
    assert "Clifton" in prompt
    assert "Billing ticket marker CCC-333." in prompt
    assert "42101-0000007-7" not in prompt
    assert "maryam.siddiqui@example.com" not in prompt
    assert "0300-0000107" not in prompt


def test_triage_prompt_uses_snapshot_without_pii(repository, clock):
    snapshot = build_customer_snapshot(repository, 2, clock, "Asia/Karachi")
    prompt = build_triage_prompt(snapshot)
    assert "Triage" in prompt or "triage" in prompt
    assert "Bilal Ahmed" in prompt
    assert "Sukoon Home 50" in prompt
    assert "Gulshan-e-Iqbal" in prompt
    assert "42101-0000002-2" not in prompt
    assert "bilal.ahmed@example.com" not in prompt
    assert "0300-0000102" not in prompt


def test_dynamic_billing_prompt_injects_fresh_snapshot_before_every_model_call(
    repository, clock
):
    model = FakeChatModel(script=["First billing reply.", "Second billing reply."])
    tools = build_tools(repository, approver_name="Ops Lead Zara", clock=clock)
    agent = build_billing_agent(
        repository=repository,
        model=model,
        tools=tools,
        clock=clock,
        timezone_name="Asia/Karachi",
    )
    context = DeskContext(customer_id=7, channel="web")

    first = agent.invoke(
        {"messages": [HumanMessage(content="What is my bill this month?")]},
        context=context,
    )
    assert first["messages"][-1].content == "First billing reply."
    first_system = model.calls[0][0].content
    assert "CURRENT CUSTOMER CONTEXT" in first_system
    assert "Maryam Siddiqui" in first_system
    assert "Sukoon Home 30" in first_system
    assert "Clifton" in first_system

    # Synthetic DB change in the in-memory repository between model calls.
    repository._customers[7] = repository._customers[7].model_copy(
        update={"name": "Maryam Siddiqui Updated", "plan": "Sukoon Ultra 100", "area": "DHA Phase 8"}
    )

    second = agent.invoke(
        {"messages": [HumanMessage(content="What is my plan and area?")]},
        context=context,
    )
    assert second["messages"][-1].content == "Second billing reply."
    assert len(model.calls) == 2
    second_system = model.calls[1][0].content
    assert "CURRENT CUSTOMER CONTEXT" in second_system
    assert "Maryam Siddiqui Updated" in second_system
    assert "Sukoon Ultra 100" in second_system
    assert "DHA Phase 8" in second_system
    assert "Sukoon Home 30" not in second_system
    assert "Clifton" not in second_system
