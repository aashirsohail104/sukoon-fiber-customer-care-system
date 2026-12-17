"""Regression tests for demo account identities and customer-visible credit decisions."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from sukoon.api import create_app
from sukoon.chat import PENDING_APPROVAL_MESSAGE
from sukoon.fakes import FakeChatModel, ai_tool_call
from sukoon.guardrails import SAFE_BUSY

STAFF_CODE = "staff-code-for-tests"
STAFF_NAME = "Ops Lead Zara"
CUSTOMER_COOKIE = "sukoon_session"


def _parse_sse(body: str) -> list[dict]:
    events: list[dict] = []
    for line in body.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: ") :]))
    return events


def _app_for(repository, model):
    return create_app(
        repository=repository,
        model=model,
        checkpointer=InMemorySaver(),
        approver_name="Fallback Demo Approver",
        staff_access_code=STAFF_CODE,
        staff_approver_name=STAFF_NAME,
    )


def _login_customer(client, phone: str) -> tuple[str, dict]:
    # Clear only the browser cookie so another test customer's server session
    # stays alive, matching separate browsers.
    client.cookies.delete(CUSTOMER_COOKIE)
    response = client.post("/api/auth/login", json={"phone": phone})
    assert response.status_code == 200
    token = response.cookies.get(CUSTOMER_COOKIE)
    assert token
    return token, response.json()


def _act_as_customer(client, token: str | None) -> None:
    client.cookies.delete(CUSTOMER_COOKIE)
    if token:
        client.cookies.set(CUSTOMER_COOKIE, token)


def _login_staff(client) -> None:
    response = client.post("/api/staff/login", json={"access_code": STAFF_CODE})
    assert response.status_code == 200


def test_demo_accounts_endpoint_matches_canonical_login_identities(repository):
    app = _app_for(repository, FakeChatModel(script=[]))
    with TestClient(app) as client:
        first = client.get("/api/demo/accounts")
        assert first.status_code == 200
        accounts = first.json()["accounts"]
        assert [(item["phone"], item["name"]) for item in accounts] == [
            ("0300-0000101", "Ahmed Raza"),
            ("0300-0000102", "Ayesha Siddiqui"),
            ("0300-0000107", "Hamza Qureshi"),
        ]
        assert all(item["note"] for item in accounts)

        # Each demo card opens the matching real account and keeps its role/data.
        expected_identity = {
            "0300-0000101": (1, "Ahmed Raza", "Fiber 20 Mbps", "Gulshan-e-Iqbal"),
            "0300-0000102": (2, "Ayesha Siddiqui", "Fiber 50 Mbps", "Gulshan-e-Iqbal"),
            "0300-0000107": (7, "Hamza Qureshi", "Fiber 50 Mbps", "G-11"),
        }
        for item in accounts:
            _token, body = _login_customer(client, item["phone"])
            customer = body["customer"]
            assert customer["id"] == expected_identity[item["phone"]][0]
            assert customer["name"] == item["name"] == expected_identity[item["phone"]][1]
            assert customer["plan"] == expected_identity[item["phone"]][2]
            assert customer["area"] == expected_identity[item["phone"]][3]

        # A browser refresh re-fetches the same authoritative names.
        second = client.get("/api/demo/accounts")
        assert second.status_code == 200
        assert second.json()["accounts"] == accounts


def test_demo_accounts_lookup_failure_returns_safe_busy(repository):
    repository.fail_on.add("find_customer_by_phone")
    app = _app_for(repository, FakeChatModel(script=[]))
    with TestClient(app) as client:
        response = client.get("/api/demo/accounts")
    assert response.status_code == 503
    assert response.json() == {"detail": SAFE_BUSY}


def test_rejection_visible_only_to_owner_and_persists_across_refresh_and_login(repository):
    other_ticket = repository.open_or_reuse_ticket(
        2, "billing", "Charged twice this month."
    )
    other_ticket_id = other_ticket.ticket_id
    hamza_reply = (
        "That credit request needs further review by our staff. No credit was issued."
    )
    ayesha_reply = (
        f"Credit of PKR 1,500 has been issued on ticket #{other_ticket_id} and recorded. "
        f"Approved by {STAFF_NAME}."
    )
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 2000}),
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": other_ticket_id, "amount": 1500}),
            hamza_reply,
            ayesha_reply,
        ]
    )
    app = _app_for(repository, model)
    with TestClient(app) as client:
        # Customer-facing request history requires a customer session.
        _act_as_customer(client, None)
        assert client.get("/api/chat/requests").status_code == 401

        hamza_token, _ = _login_customer(client, "0300-0000107")
        hamza_chat = client.post(
            "/api/chat", json={"message": "Please credit PKR 2000 on ticket 1003."}
        )
        assert hamza_chat.status_code == 200
        hamza_events = _parse_sse(hamza_chat.text)
        assert {
            "type": "pending_approval",
            "message": PENDING_APPROVAL_MESSAGE,
        } in hamza_events
        assert hamza_events[-1]["pending_approval"] is True

        ayesha_token, ayesha_login = _login_customer(client, "0300-0000102")
        assert ayesha_login["customer"]["name"] == "Ayesha Siddiqui"
        ayesha_chat = client.post(
            "/api/chat",
            json={"message": f"Please credit PKR 1500 on ticket {other_ticket_id}."},
        )
        assert ayesha_chat.status_code == 200
        assert _parse_sse(ayesha_chat.text)[-1]["pending_approval"] is True

        # Each customer sees only their own pending request.
        _act_as_customer(client, hamza_token)
        hamza_requests = client.get("/api/chat/requests").json()["requests"]
        assert len(hamza_requests) == 1
        hamza_request = hamza_requests[0]
        assert hamza_request["status"] == "pending"
        assert hamza_request["ticket_id"] == 1003
        assert hamza_request["amount"] == 2000
        assert hamza_request["in_current_session"] is True

        _act_as_customer(client, ayesha_token)
        ayesha_requests = client.get("/api/chat/requests").json()["requests"]
        assert len(ayesha_requests) == 1
        ayesha_request = ayesha_requests[0]
        assert ayesha_request["status"] == "pending"
        assert ayesha_request["ticket_id"] == other_ticket_id
        assert ayesha_request["amount"] == 1500
        assert ayesha_request["in_current_session"] is True
        assert ayesha_request["id"] != hamza_request["id"]

        # A staff cookie alone cannot read customer request history.
        _login_staff(client)
        _act_as_customer(client, None)
        assert client.get("/api/chat/requests").status_code == 401
        pending = client.get("/api/staff/approvals").json()["pending"]
        assert {item["id"] for item in pending} == {
            hamza_request["id"],
            ayesha_request["id"],
        }

        # Zara rejects Hamza's request only.
        rejected = client.post(
            f"/api/staff/approvals/{hamza_request['id']}/decision",
            json={"decision": "reject"},
        )
        assert rejected.status_code == 200
        rejected_body = rejected.json()
        assert rejected_body["status"] == "rejected"
        assert rejected_body["decided_by"] == STAFF_NAME
        assert rejected_body["result_message"] == hamza_reply

        # Hamza's account now shows the rejection and its reason.
        _act_as_customer(client, hamza_token)
        hamza_after = client.get("/api/chat/requests").json()["requests"]
        assert len(hamza_after) == 1
        assert hamza_after[0]["id"] == hamza_request["id"]
        assert hamza_after[0]["status"] == "rejected"
        assert hamza_after[0]["decided_by"] == STAFF_NAME
        assert hamza_after[0]["decided_at"]
        assert hamza_after[0]["result_message"] == hamza_reply
        assert hamza_after[0]["in_current_session"] is True

        # Ayesha still sees only her own pending request; no cross-customer leak.
        _act_as_customer(client, ayesha_token)
        ayesha_after = client.get("/api/chat/requests").json()["requests"]
        assert len(ayesha_after) == 1
        assert ayesha_after[0]["id"] == ayesha_request["id"]
        assert ayesha_after[0]["status"] == "pending"
        assert all(item["id"] != hamza_request["id"] for item in ayesha_after)

        # The staff dashboard still shows the rejected request and pending count.
        staff_after = client.get("/api/staff/approvals").json()
        assert [item["id"] for item in staff_after["pending"]] == [ayesha_request["id"]]
        assert staff_after["recent"][0]["id"] == hamza_request["id"]
        assert staff_after["recent"][0]["status"] == "rejected"
        assert staff_after["recent"][0]["decided_by"] == STAFF_NAME
        assert repository.credit_rows() == []

        # Logout invalidates the old session; a fresh login still shows the
        # persisted rejection (as history rather than an active session item).
        _act_as_customer(client, hamza_token)
        assert client.post("/api/auth/logout").status_code == 200
        _act_as_customer(client, hamza_token)
        assert client.get("/api/chat/requests").status_code == 401
        _act_as_customer(client, None)
        new_hamza_token, _ = _login_customer(client, "0300-0000107")
        assert new_hamza_token != hamza_token
        hamza_relogin = client.get("/api/chat/requests").json()["requests"]
        assert len(hamza_relogin) == 1
        assert hamza_relogin[0]["id"] == hamza_request["id"]
        assert hamza_relogin[0]["status"] == "rejected"
        assert hamza_relogin[0]["result_message"] == hamza_reply
        assert hamza_relogin[0]["in_current_session"] is False

        # Existing approval behavior still works and stays scoped to Ayesha.
        approved = client.post(
            f"/api/staff/approvals/{ayesha_request['id']}/decision",
            json={"decision": "approve"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"
        assert approved.json()["result_message"] == ayesha_reply

        _act_as_customer(client, ayesha_token)
        ayesha_final = client.get("/api/chat/requests").json()["requests"]
        assert len(ayesha_final) == 1
        assert ayesha_final[0]["id"] == ayesha_request["id"]
        assert ayesha_final[0]["status"] == "approved"
        assert ayesha_final[0]["result_message"] == ayesha_reply

        _act_as_customer(client, new_hamza_token)
        hamza_final = client.get("/api/chat/requests").json()["requests"]
        assert [item["id"] for item in hamza_final] == [hamza_request["id"]]
        assert hamza_final[0]["status"] == "rejected"

        rows = repository.credit_rows()
        assert len(rows) == 1
        assert rows[0]["ticket_id"] == other_ticket_id
        assert rows[0]["customer_id"] == 2
        assert rows[0]["amount"] == 1500
        assert rows[0]["approved_by"] == STAFF_NAME
