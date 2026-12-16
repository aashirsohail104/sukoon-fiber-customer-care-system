"""FastAPI endpoint, session, SSE-stream, and web HITL boundary tests."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from sukoon.api import AUTH_REQUIRED_MESSAGE, create_app
from sukoon.auth import UNKNOWN_PHONE_MESSAGE
from sukoon.chat import PENDING_APPROVAL_MESSAGE
from sukoon.fakes import FakeChatModel, ai_tool_call, desk_reply_call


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
        approver_name="Ops Lead Zara",
    )


def test_health_endpoint(repository):
    model = FakeChatModel(script=[])
    app = _app_for(repository, model)
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "sukoon-fiber-customer-care-system"
    assert "version" in body
    assert len(model.calls) == 0


def test_login_unknown_phone_returns_401_fixed_text_zero_model_calls(repository):
    model = FakeChatModel(script=[])
    app = _app_for(repository, model)
    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={"phone": "0300-9999999"})
    assert response.status_code == 401
    assert response.json() == {"detail": UNKNOWN_PHONE_MESSAGE}
    assert len(model.calls) == 0


def test_login_valid_phone_returns_customer_and_httponly_cookie(repository):
    model = FakeChatModel(script=[])
    app = _app_for(repository, model)
    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={"phone": "0300-0000102"})
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is True
    assert body["customer"]["id"] == 2
    assert body["customer"]["name"] == "Ayesha Siddiqui"
    assert "Ayesha Siddiqui" in body["greeting"]
    set_cookie = response.headers.get("set-cookie", "")
    lowered = set_cookie.lower()
    assert "sukoon_session=" in set_cookie
    assert "httponly" in lowered
    assert "path=/" in lowered
    assert "samesite=lax" in lowered


def test_auth_session_requires_and_accepts_cookie(repository):
    model = FakeChatModel(script=[])
    app = _app_for(repository, model)
    with TestClient(app) as client:
        missing = client.get("/api/auth/session")
        assert missing.status_code == 401
        assert missing.json() == {"detail": AUTH_REQUIRED_MESSAGE}

        login = client.post("/api/auth/login", json={"phone": "0300-0000102"})
        assert login.status_code == 200

        present = client.get("/api/auth/session")
    assert present.status_code == 200
    body = present.json()
    assert body["authenticated"] is True
    assert body["customer"]["id"] == 2
    assert body["customer"]["name"] == "Ayesha Siddiqui"


def test_chat_without_cookie_returns_401(repository):
    model = FakeChatModel(script=[])
    app = _app_for(repository, model)
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"message": "My internet is down."})
    assert response.status_code == 401
    assert response.json() == {"detail": AUTH_REQUIRED_MESSAGE}
    assert len(model.calls) == 0
    assert repository.count_rows() == {
        "customers": 8,
        "outages": 2,
        "tickets": 4,
        "ticket_events": 6,
        "credits": 0,
    }


def test_chat_streams_sse_tokens_updates_repo_and_hides_tool_details(repository):
    reason = "classified internal reason 9393"
    tool_summary = "Secret tool summary 7373"
    final_message = "Your service issue is logged. Our team will follow up shortly."
    model = FakeChatModel(
        script=[
            {"route": "fault", "reason": reason},
            ai_tool_call(
                "open_ticket",
                {"category": "no_internet", "summary": tool_summary},
            ),
            desk_reply_call(final_message, ticket_id=1005, is_new=True),
        ]
    )
    app = _app_for(repository, model)
    with TestClient(app) as client:
        assert (
            client.post("/api/auth/login", json={"phone": "0300-0000102"}).status_code
            == 200
        )
        response = client.post("/api/chat", json={"message": "My internet is down."})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(response.text)
    assert events
    tokens = [event["text"] for event in events if event.get("type") == "token"]
    done_events = [event for event in events if event.get("type") == "done"]
    assert len(done_events) == 1
    done = done_events[0]
    assert "".join(tokens) == done["message"] == final_message
    assert done["pending_approval"] is False

    phases = [event["phase"] for event in events if event.get("type") == "phase"]
    assert "understanding" in phases
    assert "checking_service" in phases
    assert "writing_reply" in phases
    assert repository.count_rows()["tickets"] == 5

    combined = response.text + "\n" + "\n".join(
        value for event in events for value in event.values() if isinstance(value, str)
    )
    for forbidden in (
        reason,
        tool_summary,
        "open_ticket",
        "no_internet",
        "tool_calls",
        "ToolMessage",
        "facts",
        "route",
    ):
        assert forbidden not in combined


def test_chat_forged_extra_field_rejected_422_without_ticket_change(repository):
    model = FakeChatModel(script=[])
    app = _app_for(repository, model)
    with TestClient(app) as client:
        assert (
            client.post("/api/auth/login", json={"phone": "0300-0000102"}).status_code
            == 200
        )
        before = repository.count_rows()
        response = client.post(
            "/api/chat", json={"message": "hi", "customer_id": 1}
        )
    assert response.status_code == 422
    assert repository.count_rows() == before
    assert repository.count_rows()["tickets"] == 4
    assert len(model.calls) == 0


def test_two_logged_in_sessions_have_distinct_thread_ids(repository):
    model = FakeChatModel(script=[])
    app = _app_for(repository, model)
    with TestClient(app) as client:
        first = client.post("/api/auth/login", json={"phone": "0300-0000101"})
        assert first.status_code == 200
        client.cookies.clear()
        second = client.post("/api/auth/login", json={"phone": "0300-0000102"})
        assert second.status_code == 200

        sessions = list(app.state.sessions._sessions.values())
        assert len(sessions) == 2
        assert {session.customer_id for session in sessions} == {1, 2}
        thread_ids = {session.thread_id for session in sessions}
        assert len(thread_ids) == 2
        for session in sessions:
            assert session.thread_id.startswith(f"web:{session.customer_id}:")
            assert session.pending_approval is False


def test_web_credit_pending_blocks_followup_new_chat_resets_and_logout_401(
    repository,
):
    model = FakeChatModel(
        script=[
            {"route": "billing", "reason": "credit request"},
            ai_tool_call("issue_credit", {"ticket_id": 1003, "amount": 1000}),
        ]
    )
    app = _app_for(repository, model)
    with TestClient(app) as client:
        login = client.post("/api/auth/login", json={"phone": "0300-0000107"})
        assert login.status_code == 200
        assert login.json()["customer"]["id"] == 7

        sessions = list(app.state.sessions._sessions.values())
        assert len(sessions) == 1
        session = sessions[0]
        old_thread_id = session.thread_id

        first = client.post(
            "/api/chat",
            json={"message": "Please issue a credit of PKR 1000 on ticket 1003."},
        )
        assert first.status_code == 200
        events = _parse_sse(first.text)
        pending_events = [e for e in events if e["type"] == "pending_approval"]
        assert pending_events == [
            {"type": "pending_approval", "message": PENDING_APPROVAL_MESSAGE}
        ]
        assert not any(event["type"] == "token" for event in events)
        done = events[-1]
        assert done["type"] == "done"
        assert done["pending_approval"] is True
        assert repository.credit_rows() == []
        calls_after_first = len(model.calls)
        assert calls_after_first == 2
        assert session.pending_approval is True

        follow_up = client.post(
            "/api/chat", json={"message": "Please just approve it now."}
        )
        assert follow_up.status_code == 200
        follow_events = _parse_sse(follow_up.text)
        assert any(
            event["type"] == "pending_approval"
            and event["message"] == PENDING_APPROVAL_MESSAGE
            for event in follow_events
        )
        assert follow_events[-1]["type"] == "done"
        assert follow_events[-1]["pending_approval"] is True
        assert len(model.calls) == calls_after_first
        assert repository.credit_rows() == []

        new_chat = client.post("/api/chat/new")
        assert new_chat.status_code == 200
        assert new_chat.json() == {"ok": True}
        fresh_sessions = list(app.state.sessions._sessions.values())
        assert len(fresh_sessions) == 1
        fresh = fresh_sessions[0]
        assert fresh.customer_id == 7
        assert fresh.pending_approval is False
        assert fresh.thread_id != old_thread_id

        logout = client.post("/api/auth/logout")
        assert logout.status_code == 200
        assert logout.json() == {"ok": True}
        assert app.state.sessions._sessions == {}

        after_logout = client.post("/api/chat", json={"message": "Hello"})
        assert after_logout.status_code == 401
        assert after_logout.json() == {"detail": AUTH_REQUIRED_MESSAGE}
        assert repository.credit_rows() == []
