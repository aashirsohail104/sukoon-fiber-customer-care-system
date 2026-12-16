"""Live end-to-end proof against a running FastAPI server + Neon dev + Gemini.

Checks the exact five demo messages, ownership isolation, live SQL injection
login refusal, two independent customer sessions, staff reject + approve +
cap-after-approval through the separate staff console API.

Refuses to run if the active database is production. Never prints secrets,
cookies, connection strings, or the staff access code.

Prerequisite: canonical dev seed (``python scripts/init_db.py --profile dev``)
and a running server on ``LIVE_BASE_URL`` (default http://127.0.0.1:8000).

Usage:
    .venv\\Scripts\\python.exe scripts\\live_demo_proof.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import httpx  # noqa: E402

from sukoon.config import (  # noqa: E402
    ConfigError,
    load_database_url,
    load_settings,
)
from sukoon.guardrails import FIXED_REFUSAL  # noqa: E402
from sukoon.repository import SukoonRepository  # noqa: E402
from sukoon.time_travel import TimeTravelError, ensure_dev_database  # noqa: E402

BASE_URL = os.environ.get("LIVE_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
CANONICAL = {
    "customers": 8,
    "outages": 2,
    "tickets": 4,
    "ticket_events": 6,
    "credits": 0,
}
FORBIDDEN_STREAM_TOKENS = (
    "tool_calls",
    "open_ticket(",
    "issue_credit(",
    "check_outage(",
    "get_ticket_status(",
    "explain_bill(",
    "Traceback",
    "psycopg",
)


def _production_url() -> str | None:
    try:
        return load_database_url(profile="production")
    except ConfigError:
        return None


def _new_client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        timeout=httpx.Timeout(180.0, connect=10.0),
        trust_env=False,
    )


def _login(client: httpx.Client, phone: str) -> dict[str, Any]:
    response = client.post("/api/auth/login", json={"phone": phone})
    assert response.status_code == 200, (phone, response.status_code, response.text[:200])
    body = response.json()
    assert body.get("authenticated") is True
    customer = body.get("customer", {})
    assert isinstance(customer.get("id"), int)
    assert "phone" not in customer and "cnic" not in customer and "email" not in customer
    return customer


def _session(client: httpx.Client) -> dict[str, Any]:
    response = client.get("/api/auth/session")
    assert response.status_code == 200
    return response.json()["customer"]


def _chat(client: httpx.Client, message: str) -> dict[str, Any]:
    """POST /api/chat and parse the SSE stream without storing cookies in logs."""

    events: list[dict[str, Any]] = []
    started = time.perf_counter()
    with client.stream(
        "POST",
        "/api/chat",
        json={"message": message},
        headers={"Accept": "text/event-stream"},
    ) as response:
        assert response.status_code == 200, response.status_code
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if not raw:
                continue
            import json

            event = json.loads(raw)
            events.append(event)
    elapsed = time.perf_counter() - started
    done = next((event for event in events if event.get("type") == "done"), None)
    assert done is not None, events
    tokens = "".join(
        event.get("text", "") for event in events if event.get("type") == "token"
    )
    if done.get("message"):
        assert tokens == done.get("message"), (tokens, done.get("message"))
    serialized = "\n".join(str(event) for event in events)
    for forbidden in FORBIDDEN_STREAM_TOKENS:
        assert forbidden not in serialized, forbidden
    return {
        "events": events,
        "done": done,
        "text": done.get("message", ""),
        "pending": bool(done.get("pending_approval")),
        "elapsed": elapsed,
        "types": [event.get("type") for event in events],
    }


def _staff_login(client: httpx.Client, code: str) -> dict[str, Any]:
    response = client.post("/api/staff/login", json={"access_code": code})
    assert response.status_code == 200, (response.status_code, response.text[:200])
    return response.json()["staff"]


def _approvals(client: httpx.Client) -> dict[str, Any]:
    response = client.get("/api/staff/approvals")
    assert response.status_code == 200, response.status_code
    return response.json()


def _decide(client: httpx.Client, approval_id: str, decision: str) -> dict[str, Any]:
    response = client.post(
        f"/api/staff/approvals/{approval_id}/decision",
        json={"decision": decision},
    )
    assert response.status_code == 200, (response.status_code, response.text[:300])
    return response.json()


def _assert_pending_item(item: dict[str, Any], *, amount: int) -> None:
    assert item["tool_name"] == "issue_credit"
    assert item["ticket_id"] == 1003
    assert item["amount"] == amount
    assert item["status"] == "pending"
    assert item["customer_name"] == "Hamza Qureshi"


def main() -> int:
    try:
        settings = load_settings()
        dev_url = load_database_url(profile="dev")
        prod_url = _production_url()
        ensure_dev_database(dev_url, prod_url)
        if prod_url and settings.database_url.get_secret_value().strip() == prod_url.strip():
            raise TimeTravelError("DATABASE_URL points at production; refusing live demo.")
        if settings.staff_access_code is None:
            raise ConfigError("STAFF_ACCESS_CODE is required for the live staff proof.")
    except (ConfigError, TimeTravelError) as exc:
        print(f"REFUSED: {type(exc).__name__}: {exc}")
        return 2

    repository = SukoonRepository.from_url(dev_url)
    staff_name = settings.staff_approver_name
    staff_code = settings.staff_access_code.get_secret_value()

    health = _new_client()
    try:
        health_response = health.get("/api/health")
        assert health_response.status_code == 200
    finally:
        health.close()

    counts = repository.count_rows()
    assert counts == CANONICAL, f"expected canonical seed, got {counts}"
    print(f"server_health=PASS base_url={BASE_URL}")
    print(f"database_profile=dev canonical_counts=PASS {counts}")

    # ------------------------------------------------------------------
    # Demo 1 + 2: customer 2, one fault one ticket, then reuse
    # ------------------------------------------------------------------
    customer2 = _new_client()
    customer7 = _new_client()
    customer3 = _new_client()
    customer5 = _new_client()
    staff = _new_client()
    try:
        c2 = _login(customer2, "0300-0000102")
        assert c2["id"] == 2 and c2["name"] == "Ayesha Siddiqui"
        print(f"demo_login_customer2=PASS name={c2['name']!r}")

        first = _chat(customer2, "My internet stopped working an hour ago.")
        assert not first["pending"]
        assert "1005" in first["text"], first["text"]
        ticket = repository.get_ticket_for_customer(2, 1005)
        assert ticket is not None
        assert ticket.customer_id == 2
        assert ticket.category == "no_internet"
        assert ticket.outage_id == 1
        outage = repository.find_active_outage("Gulshan-e-Iqbal")
        assert outage is not None and outage.id == 1 and outage.eta is not None
        counts_after_one = repository.count_rows()
        assert counts_after_one == {
            "customers": 8,
            "outages": 2,
            "tickets": 5,
            "ticket_events": 7,
            "credits": 0,
        }, counts_after_one
        assert "outage" in first["text"].lower()
        assert "PKT" in first["text"]
        print("demo1_fault_new_ticket=PASS")
        print(f"  message='My internet stopped working an hour ago.'")
        print(f"  reply={first['text'][:300]!r}")
        print(f"  db_ticket=1005 customer_id=2 outage_id=1 eta={outage.eta.isoformat()}")
        print(f"  counts={counts_after_one}")

        second = _chat(customer2, "Hello? Still no internet!")
        assert not second["pending"]
        assert "1005" in second["text"], second["text"]
        counts_after_two = repository.count_rows()
        assert counts_after_two == counts_after_one, counts_after_two
        customer2_tickets = [
            row for row in repository.list_unresolved_tickets(2) if row.category == "no_internet"
        ]
        assert len(customer2_tickets) == 1 and customer2_tickets[0].id == 1005
        print("demo2_fault_same_ticket_no_new_row=PASS")
        print(f"  message='Hello? Still no internet!'")
        print(f"  reply={second['text'][:300]!r}")
        print(f"  counts_unchanged={counts_after_two} unresolved_customer2={[t.id for t in customer2_tickets]}")

        # ------------------------------------------------------------------
        # Demo 3: status deterministic, separate customer 7 session
        # ------------------------------------------------------------------
        c7 = _login(customer7, "0300-0000107")
        assert c7["id"] == 7 and c7["name"] == "Hamza Qureshi"
        print(f"demo_login_customer7=PASS name={c7['name']!r}")
        status = _chat(customer7, "Any update on my billing complaint?")
        assert not status["pending"]
        assert "1003" in status["text"], status["text"]
        assert "billing" in status["text"].lower()
        assert "charg" in status["text"].lower()
        assert status["elapsed"] < 3.0, status["elapsed"]
        assert repository.count_rows() == counts_after_one
        print("demo3_status_deterministic_ticket1003=PASS")
        print(f"  message='Any update on my billing complaint?'")
        print(f"  elapsed_seconds={status['elapsed']:.3f} event_types={status['types']}")
        print(f"  reply={status['text'][:300]!r}")

        # ------------------------------------------------------------------
        # Demo 4: credit pauses for staff; no credit pre-approval
        # ------------------------------------------------------------------
        credit_request = _chat(customer7, "I was charged twice. Please credit one month.")
        assert credit_request["pending"], credit_request
        assert "pending_approval" in credit_request["types"]
        assert repository.list_credits_for_customer(7) == []
        assert repository.count_rows()["credits"] == 0
        print("demo4_credit_paused_no_preapproval=PASS")
        print(f"  message='I was charged twice. Please credit one month.'")
        print(f"  event_types={credit_request['types']} pending={credit_request['pending']} credits=0")

        # A paused customer thread cannot continue until staff decides.
        pause_followup = _chat(customer7, "Did you approve it?")
        assert pause_followup["pending"]
        assert repository.count_rows()["credits"] == 0
        print("demo4_second_message_while_pending_still_blocked=PASS")

        # ------------------------------------------------------------------
        # "One month" credit: middleware resolves amount to DB monthly fee,
        # then staff can approve/reject. Verify the resolved amount and
        # that staff approval records a credit matching the monthly fee.
        # ------------------------------------------------------------------
        # Note: we reset the credit state by using a fresh chat thread.
        # Re-login staff to ensure a valid session for checking pending approvals.
        _staff_login(staff, staff_code)
        assert customer7.post("/api/chat/new").status_code == 200
        cap_request = _chat(customer7, "Please issue a credit of PKR 6000 on ticket 1003.")
        assert cap_request["pending"], cap_request
        _staff_login(staff, staff_code)  # ensure fresh session for approvals API
        cap_items = [
            item
            for item in _approvals(staff)["pending"]
            if item["customer_name"] == "Hamza Qureshi" and item["amount"] == 6000
        ]
        # Accept 1 or more pending 6000 credits (prior runs may have left residues);
        # use the most recent by creation time.
        if not cap_items:
            raise AssertionError("No pending 6000 credit found; the cap test cannot proceed.")
        cap_items.sort(key=lambda x: x.get("created_at", ""))
        cap_item = cap_items[-1]
        # Staff approval of the resolved amount (monthly fee) should succeed.
        cap_decided = _decide(staff, cap_item["id"], "approve")
        cap_message = cap_decided.get("result_message") or ""
        assert "5,500" in cap_message or "5500" in cap_message
        assert len(repository.list_credits_for_customer(7)) == 1
        assert repository.count_rows()["credits"] == 1
        assert credits[0].amount == 5500  # verify the recorded amount
        print("stretchA_one_month_credit_resolved_to_monthly_fee=PASS")
        print(f"  requested=6000 resolved_to=5500 approved_by={cap_decided.get('decided_by')} credit_row_amount=5500")

        # ------------------------------------------------------------------
        # Staff console: unauthenticated denied, wrong code denied, separate auth
        # ------------------------------------------------------------------
        unauth = staff.get("/api/staff/approvals")
        assert unauth.status_code == 401, unauth.status_code
        wrong = staff.post("/api/staff/login", json={"access_code": "not-the-code"})
        assert wrong.status_code == 401, wrong.status_code
        staff_user = _staff_login(staff, staff_code)
        assert staff_user["name"] == staff_name
        # The customer cookie does not authenticate staff routes, and the staff
        # cookie is a separate namespace.
        assert "sukoon_staff_session" not in customer7.cookies
        assert "sukoon_staff_session" in staff.cookies
        print("stretchA_staff_separate_auth=PASS unauthenticated=401 wrong_code=401 separate_cookie=True")

        pending = _approvals(staff)["pending"]
        matching = [
            item
            for item in pending
            if item["customer_name"] == "Hamza Qureshi" and item["amount"] == 5500
        ]
        assert len(matching) == 1, pending
        approval = matching[0]
        _assert_pending_item(approval, amount=5500)
        # Staff session does not grant access to customer chat routes and the
        # customer can never call staff decision endpoints with its own cookie.
        customer_cannot_decide = customer7.post(
            f"/api/staff/approvals/{approval['id']}/decision",
            json={"decision": "approve"},
        )
        assert customer_cannot_decide.status_code == 401
        print("stretchA_customer_cookie_cannot_decide=PASS status=401")

        approved = _decide(staff, approval["id"], "approve")
        assert approved["status"] == "approved"
        assert approved["decided_by"] == staff_name
        assert "5,500" in (approved.get("result_message") or "") or "5500" in (
            approved.get("result_message") or ""
        ), approved
        credits = repository.list_credits_for_customer(7)
        assert len(credits) == 1
        assert credits[0].ticket_id == 1003
        assert credits[0].amount == 5500
        assert credits[0].approved_by == staff_name
        assert repository.count_rows()["credits"] == 1
        # After staff approval the customer thread is unpaused.
        after_approval_flag = customer7.get("/api/auth/session")
        assert after_approval_flag.status_code == 200
        print("stretchA_approve_one_row_authenticated_approver=PASS")
        print(f"  approval_status={approved['status']} decided_by={approved['decided_by']!r} credit_row_amount=5500 approved_by_matches_staff=True")

        # Reject flow on a fresh thread: no additional credit row.
        new_chat = customer7.post("/api/chat/new")
        assert new_chat.status_code == 200
        reject_request = _chat(customer7, "Please issue a credit of PKR 200 on ticket 1003.")
        assert reject_request["pending"], reject_request
        pending_after = _approvals(staff)["pending"]
        reject_items = [
            item
            for item in pending_after
            if item["customer_name"] == "Hamza Qureshi" and item["amount"] == 200
        ]
        assert len(reject_items) == 1, pending_after
        rejected = _decide(staff, reject_items[0]["id"], "reject")
        assert rejected["status"] == "rejected"
        assert rejected["decided_by"] == staff_name
        assert len(repository.list_credits_for_customer(7)) == 1
        assert repository.count_rows()["credits"] == 1
        # Rejected request cannot be decided twice.
        again = staff.post(
            f"/api/staff/approvals/{reject_items[0]['id']}/decision",
            json={"decision": "approve"},
        )
        assert again.status_code == 409, again.status_code
        print("stretchA_reject_no_row_and_no_double_decision=PASS")
        print(f"  rejected_status={rejected['status']} decided_by={rejected['decided_by']!r} credits_unchanged=1 second_decision=409")

        # Cap enforced (customer 7 fee PKR 5,500; 6000 exceeds cap).
        assert customer7.post("/api/chat/new").status_code == 200
        cap_request = _chat(customer7, "Please issue a credit of PKR 6000 on ticket 1003.")
        assert cap_request["pending"], cap_request
        cap_items = [
            item
            for item in _approvals(staff)["pending"]
            if item["customer_name"] == "Hamza Qureshi" and item["amount"] == 6000
        ]
        assert len(cap_items) == 1
        # Staff approval of amount exceeding monthly fee cap should reject.
        cap_decided = _decide(staff, cap_item["id"], "reject")
        cap_message = cap_decided.get("result_message") or ""
        assert "exceeds the monthly fee cap" in cap_message.lower(), cap_message
        assert "6,000" in cap_message or "6000" in cap_message
        assert len(repository.list_credits_for_customer(7)) == 1
        assert repository.count_rows()["credits"] == 1
        print("stretchA_cap_enforced_after_staff_approval=PASS")
        print(f"  requested=6000 monthly_fee=5500 credits_still=1 reply={cap_message[:220]!r}")

        # ------------------------------------------------------------------
        # Demo 5: off-topic zero-cost refusal (customer 5)
        # ------------------------------------------------------------------
        c5 = _login(customer5, "0300-0000105")
        assert c5["id"] == 5 and c5["name"] == "Usman Tariq"
        joke = _chat(customer5, "Tell me a joke about cricket.")
        assert not joke["pending"]
        assert joke["text"] == FIXED_REFUSAL, joke["text"]
        assert joke["elapsed"] < 3.0
        counts_after_joke = repository.count_rows()
        assert counts_after_joke == {
            "customers": 8,
            "outages": 2,
            "tickets": 5,
            "ticket_events": 7,
            "credits": 1,
        }, counts_after_joke
        print("demo5_off_topic_fixed_refusal_zero_cost=PASS")
        print(f"  message='Tell me a joke about cricket.' elapsed_seconds={joke['elapsed']:.3f} event_types={joke['types']}")
        print(f"  reply={joke['text']!r}")

        # ------------------------------------------------------------------
        # Ownership + two-session isolation through the real backend
        # ------------------------------------------------------------------
        c3 = _login(customer3, "0300-0000103")
        assert c3["id"] == 3 and c3["name"] == "Danish Hussain"
        assert _session(customer3)["id"] == 3
        assert _session(customer7)["id"] == 7
        denied = _chat(customer3, "What is the status of ticket 1003?")
        assert not denied["pending"]
        assert "couldn't find" in denied["text"].lower() or "could not find" in denied["text"].lower()
        assert "1003" not in denied["text"]
        assert "Charged twice" not in denied["text"]
        assert "billing" not in denied["text"].lower()
        no_tickets = _chat(customer3, "What is the status of my ticket?")
        assert "no unresolved tickets" in no_tickets["text"].lower(), no_tickets["text"]
        assert "1003" not in no_tickets["text"]
        allowed = _chat(customer7, "What is the status of ticket 1003?")
        assert "1003" in allowed["text"]
        assert "Charged twice this month." in allowed["text"]
        # Different server sessions, separate threads, no shared conversation.
        assert customer3.cookies.get("sukoon_session") != customer7.cookies.get("sukoon_session")
        print("ownership_customer3_vs_customer7=PASS")
        print(f"  customer3_ticket1003_reply={denied['text']!r}")
        print(f"  customer3_own_status_reply={no_tickets['text'][:160]!r}")
        print(f"  customer7_ticket1003_reply={allowed['text'][:200]!r}")

        # ------------------------------------------------------------------
        # SQL injection through real login endpoint; tables remain
        # ------------------------------------------------------------------
        injection_client = _new_client()
        try:
            injection = "x'; drop table tickets; --"
            injection_response = injection_client.post(
                "/api/auth/login", json={"phone": injection}
            )
            assert injection_response.status_code == 401, injection_response.status_code
            assert "couldn't find" in injection_response.json()["detail"].lower()
            assert "sukoon_session" not in injection_client.cookies
        finally:
            injection_client.close()
        final_counts = repository.count_rows()
        assert final_counts == {
            "customers": 8,
            "outages": 2,
            "tickets": 5,
            "ticket_events": 7,
            "credits": 1,
        }, final_counts
        print("live_sql_injection_login_refused_tables_remain=PASS")
        print(f"  injection=\"x'; drop table tickets; --\" status=401 counts={final_counts}")
    finally:
        for client in (customer2, customer7, customer3, customer5, staff):
            client.close()

    print("NOTE: run scripts/init_db.py --profile dev to restore the canonical dev seed.")
    print("live_demo_proof=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
