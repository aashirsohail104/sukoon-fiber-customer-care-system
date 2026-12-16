"""Separate staff authentication and resumable credit-approval API tests (Stretch A)."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from sukoon.api import create_app
from sukoon.chat import PENDING_APPROVAL_MESSAGE
from sukoon.fakes import FakeChatModel, ai_tool_call
from sukoon.staff import (
    STAFF_ALREADY_DECIDED_MESSAGE,
    STAFF_AUTH_REQUIRED_MESSAGE,
    STAFF_INVALID_CODE_MESSAGE,
    STAFF_NOT_CONFIGURED_MESSAGE,
)

STAFF_CODE = "staff-code-for-tests"
STAFF_NAME = "Nadia Khan (Senior Billing Officer)"


def _parse_sse(body: str) -> list[dict]:
    events: list[dict] = []
    for line in body.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: ") :]))
    return events


def _app_for(repository, model, *, access_code=STAFF_CODE, staff_name=STAFF_NAME):
    return create_app(
        repository=repository,
        model=model,
        checkpointer=InMemorySaver(),
        approver_name="Fallback Demo Approver",
        staff_access_code=access_code,
        staff_approver_name=staff_name,
    )


def _login_customer(client, phone="0300-0000107"):
    response = client.post("/api/auth/login", json={"phone": phone})
    assert response.status_code == 200
    return response


def _login_staff(client):
    response = client.post("/api/staff/login", json={"access_code": STAFF_CODE})
    assert response.status_code == 200
    return response


def test_staff_endpoints_require_separate_staff_auth_and_constant_time_code(repository):
    model = FakeChatModel(script=[])
    app = _app_for(repository, model)
    with TestClient(app) as client:
        unauthenticated = client.get("/api/staff/approvals")
        assert unauthenticated.status_code == 401
        assert unauthenticated.json() == {"detail": STAFF_AUTH_REQUIRED_MESSAGE}

        # A customer session cookie must not grant staff access.
        _login_customer(client)
        assert client.get("/api/staff/session").status_code == 401

        wrong = client.post("/api/staff/login", json={"access_code": "wrong-code"})
        assert wrong.status_code == 401
        assert wrong.json() == {"detail": STAFF_INVALID_CODE_MESSAGE}

        login = _login_staff(client)
        assert login.json() == {"authenticated": True, "staff": {"name": STAFF_NAME}}
        set_cookie = login.headers.get("set-cookie", "")
        assert "sukoon_staff_session=" in set_cookie
        assert "httponly" in set_cookie.lower()

        session = client.get("/api/staff/session")
        assert session.status_code == 200
        assert session.json()["staff"]["name"] == STAFF_NAME

        # Customer session remains separate and staff logout does not log out customer.
        assert client.get("/api/auth/session").status_code == 200
        logout = client.post("/api/staff/logout")
        assert logout.status_code == 200
        assert client.get("/api/staff/session").status_code == 401

        assert len(model.calls) == 0


def test_staff_login_not_configured_returns_503(repository):
    app = _app_for(repository, FakeChatModel(script=[]), access_code=None)
    with TestClient(app) as client:
        response = client.post("/api/staff/login", json={"access_code": "anything"})
    assert response.status_code == 503
    assert response.json() == {"detail": STAFF_NOT_CONFIGURED_MESSAGE}


def test_web_credit_pause_then_staff_approve_resumes_exact_thread_with_staff_approver(
    repository,
):
    final_reply = (
        "Credit of PKR 5,500 has been issued on ticket #1003 and recorded. "
        f"Approved by {STAFF_NAME}."
    )
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 5500}),
            final_reply,
        ]
    )
    app = _app_for(repository, model)
    with TestClient(app) as client:
        _login_customer(client)
        chat = client.post(
            "/api/chat", json={"message": "I was charged twice. Please credit one month."}
        )
        assert chat.status_code == 200
        events = _parse_sse(chat.text)
        assert {"type": "pending_approval", "message": PENDING_APPROVAL_MESSAGE} in events
        assert events[-1]["pending_approval"] is True
        assert repository.credit_rows() == []

        session = next(iter(app.state.sessions._sessions.values()))
        assert session.pending_approval is True
        paused_thread = session.thread_id
        calls_before_decision = len(model.calls)
        assert calls_before_decision == 2

        _login_staff(client)
        pending = client.get("/api/staff/approvals").json()
        assert len(pending["pending"]) == 1
        assert pending["recent"] == []
        item = pending["pending"][0]
        assert item["tool_name"] == "issue_credit"
        assert item["ticket_id"] == 1003
        assert item["amount"] == 5500
        assert item["customer_name"] == "Hamza Qureshi"
        assert item["status"] == "pending"
        approval_id = item["id"]

        approved = client.post(
            f"/api/staff/approvals/{approval_id}/decision",
            json={"decision": "approve"},
        )
        assert approved.status_code == 200
        decision = approved.json()
        assert decision["status"] == "approved"
        assert decision["decided_by"] == STAFF_NAME
        assert decision["result_message"] == final_reply

        rows = repository.credit_rows()
        assert len(rows) == 1
        assert rows[0]["ticket_id"] == 1003
        assert rows[0]["customer_id"] == 7
        assert rows[0]["amount"] == 5500
        assert rows[0]["approved_by"] == STAFF_NAME
        assert "Fallback Demo Approver" not in rows[0]["approved_by"]

        # Resumed the exact interrupted thread, not a new one.
        assert len(app.state.sessions._sessions) == 1
        assert session.thread_id == paused_thread
        assert session.pending_approval is False
        assert len(model.calls) == calls_before_decision + 1

        after = client.get("/api/staff/approvals").json()
        assert after["pending"] == []
        assert len(after["recent"]) == 1
        assert after["recent"][0]["id"] == approval_id

        second = client.post(
            f"/api/staff/approvals/{approval_id}/decision",
            json={"decision": "approve"},
        )
        assert second.status_code == 409
        assert second.json() == {"detail": STAFF_ALREADY_DECIDED_MESSAGE}
        assert len(repository.credit_rows()) == 1

        # Staff/customer approvals are separate: staff cookie is still required.
        client.cookies.delete("sukoon_staff_session")
        assert client.get("/api/staff/approvals").status_code == 401
        assert len(repository.credit_rows()) == 1


def test_staff_reject_resumes_thread_and_records_no_credit(repository):
    final_reply = (
        "That credit request needs further review by our staff. No credit was issued."
    )
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 2000}),
            final_reply,
        ]
    )
    app = _app_for(repository, model)
    with TestClient(app) as client:
        _login_customer(client)
        chat = client.post(
            "/api/chat", json={"message": "Please credit PKR 2000 on ticket 1003."}
        )
        assert chat.status_code == 200
        session = next(iter(app.state.sessions._sessions.values()))
        assert session.pending_approval is True

        _login_staff(client)
        item = client.get("/api/staff/approvals").json()["pending"][0]
        rejected = client.post(
            f"/api/staff/approvals/{item['id']}/decision",
            json={"decision": "reject"},
        )
        assert rejected.status_code == 200
        body = rejected.json()
        assert body["status"] == "rejected"
        assert body["decided_by"] == STAFF_NAME
        assert body["result_message"] == final_reply
        assert repository.credit_rows() == []
        assert len(model.calls) == 3
        assert session.pending_approval is False


def test_staff_approval_still_enforces_monthly_fee_cap(repository):
    final_reply = (
        "That credit of PKR 6,000 exceeds the monthly fee cap, so it cannot be approved. "
        "No credit was issued."
    )
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "excessive credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 6000}),
            final_reply,
        ]
    )
    app = _app_for(repository, model)
    with TestClient(app) as client:
        _login_customer(client)
        chat = client.post(
            "/api/chat", json={"message": "Please credit PKR 6000 on ticket 1003."}
        )
        assert chat.status_code == 200
        _login_staff(client)
        item = client.get("/api/staff/approvals").json()["pending"][0]
        assert item["amount"] == 6000
        approved = client.post(
            f"/api/staff/approvals/{item['id']}/decision",
            json={"decision": "approve"},
        )
        assert approved.status_code == 200
        body = approved.json()
        assert body["status"] == "approved"
        assert body["result_message"] == final_reply
        assert repository.credit_rows() == []
        last_input = "\n".join(str(message.content) for message in model.calls[-1])
        assert "exceeds the monthly fee cap" in last_input
